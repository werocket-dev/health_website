import os
import time
import json
from datetime import datetime, timezone
import requests
from nacl.signing import SigningKey
from dotenv import load_dotenv

from .config import RESULTS_FILE, TEST_RESULTS_FILE
from urllib.parse import urljoin
from . import url_guard
from .json_store import results_lock, write_json_atomic
from .plugin_updates import analyze_version_gap

# --- INITIALISATION ---
load_dotenv()

WEROCKET_PRIVATE_KEY_HEX = os.getenv("WEROCKET_PRIVATE_KEY_HEX")
WEROCKET_AGENT_HEADER_KEY = os.getenv("WEROCKET_AGENT_HEADER_KEY")  # inchangé, indépendant

if not WEROCKET_PRIVATE_KEY_HEX:
    AGENT_AVAILABLE = False
    _signing_key = None
else:
    AGENT_AVAILABLE = True
    # PyNaCl attend le "seed" 32 octets (64 caractères hex) — pas le format
    # libsodium 64 octets (128 hex) qui concatène seed+clé publique.
    _signing_key = SigningKey(bytes.fromhex(WEROCKET_PRIVATE_KEY_HEX[:64]))


def _resolve_final_base_url(session, url: str) -> str:
    """URL finale d'un site après redirections (http→https, www…). Les redirections sont
    suivies à la main : chaque étape doit rester sur un hôte public avant d'être contactée,
    sinon un site compromis pourrait nous rediriger vers une adresse interne et contourner
    le garde d'URL. En cas de problème on garde l'URL d'origine, déjà validée."""
    current = url
    try:
        for _ in range(5):
            resp = session.head(current, timeout=5, allow_redirects=False)
            location = resp.headers.get('Location')
            if not (resp.is_redirect and location):
                return current.rstrip('/')
            nxt = urljoin(current, location)
            url_guard.validate_site_url(nxt, require_known=False)
            current = nxt
    except Exception:
        pass
    return url.rstrip('/')


def describe_request_error(e: Exception) -> str:
    """Message lisible pour une exception réseau. L'ancien `str(e)[:80]` tronquait
    "HTTPSConnectionPool(host=..., port=443): Max retries exceeded" avant la cause
    réelle (timeout de connexion, DNS, TLS...), ce qui masquait un blocage d'IP."""
    if isinstance(e, requests.exceptions.ConnectTimeout):
        return "Délai de connexion dépassé (serveur injoignable ou IP bloquée)"
    if isinstance(e, requests.exceptions.ReadTimeout):
        return "Délai de réponse dépassé"
    if isinstance(e, requests.exceptions.SSLError):
        return "Erreur SSL/TLS"
    if isinstance(e, requests.exceptions.ConnectionError):
        text = str(e)
        if "Name or service not known" in text or "nodename nor servname" in text or "NameResolution" in text:
            return "Nom de domaine introuvable (DNS)"
        if "refused" in text.lower():
            return "Connexion refusée"
        if "timed out" in text.lower() or "Max retries" in text:
            return "Délai de connexion dépassé (serveur injoignable ou IP bloquée)"
        return "Connexion impossible"
    return str(e)[:80]


# User-Agent « navigateur » : certains pare-feu (Wordfence…) bloquent les clients HTTP par défaut.
_USER_AGENT = 'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36'
_AGENT_NOT_CONFIGURED = {'success': False, 'error': 'Agent non configuré (variables .env manquantes)'}


def _salvage_agent_json(text: str):
    """Réponse 200 dont le JSON de l'agent est précédé de texte (notice PHP affichée par un plugin) :
    on récupère le JSON en fin de corps. None si on n'en trouve pas."""
    start = (text or '').rfind('{"success"')
    if start == -1:
        return None
    try:
        data = json.loads(text[start:])
    except ValueError:
        return None
    return data if isinstance(data, dict) else None


