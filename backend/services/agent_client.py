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


def connect_to_agent(url):
    """
    Connexion sécurisée à l'Agent WeRocket via API REST WordPress.
    CORRECTIF: Gère les redirections (www vs non-www) pour ne pas perdre le POST.
    """
    if not AGENT_AVAILABLE:
        return None

    try:
        # ⚡ ÉTAPE 0 : Résolution de la vraie URL finale (pour éviter le 301 POST->GET)
        # On fait une requête HEAD simple pour voir où le site nous emmène
        session = requests.Session()
        session.headers.update({
            'User-Agent': 'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36'
        })

        final_base_url = _resolve_final_base_url(session, url)

        # 1. Génération du timestamp
        timestamp = int(time.time())

        # 2. Construction du message à signer : URL_ORIGINE|timestamp|route
        # ⚠️ Depuis la version 2.6.3 du plugin, la route est incluse dans le message signé
        # pour empêcher le replay d'une signature capturée sur une route vers une autre.
        route = "/werocket/v1/status"
        message = f"{final_base_url}|{timestamp}|{route}"

        # 3. Signature Ed25519 (clé privée jamais transmise, contrairement au HMAC partagé)
        signature = _signing_key.sign(message.encode('utf-8')).signature.hex()

        # 4. Données POST
        payload = {
            'timestamp': timestamp,
            'signature': signature
        }

        # 5. Headers (Avec User-Agent "Navigateur" pour passer Wordfence)
        headers = {
            'X-WeRocket-Key': WEROCKET_AGENT_HEADER_KEY,
            'Content-Type': 'application/json',
            'User-Agent': 'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36'
        }

        # 6. Envoi POST sur la VRAIE URL finale
        endpoint = f"{final_base_url}/wp-json/werocket/v1/status"

        print(f"      📡 Appel API sur : {endpoint}") # Debug visuel

        response = session.post(
            endpoint,
            json=payload,
            headers=headers,
            timeout=15,
            verify=True
        )

        # 7. Analyse
        if response.status_code == 200:
            try:
                data = response.json()
                if data.get('success'):
                    return {'success': True, 'method': 'Agent', 'data': data}
            except json.JSONDecodeError:
                return {'success': False, 'method': 'Agent', 'error': 'Réponse non-JSON'}

        # Gestion fine des erreurs
        elif response.status_code == 404:
            # Check si c'est du HTML (page 404 standard) ou JSON
            if "code" in response.text and "rest_no_route" in response.text:
                return {'success': False, 'method': 'Agent', 'error': '404 - Route API non déclarée (Flush Permaliens)'}
            return {'success': False, 'method': 'Agent', 'error': '404 - URL incorrecte ou Plugin inactif'}

        elif response.status_code == 403:
            return {'success': False, 'method': 'Agent', 'error': '403 - Accès refusé (Clé/Signature)'}

        return {'success': False, 'method': 'Agent', 'error': f'HTTP {response.status_code}'}

    except Exception as e:
        return {'success': False, 'method': 'Agent', 'error': describe_request_error(e)}

def update_plugin_via_agent(url: str, plugin_slug: str) -> dict:
    """
    Déclenche la mise à jour d'un plugin via l'Agent WeRocket WordPress.
    Timeout élevé (45s) pour laisser WP télécharger et décompresser le .zip.
    """
    if not AGENT_AVAILABLE:
        return {'success': False, 'error': 'Agent non configuré (variables .env manquantes)'}

    try:
        session = requests.Session()
        session.headers.update({
            'User-Agent': 'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36'
        })

        final_base_url = _resolve_final_base_url(session, url)

        timestamp = int(time.time())
        route = "/werocket/v1/update-plugin"
        message = f"{final_base_url}|{timestamp}|{route}"
        signature = _signing_key.sign(message.encode('utf-8')).signature.hex()

        payload = {
            'timestamp': timestamp,
            'signature': signature,
            'plugin_slug': plugin_slug,
        }

        headers = {
            'X-WeRocket-Key': WEROCKET_AGENT_HEADER_KEY,
            'Content-Type': 'application/json',
            'User-Agent': 'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36'
        }

        endpoint = f"{final_base_url}/wp-json/werocket/v1/update-plugin"
        print(f"      🔧 Mise à jour plugin '{plugin_slug}' sur : {endpoint}")

        response = session.post(
            endpoint,
            json=payload,
            headers=headers,
            timeout=45,
            verify=True
        )

        print(f"      🔧 Réponse agent update '{plugin_slug}' : HTTP {response.status_code} {response.text[:300]}")

        if response.status_code == 200:
            try:
                data = response.json()
                if data.get('success'):
                    return {'success': True, 'message': data.get('message', f'{plugin_slug} mis à jour')}
                return {'success': False, 'error': data.get('message', 'Erreur inconnue depuis WordPress')}
            except json.JSONDecodeError:
                return {'success': False, 'error': 'Réponse non-JSON depuis WordPress'}

        elif response.status_code == 404:
            return {'success': False, 'error': '404 - Route update non disponible (plugin WP à mettre à jour)'}
        elif response.status_code == 403:
            return {'success': False, 'error': '403 - Accès refusé (clé invalide)'}

        return {'success': False, 'error': f'HTTP {response.status_code}'}

    except Exception as e:
        return {'success': False, 'error': describe_request_error(e)}

def delete_theme_via_agent(url: str, theme_slug: str) -> dict:
    """
    Supprime un thème inutilisé via l'Agent WeRocket WordPress.
    """
    if not AGENT_AVAILABLE:
        return {'success': False, 'error': 'Agent non configuré (variables .env manquantes)'}

    try:
        session = requests.Session()
        session.headers.update({
            'User-Agent': 'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36'
        })

        final_base_url = _resolve_final_base_url(session, url)

        timestamp = int(time.time())
        route = "/werocket/v1/delete-theme"
        message = f"{final_base_url}|{timestamp}|{route}"
        signature = _signing_key.sign(message.encode('utf-8')).signature.hex()

        payload = {
            'timestamp': timestamp,
            'signature': signature,
            'theme_slug': theme_slug,
        }

        headers = {
            'X-WeRocket-Key': WEROCKET_AGENT_HEADER_KEY,
            'Content-Type': 'application/json',
            'User-Agent': 'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36'
        }

        endpoint = f"{final_base_url}/wp-json/werocket/v1/delete-theme"
        print(f"      🗑️  Suppression du thème '{theme_slug}' sur : {endpoint}")

        response = session.post(endpoint, json=payload, headers=headers, timeout=30, verify=True)

        if response.status_code == 200:
            try:
                data = response.json()
                if data.get('success'):
                    return {'success': True, 'message': data.get('message', f'{theme_slug} supprimé')}
                return {'success': False, 'error': data.get('message', 'Erreur inconnue depuis WordPress')}
            except json.JSONDecodeError:
                return {'success': False, 'error': 'Réponse non-JSON depuis WordPress'}
        elif response.status_code == 404:
            return {'success': False, 'error': '404 - Route delete-theme non disponible (plugin WP à mettre à jour)'}
        elif response.status_code == 403:
            return {'success': False, 'error': '403 - Accès refusé (clé invalide)'}

        return {'success': False, 'error': f'HTTP {response.status_code}'}

    except Exception as e:
        return {'success': False, 'error': describe_request_error(e)}