def _post_signed(url: str, route: str, fields: dict | None = None, signed: tuple = (), timeout=30, log: str = ''):
    """Appel signé d'une route de l'agent. Renvoie (response, data) ; data est le JSON décodé (dict) ou None.
    Les exceptions réseau remontent à l'appelant.

    Message signé (Ed25519) : site_url|timestamp|route[|param…]. La route est signée depuis l'agent 2.6.3
    (une signature capturée ne peut pas être rejouée sur une autre route) ; `signed` ajoute les paramètres
    que l'agent vérifie aussi, envoyés exactement sous la forme signée. Le POST part sur l'URL finale du site
    (redirections www / https résolues avant) : une redirection 301 transformerait le POST en GET."""
    session = requests.Session()
    session.headers.update({'User-Agent': _USER_AGENT})
    base = _resolve_final_base_url(session, url)

    timestamp = int(time.time())
    message = '|'.join([base, str(timestamp), route, *signed])
    payload = {
        'timestamp': timestamp,
        'signature': _signing_key.sign(message.encode('utf-8')).signature.hex(),
        **(fields or {}),
    }
    headers = {'X-WeRocket-Key': WEROCKET_AGENT_HEADER_KEY, 'Content-Type': 'application/json'}

    endpoint = f"{base}/wp-json{route}"
    print(f"      {log} sur : {endpoint}")  # jamais les paramètres : clé de licence, URL de zip avec jeton
    response = session.post(endpoint, json=payload, headers=headers, timeout=timeout, verify=True)

    try:
        data = response.json()
    except ValueError:  # json.JSONDecodeError en hérite
        data = None
        if response.status_code == 200:
            data = _salvage_agent_json(response.text)
            if isinstance(data, dict) and data.get('success'):
                data.setdefault('warning', 'unexpected_output')
    return response, data if isinstance(data, dict) else None


def _call_agent(url: str, route: str, *, fields=None, signed=(), timeout=30, log='', log_response=True,
                default_message='OK', extra=(), min_version=None, fatal_error=None, timeout_may_succeed=False) -> dict:
    """Appel d'une route d'action de l'agent, réponse traduite en {'success', 'message', 'warning'?, extra…}
    ou {'success': False, 'error', extra…}. `extra` : champs de la réponse de l'agent à recopier tels quels.

    timeout_may_succeed : un dépassement du délai de lecture veut dire que WordPress a reçu l'ordre et a pu
    l'exécuter. Le message évite alors « Délai de réponse », pour que job_guard ne compte pas le site comme injoignable.
    log_response : trace la réponse brute de l'agent (diagnostic des faux succès « Déjà à jour ») ; à couper
    quand elle peut contenir un secret."""
    if not AGENT_AVAILABLE:
        return dict(_AGENT_NOT_CONFIGURED)
    try:
        response, data = _post_signed(url, route, fields, signed, timeout, log)
    except requests.exceptions.ReadTimeout as e:
        if not timeout_may_succeed:
            return {'success': False, 'error': describe_request_error(e)}
        read_timeout = timeout[1] if isinstance(timeout, tuple) else timeout
        return {'success': False, 'error': f"Pas de réponse de l'agent après {read_timeout} s : l'action a pu aboutir quand même"}
    except Exception as e:
        return {'success': False, 'error': describe_request_error(e)}

    status = response.status_code
    code = data.get('code') if data else None
    if log_response:
        print(f"      ↩ Réponse agent {route.rsplit('/', 1)[-1]} : HTTP {status} {str(response.text or '')[:300]}")

    if status == 200 and data:
        if data.get('success'):
            result = {'success': True, 'message': data.get('message', default_message), **{k: data.get(k) for k in extra}}
            if data.get('warning'):
                result['warning'] = data['warning']
            return result
        # 200 + success:false : refus métier de l'agent (ex. clé de licence refusée, avec le statut relu).
        return {'success': False, 'error': data.get('message', 'Erreur inconnue depuis WordPress'),
                **{k: data[k] for k in extra if k in data}}
    if status == 200:
        return {'success': False, 'error': 'Réponse non-JSON depuis WordPress'}
    # 404 sans code (page HTML) ou rest_no_route : la route n'existe pas sur ce site. Un 404 avec un autre
    # code est une réponse de l'agent (ex. plugin_not_found) : son message est plus utile.
    if status == 404 and code in (None, 'rest_no_route'):
        name = route.rsplit('/', 1)[-1]
        version = f", version {min_version} minimum" if min_version else ""
        return {'success': False, 'error': f'404 - Route {name} non disponible (agent WP à mettre à jour{version})'}
    # Erreur PHP fatale : WordPress répond 500 sans passer par l'agent, en HTML ou avec son JSON générique
    # internal_server_error. Sans « 403 » ni « Délai » dans le texte : le serveur a répondu, ce n'est pas un blocage.
    has_message = bool(data and data.get('message'))
    if status == 500 and (code == 'internal_server_error' or not has_message):
        return {'success': False, 'error': fatal_error or 'Erreur PHP fatale sur le site (HTTP 500)'}
    if has_message:
        detail = data['message']
        wp_code = data['data'].get('wp_error_code') if isinstance(data.get('data'), dict) else None
        if wp_code:
            detail = f"{detail} [{wp_code}]"
        # Message tronqué avant le suffixe : job_guard cherche « 403 » / « 429 » dans le texte.
        return {'success': False, 'error': f"{detail[:180]} (HTTP {status})"}
    if status == 403:
        return {'success': False, 'error': '403 - Accès refusé (clé invalide)'}
    return {'success': False, 'error': f'HTTP {status}'}