def activate_license_via_agent(url: str, license_key: str) -> dict:
    """
    Active/revalide la licence Breakdance via l'Agent WeRocket WordPress.
    """
    if not AGENT_AVAILABLE:
        return {'success': False, 'error': 'Agent non configuré (variables .env manquantes)'}

    try:
        session = requests.Session()
        session.headers.update({
            'User-Agent': 'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36'
        })

        final_base_url = _resolve_final_base_url(session, url)

        timestamp = int(time.time())
        route = "/werocket/v1/activate-license"
        message = f"{final_base_url}|{timestamp}|{route}"
        signature = _signing_key.sign(message.encode('utf-8')).signature.hex()

        payload = {
            'timestamp': timestamp,
            'signature': signature,
            'license_key': license_key,
        }

        headers = {
            'X-WeRocket-Key': WEROCKET_AGENT_HEADER_KEY,
            'Content-Type': 'application/json',
            'User-Agent': 'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36'
        }

        endpoint = f"{final_base_url}/wp-json/werocket/v1/activate-license"
        print(f"      🔑 Activation licence Breakdance sur : {endpoint}")  # ne PAS logger license_key

        response = session.post(endpoint, json=payload, headers=headers, timeout=30, verify=True)

        if response.status_code == 200:
            try:
                data = response.json()
                if data.get('success'):
                    return {'success': True, 'message': data.get('message', 'Licence activée'), 'license': data.get('license')}
                # L'agent répond 200 + success:false quand la clé est refusée : on remonte
                # aussi le statut de licence relu, jamais un faux succès.
                return {'success': False, 'error': data.get('message', 'Erreur inconnue depuis WordPress'), 'license': data.get('license')}
            except json.JSONDecodeError:
                return {'success': False, 'error': 'Réponse non-JSON depuis WordPress'}
        elif response.status_code == 404:
            return {'success': False, 'error': '404 - Route activate-license non disponible (plugin WP à mettre à jour)'}
        elif response.status_code == 403:
            return {'success': False, 'error': '403 - Accès refusé (clé invalide)'}

        return {'success': False, 'error': f'HTTP {response.status_code}'}

    except Exception as e:
        return {'success': False, 'error': describe_request_error(e)}

def install_plugin_zip(url: str, zip_url: str, sha256: str) -> dict:
    """
    Installe/remplace Breakdance depuis un zip hébergé par la plateforme, via
    la route /werocket/v1/install-plugin-zip de l'Agent. C'est l'agent qui
    télécharge le zip (hôte à autoriser dans WEROCKET_ZIP_ALLOWED_HOSTS) et
    vérifie le sha256. Timeout long : téléchargement + décompression côté WP.
    """
    if not AGENT_AVAILABLE:
        return {'success': False, 'error': 'Agent non configuré (variables .env manquantes)'}

    try:
        session = requests.Session()
        session.headers.update({
            'User-Agent': 'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36'
        })

        final_base_url = _resolve_final_base_url(session, url)

        timestamp = int(time.time())
        route = "/werocket/v1/install-plugin-zip"
        # La signature couvre aussi sha256 et zip_url (agent ≥ 3.5.0) : exactement
        # site_url|timestamp|route|sha256|zip_url, avec le sha256 en minuscules et
        # la MÊME chaîne d'URL que celle placée dans le corps JSON ci-dessous.
        sha256 = sha256.strip().lower()
        message = f"{final_base_url}|{timestamp}|{route}|{sha256}|{zip_url}"
        signature = _signing_key.sign(message.encode('utf-8')).signature.hex()

        payload = {
            'timestamp': timestamp,
            'signature': signature,
            'zip_url': zip_url,
            'sha256': sha256,
        }
        headers = {
            'X-WeRocket-Key': WEROCKET_AGENT_HEADER_KEY,
            'Content-Type': 'application/json',
        }

        endpoint = f"{final_base_url}/wp-json/werocket/v1/install-plugin-zip"
        print(f"      📦 Installation zip plugin sur : {endpoint}")  # l'URL du zip contient un token : ne pas la logger

        response = session.post(endpoint, json=payload, headers=headers, timeout=300, verify=True)

        try:
            data = response.json()
        except json.JSONDecodeError:
            data = None

        if response.status_code == 200 and isinstance(data, dict):
            if data.get('success'):
                return {
                    'success': True,
                    'message': data.get('message', 'Plugin installé'),
                    'old_version': data.get('old_version'),
                    'new_version': data.get('new_version'),
                    'was_active': data.get('was_active'),
                    'installed': data.get('installed'),
                    'is_active': data.get('is_active'),
                    'plugin': data.get('plugin'),
                }
            return {'success': False, 'error': data.get('message', 'Erreur inconnue depuis WordPress')}
        if response.status_code == 404 and not (isinstance(data, dict) and data.get('code') not in (None, 'rest_no_route')):
            return {'success': False, 'error': '404 - Route install-plugin-zip non disponible (agent WP à mettre à jour)'}
        if isinstance(data, dict) and data.get('message'):
            return {'success': False, 'error': f"{data['message']} (HTTP {response.status_code})"[:200]}
        return {'success': False, 'error': f'HTTP {response.status_code}'}

    except Exception as e:
        return {'success': False, 'error': describe_request_error(e)}

# Actions sur un plugin installé : même signature (site_url|timestamp|route|plugin_path), mêmes
# paramètres, mêmes erreurs. Clé -> (route, message par défaut, version minimale de l'agent, libellé de log,
# délai de lecture en secondes : les hooks d'activation d'un gros plugin, WooCommerce par exemple, sont lents).
_PLUGIN_ACTIONS = {
    'delete': ('/werocket/v1/delete-plugin', 'Plugin supprimé', '3.6.0', '🗑️  Suppression', 60),
    'deactivate': ('/werocket/v1/deactivate-plugin', 'Plugin désactivé', '3.7.0', '⏸️  Désactivation', 120),
    'activate': ('/werocket/v1/activate-plugin', 'Plugin activé', '3.8.0', '▶️  Activation', 120),
}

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

def _plugin_action_via_agent(url: str, plugin_path: str, action: str) -> dict:
    """Appelle /delete-plugin, /deactivate-plugin ou /activate-plugin. plugin_path = "dossier/fichier.php",
    envoyé tel qu'il est signé. Renvoie {'success', 'message', 'warning'?} ou {'success': False, 'error'}."""
    if not AGENT_AVAILABLE:
        return {'success': False, 'error': 'Agent non configuré (variables .env manquantes)'}
    route, default_message, min_version, log_label, read_timeout = _PLUGIN_ACTIONS[action]

    try:
        session = requests.Session()
        session.headers.update({
            'User-Agent': 'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36'
        })

        final_base_url = _resolve_final_base_url(session, url)

        timestamp = int(time.time())
        message = f"{final_base_url}|{timestamp}|{route}|{plugin_path}"
        signature = _signing_key.sign(message.encode('utf-8')).signature.hex()

        payload = {
            'timestamp': timestamp,
            'signature': signature,
            'plugin_path': plugin_path,
        }
        headers = {
            'X-WeRocket-Key': WEROCKET_AGENT_HEADER_KEY,
            'Content-Type': 'application/json',
        }

        endpoint = f"{final_base_url}/wp-json{route}"
        print(f"      {log_label} plugin {plugin_path} sur : {endpoint}")

        try:
            response = session.post(endpoint, json=payload, headers=headers, timeout=(15, read_timeout), verify=True)
        except requests.exceptions.ReadTimeout:
            # Le serveur a reçu la requête mais n'a pas répondu à temps : WordPress a pu terminer l'action.
            # Formulé sans « Délai de réponse » pour que le job ne compte pas ce site comme injoignable.
            return {'success': False, 'error': f"Pas de réponse de l'agent après {read_timeout} s : l'action a pu aboutir quand même"}

        try:
            data = response.json()
        except (json.JSONDecodeError, ValueError):
            data = _salvage_agent_json(response.text) if response.status_code == 200 else None
            if isinstance(data, dict) and data.get('success'):
                data.setdefault('warning', 'unexpected_output')
        code = data.get('code') if isinstance(data, dict) else None

        if response.status_code == 200 and isinstance(data, dict):
            if data.get('success'):
                result = {'success': True, 'message': data.get('message', default_message)}
                if data.get('warning'):
                    result['warning'] = data['warning']
                return result
            return {'success': False, 'error': data.get('message', 'Erreur inconnue depuis WordPress')}
        if response.status_code == 404 and code in (None, 'rest_no_route'):
            name = route.rsplit('/', 1)[-1]
            return {'success': False, 'error': f'404 - Route {name} non disponible (agent WP à mettre à jour, version {min_version} minimum)'}
        # Erreur PHP fatale (pendant les hooks du plugin) : WordPress répond 500 sans passer par l'agent, en
        # HTML ou avec son JSON générique internal_server_error. L'état final n'est pas connu : WordPress
        # enregistre le plugin comme actif avant certains hooks, il peut donc être actif malgré l'erreur.
        has_message = isinstance(data, dict) and bool(data.get('message'))
        if response.status_code == 500 and (code == 'internal_server_error' or not has_message):
            verb = {'activate': "l'activation", 'deactivate': 'la désactivation'}.get(action, "l'opération")
            return {'success': False, 'error': f"Erreur PHP fatale du plugin pendant {verb} (HTTP 500)"}
        if isinstance(data, dict) and data.get('message'):
            detail = data['message']
            wp_code = data.get('data', {}).get('wp_error_code') if isinstance(data.get('data'), dict) else None
            if wp_code:
                detail = f"{detail} [{wp_code}]"
            return {'success': False, 'error': f"{detail} (HTTP {response.status_code})"[:200]}
        return {'success': False, 'error': f'HTTP {response.status_code}'}

    except Exception as e:
        return {'success': False, 'error': describe_request_error(e)}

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