def connect_to_agent(url):
    """Lecture de l'état du site (/status) : versions, thème, plugins, licences.
    Renvoie None si l'agent n'est pas configuré. Les textes d'erreur servent de catégories
    dans les statistiques d'audit (stats["agent_erreurs"]) : les garder stables."""
    if not AGENT_AVAILABLE:
        return None
    try:
        response, data = _post_signed(url, '/werocket/v1/status', timeout=15, log='📡 Lecture /status')
    except Exception as e:
        return {'success': False, 'method': 'Agent', 'error': describe_request_error(e)}

    status = response.status_code
    if status == 200:
        if data and data.get('success'):
            return {'success': True, 'method': 'Agent', 'data': data}
        if data is None:
            return {'success': False, 'method': 'Agent', 'error': 'Réponse non-JSON'}
    elif status == 404:
        # Texte brut en secours : une notice PHP avant le JSON empêche de le décoder.
        if (data.get('code') if data else None) == 'rest_no_route' or (data is None and 'rest_no_route' in str(response.text or '')):
            return {'success': False, 'method': 'Agent', 'error': '404 - Route API non déclarée (Flush Permaliens)'}
        return {'success': False, 'method': 'Agent', 'error': '404 - URL incorrecte ou Plugin inactif'}
    elif status == 403:
        return {'success': False, 'method': 'Agent', 'error': '403 - Accès refusé (Clé/Signature)'}
    return {'success': False, 'method': 'Agent', 'error': f'HTTP {status}'}


def update_plugin_via_agent(url: str, plugin_slug: str) -> dict:
    """Met à jour un plugin. Délai long : WordPress télécharge et décompresse le zip."""
    return _call_agent(url, '/werocket/v1/update-plugin', fields={'plugin_slug': plugin_slug}, timeout=45,
                       log=f"🔧 Mise à jour plugin '{plugin_slug}'", default_message=f'{plugin_slug} mis à jour',
                       fatal_error='Erreur PHP fatale pendant la mise à jour (HTTP 500)')


def delete_theme_via_agent(url: str, theme_slug: str) -> dict:
    """Supprime un thème inutilisé."""
    return _call_agent(url, '/werocket/v1/delete-theme', fields={'theme_slug': theme_slug}, timeout=30,
                       log=f"🗑️  Suppression du thème '{theme_slug}'", default_message=f'{theme_slug} supprimé')


def activate_license_via_agent(url: str, license_key: str) -> dict:
    """Active ou revalide la licence Breakdance. 'license' (statut relu par l'agent) est renvoyé
    aussi en cas de refus de la clé."""
    return _call_agent(url, '/werocket/v1/activate-license', fields={'license_key': license_key}, timeout=30,
                       log='🔑 Activation licence Breakdance', log_response=False,
                       default_message='Licence activée', extra=('license',))


def install_plugin_zip(url: str, zip_url: str, sha256: str) -> dict:
    """Installe ou remplace un plugin depuis un zip hébergé par la plateforme. C'est l'agent qui télécharge
    le zip (hôte à autoriser dans WEROCKET_ZIP_ALLOWED_HOSTS) et vérifie le sha256. Délai long :
    téléchargement + décompression côté WordPress."""
    # Signature : site_url|timestamp|route|sha256|zip_url (agent ≥ 3.5.0), sha256 en minuscules
    # et la MÊME chaîne d'URL que dans le corps JSON.
    sha256 = sha256.strip().lower()
    return _call_agent(url, '/werocket/v1/install-plugin-zip', fields={'zip_url': zip_url, 'sha256': sha256},
                       signed=(sha256, zip_url), timeout=300, log='📦 Installation zip plugin',
                       default_message='Plugin installé', min_version='3.5.0',
                       extra=('old_version', 'new_version', 'was_active', 'installed', 'is_active', 'plugin'),
                       fatal_error="Erreur PHP fatale pendant l'installation (HTTP 500)")


def update_core_via_agent(url: str) -> dict:
    """Met à jour le core WordPress. Délai long : téléchargement et installation."""
    return _call_agent(url, '/werocket/v1/update-core', timeout=60, log='🔧 Mise à jour du core WordPress',
                       default_message='WordPress mis à jour', extra=('version',),
                       fatal_error='Erreur PHP fatale pendant la mise à jour de WordPress (HTTP 500)')


# Actions sur un plugin installé : même signature (site_url|timestamp|route|plugin_path), mêmes paramètres.
# Clé -> (route, message par défaut, version minimale de l'agent, libellé de log, délai de lecture en secondes :
# les hooks d'activation d'un gros plugin, WooCommerce par exemple, sont lents, verbe du message d'erreur PHP).
_PLUGIN_ACTIONS = {
    'delete': ('/werocket/v1/delete-plugin', 'Plugin supprimé', '3.6.0', '🗑️  Suppression', 60, "l'opération"),
    'deactivate': ('/werocket/v1/deactivate-plugin', 'Plugin désactivé', '3.7.0', '⏸️  Désactivation', 120, 'la désactivation'),
    'activate': ('/werocket/v1/activate-plugin', 'Plugin activé', '3.8.0', '▶️  Activation', 120, "l'activation"),
}


def _plugin_action_via_agent(url: str, plugin_path: str, action: str) -> dict:
    """plugin_path = "dossier/fichier.php", envoyé tel qu'il est signé.
    Renvoie {'success', 'message', 'warning'?} ou {'success': False, 'error'}."""
    route, default_message, min_version, log_label, read_timeout, verb = _PLUGIN_ACTIONS[action]
    # Après une 500, l'état final n'est pas connu : WordPress enregistre le plugin comme actif avant
    # certains hooks. L'appelant relit le site.
    return _call_agent(url, route, fields={'plugin_path': plugin_path}, signed=(plugin_path,),
                       timeout=(15, read_timeout), log=f"{log_label} plugin {plugin_path}",
                       default_message=default_message, min_version=min_version,
                       fatal_error=f"Erreur PHP fatale du plugin pendant {verb} (HTTP 500)", timeout_may_succeed=True)


def delete_plugin_via_agent(url: str, plugin_path: str) -> dict:
    """Supprime un plugin (désactivation puis suppression des fichiers). Agent ≥ 3.6.0."""
    return _plugin_action_via_agent(url, plugin_path, 'delete')


def deactivate_plugin_via_agent(url: str, plugin_path: str) -> dict:
    """Désactive un plugin, sans toucher à ses fichiers. Agent ≥ 3.7.0."""
    return _plugin_action_via_agent(url, plugin_path, 'deactivate')


def activate_plugin_via_agent(url: str, plugin_path: str) -> dict:
    """Active un plugin installé (WordPress vérifie versions minimales et plugins requis). Agent ≥ 3.8.0.
    Un plugin qui affiche du texte à l'activation est quand même activé : 'warning' = 'unexpected_output'."""
    return _plugin_action_via_agent(url, plugin_path, 'activate')