def update_core_via_agent(url: str) -> dict:
    """
    Déclenche la mise à jour du core WordPress via l'Agent WeRocket.
    Timeout élevé (60s) pour laisser WP télécharger et installer le core.
    """
    if not AGENT_AVAILABLE:
        return {'success': False, 'error': 'Agent non configuré (variables .env manquantes)'}

    try:
        session = requests.Session()
        session.headers.update({
            'User-Agent': 'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36'
        })

        final_base_url = _resolve_final_base_url(session, url)

        timestamp = int(time.time())
        route = "/werocket/v1/update-core"
        message = f"{final_base_url}|{timestamp}|{route}"
        signature = _signing_key.sign(message.encode('utf-8')).signature.hex()

        payload = {
            'timestamp': timestamp,
            'signature': signature,
        }

        headers = {
            'X-WeRocket-Key': WEROCKET_AGENT_HEADER_KEY,
            'Content-Type': 'application/json',
            'User-Agent': 'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36'
        }

        endpoint = f"{final_base_url}/wp-json/werocket/v1/update-core"
        print(f"      🔧 Mise à jour du core WordPress sur : {endpoint}")

        response = session.post(
            endpoint,
            json=payload,
            headers=headers,
            timeout=60,
            verify=True
        )

        if response.status_code == 200:
            try:
                data = response.json()
                if data.get('success'):
                    return {'success': True, 'message': data.get('message', 'WordPress mis à jour'), 'version': data.get('version')}
                return {'success': False, 'error': data.get('message', 'Erreur inconnue depuis WordPress')}
            except json.JSONDecodeError:
                return {'success': False, 'error': 'Réponse non-JSON depuis WordPress'}

        elif response.status_code == 404:
            return {'success': False, 'error': "404 - Route update-core non disponible (plugin WeRocket Agent à mettre à jour)"}
        elif response.status_code == 403:
            return {'success': False, 'error': '403 - Accès refusé (clé invalide)'}

        return {'success': False, 'error': f'HTTP {response.status_code}'}

    except Exception as e:
        return {'success': False, 'error': describe_request_error(e)}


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