def parse_agent_data(data):
    """
    Transforme la réponse brute de l'Agent WordPress (/status) en champs exploitables
    par le reste du pipeline (run_audit et le rafraîchissement post-update).
    """
    versions = data.get('versions', {})
    version_wp = versions.get('wordpress', 'N/A')
    version_php = versions.get('php', 'N/A')
    version_mysql = versions.get('mysql', 'N/A')

    theme = data.get('theme', {})
    theme_name = theme.get('name', 'N/A')
    theme_version = theme.get('version', 'N/A')

    themes_list = data.get('themes', [])

    # PHP sérialise un tableau associatif vide en JSON `[]`, pas `{}` — sans
    # ce garde-fou, un site sans licence détectée casserait la validation
    # Pydantic (Optional[dict]) côté API.
    licenses_info = data.get('licenses') or {}
    if not isinstance(licenses_info, dict):
        licenses_info = {}

    plugins_data = data.get('plugins', [])
    plugins_dict = {}
    plugins_installed = []
    updates_needed = []
    updates_needed_raw = []

    for plugin in plugins_data:
        plugin_name = plugin.get('name', 'Inconnu')
        plugin_version = plugin.get('version', 'N/A')
        is_active = plugin.get('is_active', False)
        update_available = plugin.get('update_available', {})

        status = "Actif" if is_active else "Inactif"
        plugins_dict[plugin_name] = f"{plugin_version} ({status})"
        # Liste complète (avec le chemin dossier/fichier.php) : sert à l'onglet de suppression.
        plugins_installed.append({
            'name': plugin_name,
            'slug': plugin.get('slug', ''),
            'path': plugin.get('path', ''),
            'version': plugin_version,
            'is_active': bool(is_active),
        })

        if update_available.get('available'):
            new_version = update_available.get('new_version')
            gap_analysis = analyze_version_gap(plugin_version, new_version)
            update_msg = f"{gap_analysis['emoji']} {plugin_name} ({plugin_version} → {new_version}) - {gap_analysis['risk']}: {gap_analysis['message']}"
            plugin_slug_real = plugin.get('slug', '')
            stored_msg = f"{plugin_slug_real}||{update_msg}" if plugin_slug_real else update_msg
            updates_needed.append(stored_msg)
            updates_needed_raw.append({
                'message': update_msg,
                'priority': gap_analysis['priority'],
                'plugin': plugin_name,
                'current': plugin_version,
                'latest': new_version,
                'risk': gap_analysis['risk']
            })

    updates_needed_raw.sort(key=lambda x: x['priority'], reverse=True)

    builder = "Inconnu"
    builder_version = "N/A"
    if any('Divi' in p for p in plugins_dict.keys()):
        builder = "Divi"
        builder_version = next((v.split('(')[0].strip() for k, v in plugins_dict.items() if 'Divi' in k), 'N/A')
    elif any('Elementor' in p for p in plugins_dict.keys()):
        builder = "Elementor"
        builder_version = next((v.split('(')[0].strip() for k, v in plugins_dict.items() if 'Elementor' in k), 'N/A')
    elif any('Breakdance' in p for p in plugins_dict.keys()):
        builder = "Breakdance"
        builder_version = next((v.split('(')[0].strip() for k, v in plugins_dict.items() if 'Breakdance' in k), 'N/A')

    return {
        "version_wp": version_wp,
        "version_php": version_php,
        "version_mysql": version_mysql,
        "theme_name": theme_name,
        "theme_version": theme_version,
        "themes_list": themes_list,
        "licenses": licenses_info,
        "plugins_dict": plugins_dict,
        "plugins_installed": plugins_installed,
        "tech_info": {"builder": builder, "version": builder_version},
        "updates_info": {
            "count_updates": len(updates_needed),
            "updates_needed": updates_needed,
            "updates_needed_raw": updates_needed_raw
        },
    }


def refresh_site_in_results(url: str) -> dict:
    """
    Après une mise à jour de plugin/core réussie, re-interroge l'Agent WordPress sur
    CE site pour rafraîchir son entrée dans results.json (versions, plugins, MAJ
    restantes) — sans relancer un audit complet (pas de nouveau screenshot/IA).
    """
    agent_result = connect_to_agent(url)
    if not agent_result or not agent_result.get('success'):
        return {'success': False, 'error': agent_result.get('error') if agent_result else 'Agent injoignable'}

    parsed = parse_agent_data(agent_result['data'])
    plugins_list = ", ".join([f"{k} ({v})" for k, v in parsed["plugins_dict"].items()]) or "Aucun détecté"
    updates_list = ", ".join(parsed["updates_info"]["updates_needed"]) or "Aucune"

    # Lecture-modification-écriture sous verrou : deux rafraîchissements simultanés
    # (workers du job Breakdance) ne doivent pas s'écraser l'un l'autre.
    with results_lock:
        if not os.path.exists(RESULTS_FILE) and not os.path.exists(TEST_RESULTS_FILE):
            return {'success': False, 'error': 'results.json introuvable'}

        # Le site peut figurer dans le parc ET dans l'échantillon de l'onglet Test : on rafraîchit
        # chaque fichier qui le contient, pour que les deux vues restent justes.
        updated = False
        file_error = None
        for path in (RESULTS_FILE, TEST_RESULTS_FILE):
            if not os.path.exists(path):
                continue
            try:
                with open(path, "r", encoding="utf-8") as f:
                    results = json.load(f)
            except Exception as e:
                file_error = f'Lecture {os.path.basename(path)} échouée: {e}'
                continue

            found = False
            for entry in results:
                if entry.get("url") == url:
                    entry["wp_version"] = parsed["version_wp"]
                    entry["php_version"] = parsed["version_php"]
                    entry["builder"] = parsed["tech_info"]["builder"]
                    entry["updates_count"] = parsed["updates_info"]["count_updates"]
                    entry["mises_a_jour"] = updates_list
                    entry["methode"] = "Agent"
                    entry["themes"] = parsed["themes_list"]
                    entry["licenses"] = parsed["licenses"]
                    entry["plugins_installed"] = parsed["plugins_installed"]
                    # Lu par la fin d'audit : un rafraîchissement fait pendant l'audit est plus récent que ses résultats.
                    entry["refreshed_at"] = datetime.now(timezone.utc).isoformat()
                    found = True
                    break
            if not found:
                continue

            try:
                write_json_atomic(path, results)
            except Exception as e:
                file_error = f'Écriture {os.path.basename(path)} échouée: {e}'
                continue
            updated = True

        # Une erreur sur un fichier ne gâche pas l'autre : on échoue seulement si rien n'a été mis à jour.
        if not updated:
            return {'success': False, 'error': file_error or "Site absent de results.json (pas encore audité)"}

    return {'success': True, 'updates_count': parsed["updates_info"]["count_updates"],
            'updates_needed': parsed["updates_info"]["updates_needed"],
            'plugins_installed': parsed["plugins_installed"]}

def set_plugin_active_in_results(url: str, plugin_path: str, is_active: bool) -> bool:
    """Enregistre l'état d'un plugin quand le site n'a pas pu être relu après une activation ou une
    désactivation réussie : sans ça, l'interface afficherait l'ancien état et proposerait la même action.
    Renvoie True si au moins un fichier a été modifié."""
    changed = False
    with results_lock:
        for path in (RESULTS_FILE, TEST_RESULTS_FILE):
            if not os.path.exists(path):
                continue
            try:
                with open(path, "r", encoding="utf-8") as f:
                    results = json.load(f)
            except Exception:
                continue
            touched = False
            for entry in results:
                if entry.get("url") != url:
                    continue
                for p in entry.get("plugins_installed") or []:
                    if p.get("path") == plugin_path and p.get("is_active") != is_active:
                        p["is_active"] = is_active
                        touched = True
            if touched:
                try:
                    write_json_atomic(path, results)
                    changed = True
                except Exception:
                    pass
    return changed
