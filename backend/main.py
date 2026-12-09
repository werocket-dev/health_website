import os

# ⚠️ Doit être défini AVANT tout subprocess.run() dans ce process. Sur macOS,
# lancer un sous-processus (fork+exec) depuis un process devenu multi-thread
# (uvloop + clients réseau async) fait planter les handlers post-fork de
# Network.framework/os_log ("multi-threaded process forked" / "crashed on
# child side of fork pre-exec"). Sans effet sur Linux (production/Dokploy),
# où ce mécanisme Objective-C n'existe pas.
os.environ.setdefault("OBJC_DISABLE_INITIALIZE_FORK_SAFETY", "YES")

import asyncio
import json
from datetime import datetime
import re
import secrets
import sentry_sdk
from sentry_sdk.integrations.fastapi import FastApiIntegration
from sentry_sdk.integrations.starlette import StarletteIntegration
from fastapi import FastAPI, BackgroundTasks, HTTPException, Request, Depends, Header, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from starlette.background import BackgroundTask
from pydantic import BaseModel
from typing import List, Optional
from dotenv import load_dotenv
from audit_engine import (
    run_audit,
    update_plugin_via_agent,
    update_core_via_agent,
    delete_theme_via_agent,
    delete_plugin_via_agent,
    deactivate_plugin_via_agent,
    activate_plugin_via_agent,
    activate_license_via_agent,
    install_plugin_zip,
    refresh_site_in_results,
    set_plugin_active_in_results,
    call_pb_worker,
)
from services.config import RESULTS_FILE, LAST_AUDIT_FILE, scope_files
from services.pocketbase_client import is_php_obsolete
from services import actions, audit_report, breakdance_zip, captures, eval_sites, ia_verdicts, job_guard, mailer, operations_log, plugin_zip, update_history, url_guard

# Chargement des variables d'environnement
load_dotenv()

# Initialisation Sentry (désactivé si SENTRY_DSN absent)
_sentry_dsn = os.getenv("SENTRY_DSN")
if _sentry_dsn:
    sentry_sdk.init(
        dsn=_sentry_dsn,
        integrations=[StarletteIntegration(), FastApiIntegration()],
        traces_sample_rate=float(os.getenv("SENTRY_TRACES_SAMPLE_RATE", "0.1")),
        environment=os.getenv("ENVIRONMENT", "development"),
    )
    print("✅ Sentry activé")

# Clé partagée avec le proxy serveur du frontend (jamais exposée au navigateur) —
# protège l'API contre un accès direct par quiconque trouve l'URL publique.
_BACKEND_API_KEY = os.getenv("BACKEND_API_KEY")

def _check_site_url(url: str, require_known: bool = True):
    """Le backend signe et envoie des ordres à l'URL reçue : on refuse tout ce qui n'est
    pas un site public connu (SSRF vers localhost, métadonnées cloud, réseau interne)."""
    try:
        url_guard.validate_site_url(url, require_known=require_known)
    except url_guard.UrlRejected as e:
        raise HTTPException(status_code=400, detail=str(e))

async def _check_site_urls(urls: List[str]):
    """Valide plusieurs URLs d'un coup : la liste des sites connus est lue une seule fois, et les
    résolutions DNS (bloquantes) tournent hors de la boucle d'événements."""
    known = url_guard.known_hosts()

    def check_all():
        for url in urls:
            url_guard.validate_site_url(url, known=known)

    import asyncio
    try:
        await asyncio.to_thread(check_all)
    except url_guard.UrlRejected as e:
        raise HTTPException(status_code=400, detail=str(e))

def _read_entries(path: str) -> list:
    """Entrées d'un fichier de résultats ; fichier absent ou illisible : liste vide."""
    try:
        with open(path, "r", encoding="utf-8") as f:
            entries = json.load(f)
    except (OSError, ValueError):
        return []
    return [e for e in entries if isinstance(e, dict)]

def _results_files(scope: str) -> tuple[str, str]:
    """(fichier de résultats, fichier du dernier audit) du parc ou de l'onglet Test."""
    try:
        return scope_files(scope)
    except ValueError:
        raise HTTPException(status_code=400, detail="scope invalide (parc ou test)")

def require_api_key(x_api_key: str = Header(default="")):
    # Comparaison en octets : compare_digest lève une TypeError sur du non-ASCII (500 au lieu de 401).
    if not _BACKEND_API_KEY or not secrets.compare_digest(x_api_key.encode("utf-8"), _BACKEND_API_KEY.encode("utf-8")):
        raise HTTPException(status_code=401, detail="Clé API manquante ou invalide")

# État de progression de l'audit en cours (partagé entre background task et API)
_audit_progress: dict = {"status": "idle", "percent": 0, "label": ""}

def _on_progress(data: dict):
    _audit_progress.update(data)

def _send_audit_mail(started_at: str, error: Optional[str] = None) -> None:
    """Mail de fin d'audit complet (contenu du bloc « À traiter »), ou d'audit interrompu.
    Ne lève jamais : un envoi raté ne doit pas faire passer l'audit pour un échec. Un refus
    de Brevo (clé expirée, IP non autorisée...) part dans Sentry, sinon on ne recevrait plus
    rien sans s'en rendre compte."""
    if not mailer.is_configured():
        print("[mail] envoi ignoré : BREVO_API_KEY, MAIL_FROM ou MAIL_TO manquant")
        return
    # Par défaut l'URL du frontend déjà configurée pour le CORS (localhost est ignoré par le mail).
    dashboard_url = os.getenv("DASHBOARD_URL") or os.getenv("FRONTEND_URL")
    try:
        if error:
            subject, html, text = audit_report.render_failure(error, started_at, dashboard_url)
        else:
            recap = _compute_recap_from_results(_read_entries(RESULTS_FILE))
            subject, html, text = audit_report.render_success(
                recap, audit_report.fetch_latest_wordpress(), started_at,
                _read_last_audit_finished_at(LAST_AUDIT_FILE) or operations_log.now_utc(), dashboard_url)
        mailer.send(subject, html, text)
    except Exception as e:
        print(f"[mail] ❌ mail de fin d'audit non envoyé : {e}")
        sentry_sdk.capture_exception(e)

async def _run_audit_locked(sites_list, progress_callback, limit, random_sample, scope):
    """
    Empêche deux audits de tourner en même temps (ex. deux onglets ouverts,
    ou double-clic malgré la désactivation du bouton côté front) — deux
    run_audit() concurrents se marchent dessus sur results.json et sur
    l'écriture PocketBase groupée.
    """
    started_at = operations_log.now_utc()
    # Audit complet, nouveaux sites, échantillon tiré au hasard ou choisi (onglet Test).
    detail = (f"{len(sites_list)} site(s)" if sites_list is not None
              else f"{limit} site(s) au hasard" if limit else "tout le parc")
    # Mail seulement pour l'audit complet du parc (nuit du dimanche au lundi, ou lancé à la main) :
    # pas pour l'onglet Test, un échantillon ou l'ajout d'un nouveau site.
    full_audit = scope == "parc" and sites_list is None and not limit
    try:
        await run_audit(sites_list, progress_callback, limit, random_sample, scope)
        operations_log.record("audit", started_at=started_at, scope=scope, detail=detail)
        if full_audit:
            await asyncio.to_thread(_send_audit_mail, started_at)
    except Exception as e:
        # Sans ça le statut restait « running » à jamais : le front sondait /api/progress
        # sans fin et la barre ne bougeait plus.
        print(f"[audit] ❌ audit interrompu : {e}")
        sentry_sdk.capture_exception(e)
        reason = (str(e).splitlines() or [type(e).__name__])[0][:200]
        _audit_progress.update({"status": "error", "percent": 0, "label": f"Audit interrompu : {reason}"})
        operations_log.record("audit", started_at=started_at, status="error", scope=scope, detail=reason)
        if full_audit:
            await asyncio.to_thread(_send_audit_mail, started_at, reason)
    finally:
        _audit_progress["_locked"] = False

# Initialisation FastAPI
app = FastAPI(
    title="WeRocket Maintenance API",
    description="API pour auditer les sites WordPress",
    version="1.0.0"
)

# Configuration CORS — le frontend n'appelle plus ce backend depuis le
# navigateur (il passe par son propre proxy serveur), donc ceci ne sert
# plus que de garde-fou pour des appels directs/tests.
app.add_middleware(
    CORSMiddleware,
    allow_origins=[os.getenv("FRONTEND_URL", "http://localhost:3000")],
    allow_methods=["*"],
    allow_headers=["*"],
)

# ============================================================================
# MODÈLES PYDANTIC (Ce que le Front envoie/reçoit)
# ============================================================================

class ScanRequest(BaseModel):
    url: Optional[str] = None # Si absent : audit sur les sites actifs en BDD (voir `limit`)
    client_name: Optional[str] = "Client API"
    limit: Optional[int] = None # Borne le nombre de sites (audit de test), ignoré si `url` est fourni
    random_sample: Optional[bool] = False # Tire `limit` sites au hasard plutôt que les premiers, ignoré si `url` est fourni
    urls: Optional[List[str]] = None # Sites précis à auditer (onglet Test), prioritaire sur `limit`
    scope: str = "parc" # "test" : résultats écrits dans leurs propres fichiers, le parc n'est pas touché

class ScanResponse(BaseModel):
    message: str
    status: str
    url: str

class PluginUpdateRequest(BaseModel):
    url: str
    plugin_slug: str

class PluginUpdateResponse(BaseModel):
    success: bool
    message: str
    # Le plugin l'était avant la demande (lecture périmée) : rien n'a été fait, et ce n'est pas une erreur.
    already_up_to_date: bool = False

class ThemeDeleteRequest(BaseModel):
    url: str
    theme_slug: str

class ThemeDeleteResponse(BaseModel):
    success: bool
    message: str

class LicenseActivateRequest(BaseModel):
    url: str
    license_key: str

class LicenseActivateResponse(BaseModel):
    success: bool
    message: str

class CoreUpdateRequest(BaseModel):
    url: str

class CoreUpdateResponse(BaseModel):
    success: bool
    message: str
    version: Optional[str] = None

# ============================================================================
# RÉCAP — calculé depuis results.json (l'audit affiché dans le tableau),
# jamais depuis tout l'historique PocketBase, pour rester cohérent avec ce
# que montre l'onglet Résultats.
# ============================================================================

_RISK_RE = re.compile(r"-\s*(CRITIQUE|ÉLEVÉ|MOYEN|FAIBLE|INCONNU|AUCUN)\s*:")
_PLUGIN_NAME_RE = re.compile(r"^\S+\s+(.+?)\s+\(")
_PLUGIN_VERSIONS_RE = re.compile(r"\(([^()]*→[^()]*)\)")

def _parse_plugin_updates(mises_a_jour: str) -> list[dict]:
    """Reparse la chaîne 'slug||emoji Nom (v1 → v2) - RISQUE: message, ...'
    (même format que celui affiché dans le tableau) en entrées structurées."""
    if not mises_a_jour or mises_a_jour == "Aucune":
        return []
    entries = []
    for chunk in mises_a_jour.split(", "):
        slug, text = chunk.split("||", 1) if "||" in chunk else ("", chunk)
        risk_match = _RISK_RE.search(text)
        name_match = _PLUGIN_NAME_RE.match(text)
        versions_match = _PLUGIN_VERSIONS_RE.search(text)
        entries.append({
            "slug": slug or (name_match.group(1) if name_match else text[:40]),
            "name": name_match.group(1) if name_match else (slug or text[:40]),
            "risk": risk_match.group(1) if risk_match else "INCONNU",
            "versions": versions_match.group(1).strip() if versions_match else None,
            "message": text[risk_match.end():].strip() if risk_match else None,
            # Mise à jour possible depuis la fiche : il faut le vrai slug et une nouvelle version.
            "updatable": bool(slug) and "→" in text,
        })
    return entries

def _installed_by_slug(plugins_installed: list | None) -> dict:
    """Plugins installés, retrouvables par le slug déclaré par l'agent ou, à défaut, par leur dossier."""
    index = {}
    for p in plugins_installed or []:
        for key in (p.get("slug"), (p.get("path") or "").split("/")[0]):
            if key:
                index.setdefault(key, p)
    return index

def _is_manageable_plugin_path(path: str) -> bool:
    """Plugin qu'on peut activer, désactiver ou supprimer depuis l'interface : chemin dossier/fichier.php
    accepté par l'agent (pas un plugin d'un seul fichier ni un dossier à points), et jamais l'agent WeRocket."""
    return bool(_PLUGIN_PATH_RE.match(path or "")) and path.split("/")[0] != AGENT_PLUGIN_FOLDER

def _deletable_path(plugin: dict) -> Optional[str]:
    """Chemin dossier/fichier.php du plugin, s'il est gérable depuis l'interface (sinon None)."""
    path = plugin.get("path") or ""
    return path if _is_manageable_plugin_path(path) else None

def _still_pending(updates_needed: list | None, slug: str) -> bool:
    """La mise à jour du plugin `slug` est-elle encore en attente après relecture du site ? Une mise à jour
    sans slug connu est rangée sous le nom du plugin (voir _parse_plugin_updates) : on compare aux deux."""
    return any(slug in (u["slug"], u["name"]) for u in _parse_plugin_updates(", ".join(updates_needed or [])))

def _site_plugin_updates(d: dict) -> list[dict]:
    """Mises à jour en attente du site, avec l'état du plugin installé correspondant (lu par l'agent) :
    `is_active` (None si inconnu, site lu par scraping) et `plugin_path` (dossier/fichier.php, None si
    le plugin ne peut pas être supprimé depuis l'interface)."""
    installed = _installed_by_slug(d.get("plugins_installed"))
    updates = []
    for u in _parse_plugin_updates(d.get("mises_a_jour") or ""):
        plugin = installed.get(u["slug"]) or {}
        updates.append({**u, "is_active": plugin.get("is_active"), "plugin_path": _deletable_path(plugin)})
    return updates

def _inactive_plugins(d: dict) -> list[dict]:
    """Plugins installés mais désactivés (lus par l'agent ; l'agent WeRocket lui-même n'est jamais listé)."""
    # Seulement ceux qu'on peut supprimer depuis l'interface (même règle que l'onglet Supprimer).
    return [
        {"name": p.get("name") or path, "path": path, "version": p.get("version")}
        for p in d.get("plugins_installed") or []
        if p.get("is_active") is False and (path := _deletable_path(p))
    ]

def _is_unused_theme(theme: dict) -> bool:
    """Thème supprimable : ni le thème actif, ni le parent du thème actif."""
    return not theme.get("is_active") and not theme.get("is_parent_of_active")

def _is_http_error(d: dict) -> bool:
    status = d.get("http_status")
    return isinstance(status, int) and status >= 400

def _captures_invalides(d: dict) -> bool:
    """Captures d'une page d'erreur ou de la maintenance WordPress : leur score IA n'a pas de sens."""
    return _is_http_error(d) or bool(d.get("maintenance_bloquee"))

# Dossier de l'agent WeRocket côté WordPress : jamais proposé (suppression, activation, désactivation).
AGENT_PLUGIN_FOLDER = "werocket-agent"

def _compute_installed_plugins(data: list[dict]) -> list[dict]:
    """Tous les plugins installés (pas seulement ceux à mettre à jour), groupés par chemin
    dossier/fichier.php : sert à l'onglet « Gérer un plugin ». L'agent WeRocket est exclu : il
    refuse de se supprimer ou de se désactiver lui-même, inutile de le proposer."""
    installed_agg: dict[str, dict] = {}
    for d in data:
        for p in d.get("plugins_installed") or []:
            path = p.get("path") or ""
            # Un plugin d'un seul fichier (hello.php) ou au nom à points échouerait en 400 pour tout le job.
            if not _is_manageable_plugin_path(path):
                continue
            agg = installed_agg.setdefault(path, {"plugin_name": p.get("name") or path, "sites": {}})
            agg["sites"][d.get("url")] = {
                "client": d.get("client"), "url": d.get("url"),
                "version": p.get("version"), "is_active": p.get("is_active"),
            }
    return sorted(
        (
            {
                "plugin_path": path,
                "plugin_name": v["plugin_name"],
                "sites_count": len(v["sites"]),
                "sites": list(v["sites"].values()),
            }
            for path, v in installed_agg.items()
        ),
        key=lambda x: (-x["sites_count"], x["plugin_name"].lower()),
    )

# Santé visuelle : une seule règle partout (tableau de bord, filtres de la page Sites) — le
# pire score des 3 captures (accueil, contact, mobile), avec les seuils du modèle (tf_worker) :
# > 70 OK, > 50 à vérifier, sinon à corriger.
IA_SEUIL_OK = 70
IA_SEUIL_A_VERIFIER = 50
_IA_CAPTURES = (("accueil", "ia_status", "ia_score"),
                ("contact", "ia_status_contact", "ia_score_contact"),
                ("mobile", "ia_status_mobile", "ia_score_mobile"))

def _ia_scores(d: dict) -> dict:
    """Scores des captures réellement analysées ({} si aucune : site jamais capturé ou capture en échec)."""
    return {
        label: int(d.get(score_key) or 0)
        for label, status_key, score_key in _IA_CAPTURES
        if d.get(status_key) and d.get(status_key) not in ("N/A", "ERREUR")
    }

def _ia_classe(scores: dict) -> Optional[str]:
    """« a_corriger », « a_verifier », « ok », ou None sans score."""
    if not scores:
        return None
    pire = min(scores.values())
    if pire > IA_SEUIL_OK:
        return "ok"
    return "a_verifier" if pire > IA_SEUIL_A_VERIFIER else "a_corriger"

def _compute_ia_sante(data: list[dict]) -> dict:
    """Répartition du parc selon le pire score IA. Les sites en erreur HTTP ou bloqués en maintenance
    sont comptés à part : leur capture est une page d'erreur, le score n'a pas de sens."""
    sante = {"a_corriger": [], "a_verifier": [], "ok": 0, "sans_score": 0, "erreur_http": 0}
    for d in data:
        if _captures_invalides(d):
            sante["erreur_http"] += 1
            continue
        scores = _ia_scores(d)
        classe = _ia_classe(scores)
        if classe is None:
            sante["sans_score"] += 1
        elif classe == "ok":
            sante["ok"] += 1
        else:
            pire = min(scores, key=scores.get)
            sante[classe].append({"client": d.get("client"), "url": d.get("url"), "scores": scores,
                                  "pire_capture": pire, "pire_score": scores[pire]})
    for classe in ("a_corriger", "a_verifier"):
        sante[classe].sort(key=lambda s: (s["pire_score"], s["client"] or ""))
    return sante

def _compute_recap_from_results(data: list[dict]) -> dict:
    # Sites dont l'accueil répond 4xx/5xx (403 pare-feu, 500 erreur critique...) :
    # la capture est alors une page d'erreur, le score IA n'a pas de sens — on les
    # liste à part au lieu de les mélanger aux faux positifs visuels.
    http_erreur = sorted(
        ({"client": d.get("client"), "url": d.get("url"), "http_status": d["http_status"]} for d in data if _is_http_error(d)),
        key=lambda s: (-s["http_status"], s["client"] or ""),
    )

    plugin_agg: dict[str, dict] = {}
    for d in data:
        for p in _site_plugin_updates(d):
            agg = plugin_agg.setdefault(p["slug"], {"plugin_name": p["name"], "sites": {}, "risk_counts": {}})
            # dict clé=url plutôt qu'un set : un site ne doit apparaître qu'une
            # fois par plugin même s'il a plusieurs entrées de MAJ pour lui
            # (ne devrait pas arriver, mais mieux vaut être robuste)
            agg["sites"][d.get("url")] = {
                "client": d.get("client"), "url": d.get("url"), "risk": p["risk"],
                "versions": p["versions"], "is_active": p["is_active"], "plugin_path": p["plugin_path"],
            }
            agg["risk_counts"][p["risk"]] = agg["risk_counts"].get(p["risk"], 0) + 1
    plugin_frequency = sorted(
        [
            {
                "plugin_slug": slug,
                "plugin_name": v["plugin_name"],
                "sites_count": len(v["sites"]),
                "risk_counts": v["risk_counts"],
                "sites": list(v["sites"].values()),
            }
            for slug, v in plugin_agg.items()
        ],
        key=lambda x: x["sites_count"],
        reverse=True,
    )

    php_obsolete = [
        {"client": d.get("client"), "url": d.get("url"), "php_version": d.get("php_version")}
        for d in data
        if is_php_obsolete(d.get("php_version") or "")
    ]

    methode_counts: dict[str, int] = {}
    for d in data:
        methode = d.get("methode") or "Inconnu"
        methode_counts[methode] = methode_counts.get(methode, 0) + 1

    # Licences Breakdance jamais vérifiées (status "a_verifier") OU explicitement
    # invalides/désactivées (valid=False) — pas juste les jamais-contrôlées.
    breakdance_licenses_a_verifier = [
        {"client": d.get("client"), "url": d.get("url"), "valid": lic.get("valid"), "plugin_version": lic.get("plugin_version")}
        for d in data
        for lic in [(d.get("licenses") or {}).get("breakdance")]
        if lic and lic.get("valid") is not True
    ]

    # Sites avec au moins un thème inutilisé (ni actif, ni parent du thème actif) : à supprimer depuis
    # la fiche du site. Le nombre de thèmes installés ne compte pas (un thème enfant et son parent, c'est 2).
    # Clé historique « sites_trop_de_themes » gardée : le récap de secours PocketBase la renvoie aussi.
    sites_trop_de_themes = sorted(
        (
            {"client": d.get("client"), "url": d.get("url"), "themes_count": len(themes), "themes": themes}
            for d in data
            for themes in [d.get("themes") or []]
            if any(_is_unused_theme(t) for t in themes)
        ),
        key=lambda s: sum(_is_unused_theme(t) for t in s["themes"]),
        reverse=True,
    )

    return {
        "total_sites": len(data),
        "ia_sante": _compute_ia_sante(data),
        # Versions WordPress du parc : le front les compare à la dernière version publiée.
        "wp_versions": [
            {"client": d.get("client"), "url": d.get("url"), "version": d.get("wp_version")}
            for d in data
            # Version réelle seulement : « N/A (Scraping) » veut dire inconnue, pas ancienne.
            if re.match(r"^\d+(\.\d+)*$", str(d.get("wp_version") or ""))
        ],
        "http_erreur": http_erreur,
        "plugin_frequency": plugin_frequency,
        "php_obsolete": php_obsolete,
        "methode_counts": methode_counts,
        "breakdance_licenses_a_verifier": breakdance_licenses_a_verifier,
        "sites_trop_de_themes": sites_trop_de_themes,
        # Sites ayant des plugins désactivés : souvent inutiles, à supprimer (surtout s'ils ont une faille).
        "plugins_inactifs": [
            {"client": d.get("client"), "url": d.get("url"), "plugins": inactive}
            for d in data
            for inactive in [_inactive_plugins(d)]
            if inactive
        ],
    }

# ============================================================================
# ROUTES API
# ============================================================================

@app.on_event("startup")
def check_pocketbase():
    # PocketBase n'est qu'un secours (results.json est la source principale) :
    # une route publique lente/injoignable ne doit jamais empêcher l'API de
    # démarrer. Avant, ce check bloquait le démarrage jusqu'à ~25 min (15
    # tentatives) puis faisait planter tout le conteneur en boucle.
    try:
        call_pb_worker("ping", timeout=10)
    except Exception as e:
        print(f"⚠️  PocketBase injoignable au démarrage ({e}) — l'API démarre quand même.")

@app.get("/")
async def root():
    return {"message": "🚀 WeRocket Maintenance API is running!"}

@app.post("/api/scan", response_model=ScanResponse, dependencies=[Depends(require_api_key)])
async def launch_scan(
    request: Request,
    background_tasks: BackgroundTasks,
    scan_request: Optional[ScanRequest] = None,
):
    """
    Lance l'audit en tâche de fond (ne bloque pas l'interface)
    """
    print(f"[audit] /api/scan from {request.client.host} origin={request.headers.get('origin')} limit={scan_request.limit if scan_request else None}")

    if _audit_progress.get("_locked"):
        raise HTTPException(status_code=409, detail="Un audit est déjà en cours — attends qu'il se termine.")

    scope = scan_request.scope if scan_request else "parc"
    _results_files(scope)  # valide le scope

    limit = None
    random_sample = False
    if scan_request and scan_request.urls is not None:
        if scope != "test":
            raise HTTPException(status_code=400, detail="Le choix de sites n'est possible que dans l'onglet Test")
        urls = list(dict.fromkeys(scan_request.urls))
        if not urls:  # une liste vide ne doit pas retomber sur l'audit de tout le parc
            raise HTTPException(status_code=400, detail="Aucun site sélectionné")
        await _check_site_urls(urls)  # sites connus uniquement
        names = {e.get("url"): e.get("client") for e in _read_entries(RESULTS_FILE)}
        sites_list = [{"Client": names.get(u) or u, "URL": u} for u in urls]
    elif scan_request and scan_request.url:
        _check_site_url(scan_request.url, require_known=False)  # nouveau site possible : seul le contrôle d'IP
        sites_list = [{"Client": scan_request.client_name, "URL": scan_request.url}]
    else:
        sites_list = None  # Le moteur lira les sites actifs depuis PocketBase
        limit = scan_request.limit if scan_request else None
        random_sample = bool(scan_request and scan_request.random_sample)

    _audit_progress.update({"status": "running", "percent": 0, "label": "Démarrage de l'audit...", "_locked": True})
    background_tasks.add_task(_run_audit_locked, sites_list, _on_progress, limit, random_sample, scope)

    return ScanResponse(
        message="Audit lancé en arrière-plan 🚀",
        status="pending",
        url=scan_request.url if scan_request and scan_request.url else ("BDD" + (f" (limité à {limit})" if limit else ""))
    )

@app.post("/api/sync-notion", dependencies=[Depends(require_api_key)])
async def sync_notion(background_tasks: BackgroundTasks):
    """
    Appelé chaque soir par le cron Dokploy, avant l'audit de nuit : aligne PocketBase sur Notion
    (ajoute les sites « Mis en ligne », désactive ceux qui ne le sont plus), puis audite tout de suite les nouveaux
    (en tâche de fond, fusionnés dans results.json sans toucher au reste du parc).
    """
    try:
        result = await asyncio.to_thread(call_pb_worker, "sync_notion", None, 120)
    except Exception as e:
        sentry_sdk.capture_exception(e)
        raise HTTPException(status_code=502, detail=f"Synchronisation Notion échouée : {str(e)[:200]}")

    created = result.get("created", [])
    audit_started = False
    if created and not _audit_progress.get("_locked"):
        _audit_progress.update({"status": "running", "percent": 0, "label": "Audit des nouveaux sites...", "_locked": True})
        background_tasks.add_task(_run_audit_locked, created, _on_progress, None, False, "parc")
        audit_started = True

    print(f"[notion] {len(created)} nouveau(x), {result.get('updated', 0)} mis à jour, {len(result.get('deactivated', []))} désactivé(s), {len(result.get('reactivated', []))} réactivé(s), audit lancé : {audit_started}")
    return {
        "notion_total": result.get("notion_total", 0),
        "created": [{"client": c["project_name"], "url": c["site_url"]} for c in created],
        "updated": result.get("updated", 0),
        "deactivated": result.get("deactivated", []),
        "reactivated": result.get("reactivated", []),
        "audit_started": audit_started,
    }

def _site_plugins_before(url: str) -> list[dict]:
    """Plugins du site d'après sa dernière lecture (parc, sinon onglet Test) : versions et état actif
    avant la mise à jour. [] si le site n'y figure pas."""
    for scope in ("parc", "test"):
        for d in _read_entries(_results_files(scope)[0]):
            if d.get("url") == url and d.get("plugins_installed"):
                return d["plugins_installed"]
    return []

def _restore_activation(url: str, updated_path: Optional[str], before: list[dict], after: list[dict]) -> dict:
    """Filet de sécurité : WordPress désactive un plugin actif avant d'en remplacer les fichiers, et
    l'agent ne le réactive qu'après une mise à jour réussie, sans vérifier. Pendant ce temps, des
    extensions qui en dépendent (ex. extensions WooCommerce) peuvent se désactiver elles-mêmes, et
    personne ne les rallume. On réactive donc tout plugin actif avant la mise à jour et relu inactif
    après — jamais un plugin qui était déjà inactif. Le plugin mis à jour passe en premier : les
    extensions refusent souvent de s'activer sans lui.
    Renvoie {"reactivated": [noms], "failed": [(nom, erreur)]}."""
    after_by_path = {p.get("path"): p for p in after if p.get("path")}
    to_restore = [p for p in before
                  if p.get("is_active") and p.get("path") in after_by_path
                  and after_by_path[p["path"]].get("is_active") is False]
    to_restore.sort(key=lambda p: p["path"] != updated_path)
    out = {"reactivated": [], "failed": []}
    for p in to_restore:
        path, name = p["path"], p.get("name") or p["path"]
        if not _is_manageable_plugin_path(path):
            out["failed"].append((name, "plugin non géré par l'agent (chemin non reconnu)"))
            continue
        res = activate_plugin_via_agent(url, path)
        if res.get("success"):
            set_plugin_active_in_results(url, path, True)
            out["reactivated"].append(name)
            print(f"[audit] ♻️  update-plugin : {path} resté désactivé sur {url}, réactivé")
        else:
            error = res.get("error", "Erreur inconnue")
            out["failed"].append((name, error))
            print(f"[audit] ❌ update-plugin : {path} resté désactivé sur {url}, réactivation échouée : {error}")
            if job_guard.classify_error(error) != "other":
                break  # site qui bloque ou ne répond plus : inutile d'insister sur les suivants
    return out

@app.post("/api/update-plugin", response_model=PluginUpdateResponse, dependencies=[Depends(require_api_key)])
async def update_plugin(request: Request, body: PluginUpdateRequest):
    """
    Déclenche la mise à jour d'un plugin spécifique via l'Agent WordPress, vérifie que les plugins
    actifs le sont restés (sinon les réactive) et inscrit la demande dans l'historique des mises à jour.
    """
    print(f"[audit] /api/update-plugin from {request.client.host} url={body.url} plugin={body.plugin_slug}")
    _check_site_url(body.url)
    import asyncio
    plugins_before = _site_plugins_before(body.url)
    before = _installed_by_slug(plugins_before).get(body.plugin_slug)
    result = await asyncio.to_thread(update_plugin_via_agent, body.url, body.plugin_slug)
    error = None if result.get('success') else result.get('error', 'Erreur inconnue')

    # Relecture du site : toujours après un succès. Après un échec, la mise à jour affichée vient
    # peut-être d'une lecture périmée (plugin déjà mis à jour entre-temps, par exemple automatiquement
    # par WordPress), et des plugins ont pu rester désactivés : on relit — sauf si le site bloque ou ne
    # répond pas, une requête de plus ne ferait qu'augmenter le risque de bannissement.
    refresh = {'success': False}
    if error is None or job_guard.classify_error(error) == "other":
        refresh = await asyncio.to_thread(refresh_site_in_results, body.url)
        if not refresh.get('success'):
            print(f"[audit] ⚠️  results.json non rafraîchi pour {body.url}: {refresh.get('error')}")
    plugins_after = (refresh.get('plugins_installed') or []) if refresh.get('success') else []
    after = _installed_by_slug(plugins_after).get(body.plugin_slug)
    pending = bool(refresh.get('success')) and _still_pending(refresh.get('updates_needed'), body.plugin_slug)
    updated_path = (after or before or {}).get("path")
    restore = await asyncio.to_thread(_restore_activation, body.url, updated_path, plugins_before, plugins_after)

    already_up_to_date = False
    if error is None and pending:
        # L'agent répond « Déjà à jour » (succès) quand WordPress ne peut pas télécharger la mise à jour
        # (ex. licence Breakdance refusée) : la vérité, c'est la relecture du site.
        status, message = "error", "Mise à jour non appliquée (toujours en attente sur le site)"
    elif error is None:
        status, message = "updated", result.get('message', 'Plugin mis à jour avec succès')
    elif after and not pending:
        # « Déjà à jour » seulement si le plugin est bien installé et n'a plus de mise à jour en attente.
        version = after.get('version')
        status, already_up_to_date = "already_up_to_date", True
        message = f"Déjà à jour ({version})" if version else "Déjà à jour"
    else:
        status, message = "error", error

    if restore["reactivated"]:
        message += f" — resté(s) désactivé(s) puis réactivé(s) : {', '.join(restore['reactivated'])}"
    if restore["failed"]:
        # Mis à jour ou non, un plugin éteint sur le site est une erreur à montrer.
        status = "error"
        message += " — ⚠️ resté(s) DÉSACTIVÉ(s) sur le site : " + ", ".join(f"{n} ({e})" for n, e in restore["failed"])
    if any(p.get("is_active") for p in plugins_before) and not refresh.get('success'):
        message += " — état actif des plugins non vérifié"

    is_active_after = (after or {}).get("is_active")
    if (after or before or {}).get("name") in restore["reactivated"]:
        is_active_after = True
    update_history.record({
        "url": body.url,
        "plugin_slug": body.plugin_slug,
        "plugin_name": (after or before or {}).get("name") or body.plugin_slug,
        "status": status,
        "old_version": (before or {}).get("version"),
        "new_version": (after or {}).get("version"),
        "was_active": (before or {}).get("is_active"),
        "is_active": is_active_after,
        "reactivated": restore["reactivated"],
        "still_inactive": [n for n, _ in restore["failed"]],
        "message": message,
    })

    if status == "error":
        print(f"[audit] ❌ update-plugin échoué pour {body.url} ({body.plugin_slug}): {message}")
        raise HTTPException(status_code=400, detail=message)
    if already_up_to_date:
        print(f"[audit] ✅ update-plugin : {body.plugin_slug} déjà à jour sur {body.url}")
    return PluginUpdateResponse(success=True, already_up_to_date=already_up_to_date, message=message)

@app.get("/api/plugins/update-history", dependencies=[Depends(require_api_key)])
def plugin_update_history(since: Optional[str] = None, until: Optional[str] = None, url: Optional[str] = None,
                          plugin: Optional[str] = None, limit: int = Query(200, ge=1, le=update_history.MAX_ENTRIES)):
    """Historique des mises à jour de plugins lancées depuis la plateforme, la plus récente d'abord.
    since/until : AAAA-MM-JJ (UTC, inclus) ; plugin : slug exact."""
    for d in (since, until):
        if d and not re.fullmatch(r"\d{4}-\d{2}-\d{2}", d):
            raise HTTPException(status_code=400, detail="Date attendue au format AAAA-MM-JJ")
    return {"updates": update_history.read(limit=limit, since=since, until=until, url=url, plugin=plugin)}

@app.post("/api/delete-theme", response_model=ThemeDeleteResponse, dependencies=[Depends(require_api_key)])
async def delete_theme(request: Request, body: ThemeDeleteRequest):
    """
    Supprime un thème WordPress inutilisé via l'Agent.
    """
    print(f"[audit] /api/delete-theme from {request.client.host} url={body.url} theme={body.theme_slug}")
    _check_site_url(body.url)
    import asyncio
    result = await asyncio.to_thread(delete_theme_via_agent, body.url, body.theme_slug)
    if result.get('success'):
        refresh = await asyncio.to_thread(refresh_site_in_results, body.url)
        if not refresh.get('success'):
            print(f"[audit] ⚠️  results.json non rafraîchi pour {body.url}: {refresh.get('error')}")
        return ThemeDeleteResponse(success=True, message=result.get('message', 'Thème supprimé avec succès'))
    print(f"[audit] ❌ delete-theme échoué pour {body.url} ({body.theme_slug}): {result.get('error')}")
    raise HTTPException(status_code=400, detail=result.get('error', 'Erreur inconnue'))

@app.post("/api/activate-license", response_model=LicenseActivateResponse, dependencies=[Depends(require_api_key)])
async def activate_license(request: Request, body: LicenseActivateRequest):
    """
    Active/revalide la licence Breakdance sur un site via l'Agent.
    """
    print(f"[audit] /api/activate-license from {request.client.host} url={body.url}")  # pas de license_key ici non plus
    _check_site_url(body.url)
    import asyncio
    result = await asyncio.to_thread(activate_license_via_agent, body.url, body.license_key)
    if result.get('success'):
        refresh = await asyncio.to_thread(refresh_site_in_results, body.url)
        if not refresh.get('success'):
            print(f"[audit] ⚠️  results.json non rafraîchi pour {body.url}: {refresh.get('error')}")
        return LicenseActivateResponse(success=True, message=result.get('message', 'Licence activée avec succès'))
    print(f"[audit] ❌ activate-license échoué pour {body.url}: {result.get('error')}")
    raise HTTPException(status_code=400, detail=result.get('error', 'Erreur inconnue'))

@app.post("/api/update-core", response_model=CoreUpdateResponse, dependencies=[Depends(require_api_key)])
async def update_core(request: Request, body: CoreUpdateRequest):
    """
    Déclenche la mise à jour du core WordPress via l'Agent WordPress.
    """
    print(f"[audit] /api/update-core from {request.client.host} url={body.url}")
    _check_site_url(body.url)
    import asyncio
    result = await asyncio.to_thread(update_core_via_agent, body.url)
    if result.get('success'):
        refresh = await asyncio.to_thread(refresh_site_in_results, body.url)
        if not refresh.get('success'):
            print(f"[audit] ⚠️  results.json non rafraîchi pour {body.url}: {refresh.get('error')}")
        return CoreUpdateResponse(success=True, message=result.get('message', 'WordPress mis à jour avec succès'), version=result.get('version'))
    print(f"[audit] ❌ update-core échoué pour {body.url}: {result.get('error')}")
    raise HTTPException(status_code=400, detail=result.get('error', 'Erreur inconnue'))

# ============================================================================
# BREAKDANCE — zip GPL hébergé ici, installé sur les sites par l'Agent
# ============================================================================

@app.post("/api/breakdance/zip", dependencies=[Depends(require_api_key)])
async def upload_breakdance_zip(request: Request):
    """
    Reçoit le zip Breakdance en corps brut (nom dans X-Filename), le valide
    (uniquement breakdance/, version lue dans plugin.php) puis remplace le zip courant.
    Corps brut plutôt que multipart : pas de dépendance en plus, et le zip est
    écrit sur disque au fil de l'eau sans être chargé en mémoire.
    """
    import tempfile
    filename = request.headers.get("x-filename", "breakdance.zip")
    fd, tmp_path = tempfile.mkstemp(dir=breakdance_zip.ZIP_DIR, suffix=".upload")
    size = 0
    try:
        with os.fdopen(fd, "wb") as f:
            async for chunk in request.stream():
                size += len(chunk)
                if size > breakdance_zip.MAX_ZIP_BYTES:
                    raise HTTPException(status_code=413, detail="Zip trop volumineux (max 200 Mo)")
                f.write(chunk)
        if size == 0:
            raise HTTPException(status_code=400, detail="Fichier vide")
        try:
            meta = await asyncio.to_thread(breakdance_zip.store_zip, tmp_path, filename)
        except breakdance_zip.ZipError as e:
            raise HTTPException(status_code=400, detail=str(e))
    finally:
        if os.path.exists(tmp_path):
            os.remove(tmp_path)
    print(f"[audit] zip Breakdance mis à jour : v{meta['version']} ({meta['size']} octets)")
    return meta

@app.get("/api/breakdance/zip", dependencies=[Depends(require_api_key)])
def get_breakdance_zip():
    return {"zip": breakdance_zip.get_meta()}

@app.get("/dl/breakdance/{token}")
def download_breakdance_zip(token: str):
    """Public (l'agent WP n'envoie aucun header) : protégé uniquement par le token HMAC à durée limitée."""
    if not breakdance_zip.verify_token(token):
        raise HTTPException(status_code=403, detail="Lien invalide ou expiré")
    return FileResponse(breakdance_zip.ZIP_FILE, media_type="application/zip", filename="breakdance.zip")

class BreakdanceInstallSite(BaseModel):
    url: str
    license_key: Optional[str] = None

class BreakdanceInstallRequest(BaseModel):
    sites: List[BreakdanceInstallSite]
    scope: str = "parc"  # périmètre affiché au lancement : sert au journal des opérations (badge TEST)

_BD_CONCURRENCY = 2
_BD_PACE_SECONDS = (1.0, 2.5)  # pause par worker entre deux sites : on évite la rafale
_bd_jobs: dict = {}
_bd_tasks: set = set()

async def _run_breakdance_job(job_id: str, sites: List[BreakdanceInstallSite]):
    import asyncio, random
    job = _bd_jobs[job_id]
    sem = asyncio.Semaphore(_BD_CONCURRENCY)
    guard = job_guard.JobGuard()

    async def one(site: BreakdanceInstallSite):
        state = job["sites"][site.url]
        async with sem:
            try:
                ip = await asyncio.to_thread(job_guard.resolve_ip, site.url)
                skip = guard.skip_reason(ip)
                if skip:
                    state.update(status="skipped", message=skip)
                    job["aborted_reason"] = guard.aborted_reason
                    return

                meta = breakdance_zip.get_meta()
                if not meta:
                    raise RuntimeError("Aucun zip Breakdance uploadé")
                state["status"] = "installing"
                # Token généré au moment de traiter CE site : il n'expire pas
                # pendant l'attente dans la file.
                zip_url = breakdance_zip.build_download_url(meta["sha256"])
                inst = await asyncio.to_thread(install_plugin_zip, site.url, zip_url, meta["sha256"])
                if not inst.get("success"):
                    msg = inst.get("error", "Erreur inconnue")
                    guard.record(ip, job_guard.classify_error(msg))
                    job["aborted_reason"] = guard.aborted_reason
                    print(f"[audit] ❌ breakdance install échoué pour {site.url}: {msg}")
                    state.update(status="error", stage="install", message=msg)
                    return
                guard.record(ip, "ok")
                state.update(status="installed", old_version=inst.get("old_version"), new_version=inst.get("new_version"),
                             message=inst.get("message", "Installé"))

                if site.license_key and site.license_key.strip():
                    state["status"] = "activating"
                    act = await asyncio.to_thread(activate_license_via_agent, site.url, site.license_key.strip())
                    lic = act.get("license") or {}
                    state["license_status"] = lic.get("status")
                    if act.get("success"):
                        final = dict(status="done", message=act.get("message", "Installé et licence activée"))
                    else:
                        msg = act.get("error", "Activation échouée")
                        print(f"[audit] ❌ breakdance activation échouée pour {site.url}: {msg}")
                        final = dict(status="error", stage="activation", message=msg)
                else:
                    final = dict(status="done", message="Installé (aucune clé fournie, licence non activée)")

                # Statut final publié seulement après le rafraîchissement : le front
                # recharge le récap dès que tous les sites sont terminés.
                refresh = await asyncio.to_thread(refresh_site_in_results, site.url)
                if not refresh.get("success"):
                    print(f"[audit] ⚠️  results.json non rafraîchi pour {site.url}: {refresh.get('error')}")
                state.update(final)
            except Exception as e:
                print(f"[audit] ❌ breakdance erreur inattendue pour {site.url}: {e}")
                state.update(status="error", stage=state.get("stage") or "install", message=str(e)[:200])
            finally:
                # Ne pas garder la clé de licence en mémoire une fois le site traité.
                site.license_key = None
                await asyncio.sleep(random.uniform(*_BD_PACE_SECONDS))

    try:
        await asyncio.gather(*(one(s) for s in sites))
    finally:
        job["finished"] = True
        operations_log.record("breakdance", started_at=job.get("started_at"), scope=job.get("scope"),
                              detail=job.get("title") or "Breakdance",
                              counts=operations_log.summarize_sites(job["sites"]))

@app.post("/api/breakdance/install-and-activate", dependencies=[Depends(require_api_key)])
async def breakdance_install_and_activate(request: Request, body: BreakdanceInstallRequest):
    """
    Lance en arrière-plan l'installation du zip puis l'activation de la licence sur
    chaque site (3 en parallèle max, un échec ne bloque pas les autres). Un job
    de plusieurs minutes dépasserait les timeouts du proxy : on renvoie un job_id
    à interroger via GET /api/breakdance/jobs/{job_id}.
    """
    _results_files(body.scope)  # valide le scope
    import asyncio, uuid
    if not breakdance_zip.get_meta():
        raise HTTPException(status_code=400, detail="Aucun zip Breakdance uploadé")
    try:
        breakdance_zip.build_download_url("0" * 64)  # échoue tôt si PUBLIC_BACKEND_URL / secret manquants
    except breakdance_zip.ZipError as e:
        raise HTTPException(status_code=500, detail=str(e))
    if any(not j["finished"] for j in list(_bd_jobs.values()) + list(_pz_jobs.values())):
        raise HTTPException(status_code=409, detail="Une installation est déjà en cours")

    sites = list({s.url: s for s in body.sites}.values())
    if not sites:
        raise HTTPException(status_code=400, detail="Aucun site sélectionné")
    await _check_site_urls([s.url for s in sites])

    print(f"[audit] /api/breakdance/install-and-activate from {request.client.host} sites={len(sites)}")
    job_id = uuid.uuid4().hex
    _bd_jobs[job_id] = {
        "finished": False,
        "aborted_reason": None,
        "kind": "breakdance",
        "scope": body.scope,
        "title": f"Breakdance {(breakdance_zip.get_meta() or {}).get('version') or ''}".strip(),
        "started_at": operations_log.now_utc(),
        "sites": {s.url: {"status": "pending"} for s in sites},
    }
    for old in list(_bd_jobs)[:-10]:
        if _bd_jobs[old]["finished"]:
            del _bd_jobs[old]

    task = asyncio.create_task(_run_breakdance_job(job_id, sites))
    _bd_tasks.add(task)
    task.add_done_callback(_bd_tasks.discard)
    return {"job_id": job_id}

@app.get("/api/breakdance/jobs/{job_id}", dependencies=[Depends(require_api_key)])
def breakdance_job_status(job_id: str):
    job = _bd_jobs.get(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Job introuvable (backend redémarré ?)")
    return job

# ============================================================================
# AJOUT D'UN PLUGIN À DISTANCE (zip quelconque)
# ============================================================================

@app.get("/api/sites", dependencies=[Depends(require_api_key)])
def list_sites(scope: str = "parc"):
    """Sites connus (results.json, ou ceux de l'onglet Test), pour choisir où agir."""
    entries = _read_entries(_results_files(scope)[0])
    sites = [{"client": e.get("client", ""), "url": e["url"]} for e in entries if e.get("url")]
    return {"sites": sorted(sites, key=lambda s: s["client"].lower())}

# ============================================================================
# PAGE SITES — vue d'ensemble, captures, verdicts sur les alertes de l'IA
# ============================================================================

def _site_overview(d: dict, verdicts: dict, scope: str) -> dict:
    """Ce que la page Sites affiche d'un site : la ligne du tableau et sa fiche."""
    scores = _ia_scores(d)
    classe = None if _captures_invalides(d) else _ia_classe(scores)
    shots = {}
    for capture, (_label, status_key, _score_key) in zip(captures.CAPTURES, _IA_CAPTURES):
        # Une capture sans statut n'a pas été faite à ce dernier audit : l'ancien fichier serait trompeur.
        if not d.get(status_key) or d.get(status_key) == "N/A":
            continue
        shot_taken_at = captures.taken_at(d.get("url"), capture, scope)
        if shot_taken_at:
            score = scores.get(capture)
            # Classe calculée ici (mêmes seuils que le site) : le front n'a pas à les connaître.
            shots[capture] = {"taken_at": shot_taken_at, "score": score,
                              "classe": _ia_classe({capture: score}) if score is not None else None}
    breakdance = (d.get("licenses") or {}).get("breakdance")
    return {
        "client": d.get("client"),
        "url": d.get("url"),
        "http_status": d.get("http_status"),
        "maintenance_bloquee": bool(d.get("maintenance_bloquee")),
        "ia": {
            "classe": classe,
            "scores": scores,
            "pire_capture": min(scores, key=scores.get) if scores else None,
            "pire_score": min(scores.values()) if scores else None,
        },
        "captures": shots,
        "verdict": ia_verdicts.current(d.get("url"), scope, verdicts,
                                       {c: shot["taken_at"] for c, shot in shots.items()}),
        "wp_version": d.get("wp_version"),
        "php_version": d.get("php_version"),
        "php_obsolete": is_php_obsolete(d.get("php_version") or ""),
        "builder": d.get("builder"),
        "theme": d.get("theme"),
        "methode": d.get("methode"),
        "updates_count": d.get("updates_count") or 0,
        "updates": _site_plugin_updates(d),
        "maj_critique": "🔴" in (d.get("mises_a_jour") or ""),
        "licenses": d.get("licenses") or {},
        "licence_a_verifier": bool(breakdance) and breakdance.get("valid") is not True,
        "themes": d.get("themes") or [],
        "inactive_plugins": _inactive_plugins(d),
        "refreshed_at": d.get("refreshed_at"),
    }

@app.get("/api/sites/overview", dependencies=[Depends(require_api_key)])
def sites_overview(scope: str = "parc"):
    """Tous les sites du périmètre avec ce qu'il faut pour les filtres de la page Sites et la
    fiche d'un site (scores IA, captures disponibles, versions, mises à jour, licences, thèmes)."""
    results_file, last_audit_file = _results_files(scope)
    audit_at = _read_last_audit_finished_at(last_audit_file)
    verdicts = ia_verdicts.read_all()
    sites = [_site_overview(d, verdicts, scope) for d in _read_entries(results_file) if isinstance(d, dict) and d.get("url")]
    return {"sites": sites, "last_audit_finished_at": audit_at}

def _find_entry(scope: str, url: str) -> dict:
    for d in _read_entries(_results_files(scope)[0]):
        if isinstance(d, dict) and d.get("url") == url:
            return d
    raise HTTPException(status_code=404, detail="Site inconnu")

@app.get("/api/captures/{capture}", dependencies=[Depends(require_api_key)])
def get_capture(capture: str, url: str, scope: str = "parc"):
    """Capture d'écran d'un site connu (accueil, contact ou mobile). Le fichier est retrouvé depuis
    les résultats : la requête ne choisit jamais un chemin."""
    if capture not in captures.CAPTURES:
        raise HTTPException(status_code=404, detail="Capture inconnue")
    path = captures.capture_path(_find_entry(scope, url).get("url"), capture, scope)
    if not path:
        raise HTTPException(status_code=404, detail="Pas de capture pour ce site")
    return FileResponse(path, media_type="image/png", headers={"Cache-Control": "private, max-age=300"})

class IaVerdictRequest(BaseModel):
    url: str
    scope: str = "parc"
    verdict: Optional[str] = None  # « broken », « healthy », ou None pour retirer le verdict

@app.post("/api/ia-verdicts", dependencies=[Depends(require_api_key)])
def set_ia_verdict(body: IaVerdictRequest):
    """Verdict humain sur l'alerte IA d'un site : les captures signalées (score ≤ 70) sont rangées
    dans data/ia_labels/broken ou healthy pour réentraîner le modèle."""
    if body.verdict is not None and body.verdict not in ia_verdicts.VERDICTS:
        raise HTTPException(status_code=400, detail="Verdict invalide (broken ou healthy)")
    d = _find_entry(body.scope, body.url)
    scores = _ia_scores(d)
    flagged = [c for c, score in scores.items() if score <= IA_SEUIL_OK]
    if body.verdict is not None and not flagged:
        raise HTTPException(status_code=400, detail="Aucune capture signalée par l'IA sur ce site")
    entry = ia_verdicts.save(body.url, body.verdict, scores, flagged, body.scope, client=d.get("client"))
    return {"verdict": entry}

# ============================================================================
# ACTIONS À MENER — sites confirmés cassés, ticket par mail à la cheffe de projet
# ============================================================================

@app.get("/api/actions", dependencies=[Depends(require_api_key)])
def list_actions(scope: str = "parc"):
    """Sites confirmés cassés (déduits des verdicts « cassé ») et suite donnée : ticket, résolution."""
    _results_files(scope)  # 400 si le périmètre est inconnu
    return {"actions": actions.list_actions(scope), "ticket_problem": actions.ticket_problem(),
            "ticket_max_chars": actions.MAX_MESSAGE_CHARS}

class TicketRequest(BaseModel):
    message: str

@app.post("/api/actions/{action_id}/ticket", dependencies=[Depends(require_api_key)])
def send_action_ticket(action_id: str, body: TicketRequest):
    """Envoie le ticket (mail Brevo à TICKET_MAIL_TO, captures en pièces jointes)."""
    try:
        return {"action": actions.send_ticket(action_id, body.message)}
    except actions.ActionError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except mailer.MailError as e:
        sentry_sdk.capture_exception(e)
        raise HTTPException(status_code=502, detail="Brevo a refusé l'envoi du mail (voir Sentry)")

@app.post("/api/actions/{action_id}/resolve", dependencies=[Depends(require_api_key)])
def resolve_action(action_id: str):
    try:
        return {"action": actions.resolve(action_id)}
    except actions.ActionError as e:
        raise HTTPException(status_code=404, detail=str(e))

# ============================================================================
# ESPACE « ENTRAÎNEMENT IA » — les captures rangées par les verdicts, à télécharger
# ============================================================================

def _ia_labels() -> list[dict]:
    """Les copies de data/ia_labels, avec le nom du client (repris des résultats pour les avis
    enregistrés avant qu'il soit noté) et l'indication « site du jeu de test »."""
    clients = {}
    for scope in ("test", "parc"):  # le nom du parc l'emporte
        for d in _read_entries(_results_files(scope)[0]):
            if d.get("url") and d.get("client"):
                clients[d["url"]] = d["client"]
    excluded = eval_sites.load()
    items = ia_verdicts.list_labels()
    for item in items:
        item["client"] = item["client"] or clients.get(item["url"])
        item["jeu_de_test"] = bool(item["client"]) and eval_sites.normalize(item["client"]) in excluded
    return items

@app.get("/api/ia-labels", dependencies=[Depends(require_api_key)])
def list_ia_labels():
    """Captures rangées par les verdicts (cassé / fausse alerte), les plus récentes d'abord."""
    items = _ia_labels()
    counts = {v: sum(1 for i in items if i["verdict"] == v) for v in ia_verdicts.VERDICTS}
    return {"labels": items, "counts": counts, "jeu_de_test": sum(1 for i in items if i["jeu_de_test"])}

@app.get("/api/ia-labels/image/{verdict}/{filename}", dependencies=[Depends(require_api_key)])
def get_ia_label_image(verdict: str, filename: str):
    path = ia_verdicts.label_path(verdict, filename)
    if not path:
        raise HTTPException(status_code=404, detail="Image introuvable")
    return FileResponse(path, media_type="image/png", headers={"Cache-Control": "private, max-age=3600"})

@app.get("/api/ia-labels.zip", dependencies=[Depends(require_api_key)])
def download_ia_labels():
    """Zip du jeu d'entraînement (broken/, healthy/, labels.json), fabriqué à la demande dans un
    fichier temporaire supprimé une fois envoyé."""
    import tempfile
    items = _ia_labels()
    if not items:
        raise HTTPException(status_code=404, detail="Aucune capture rangée pour l'instant")
    fd, tmp_path = tempfile.mkstemp(suffix=".zip")
    try:
        with os.fdopen(fd, "wb") as f:
            ia_verdicts.write_zip(f, items)
    except Exception:
        os.remove(tmp_path)
        raise
    filename = f"entrainement_ia_{datetime.now().strftime('%Y-%m-%d')}.zip"
    return FileResponse(tmp_path, media_type="application/zip", filename=filename,
                        background=BackgroundTask(os.remove, tmp_path))

@app.post("/api/plugins/zip", dependencies=[Depends(require_api_key)])
async def upload_plugin_zip(request: Request):
    """Reçoit un zip de plugin en corps brut (nom dans X-Filename), le valide puis le stocke."""
    import tempfile
    filename = request.headers.get("x-filename", "plugin.zip")
    fd, tmp_path = tempfile.mkstemp(dir=plugin_zip.PLUGINS_DIR, suffix=".upload")
    size = 0
    try:
        with os.fdopen(fd, "wb") as f:
            async for chunk in request.stream():
                size += len(chunk)
                if size > plugin_zip.MAX_ZIP_BYTES:
                    raise HTTPException(status_code=413, detail="Zip trop volumineux (max 200 Mo)")
                f.write(chunk)
        if size == 0:
            raise HTTPException(status_code=400, detail="Fichier vide")
        try:
            meta = await asyncio.to_thread(plugin_zip.store_zip, tmp_path, filename)
        except plugin_zip.ZipError as e:
            raise HTTPException(status_code=400, detail=str(e))
    finally:
        if os.path.exists(tmp_path):
            os.remove(tmp_path)
    print(f"[audit] zip plugin enregistré : {meta['slug']} v{meta['version']} ({meta['size']} octets)")
    return meta

@app.get("/api/plugins/zips", dependencies=[Depends(require_api_key)])
def list_plugin_zips():
    return {"zips": plugin_zip.list_zips()}

@app.post("/api/plugins/zip/{slug}/delete", dependencies=[Depends(require_api_key)])
def delete_plugin_zip(slug: str):
    try:
        deleted = plugin_zip.delete_zip(slug)
    except plugin_zip.ZipError as e:
        raise HTTPException(status_code=400, detail=str(e))
    if not deleted:
        raise HTTPException(status_code=404, detail="Zip introuvable")
    print(f"[audit] zip plugin supprimé : {slug}")
    return {"success": True}

@app.get("/dl/plugin/{slug}/{token}")
def download_plugin_zip(slug: str, token: str):
    """Public (l'agent WP n'envoie aucun header) : protégé uniquement par le token HMAC à durée limitée."""
    if not plugin_zip.verify_token(slug, token):
        raise HTTPException(status_code=403, detail="Lien invalide ou expiré")
    return FileResponse(plugin_zip.zip_path(slug), media_type="application/zip", filename=f"{slug}.zip")

class PluginInstallRequest(BaseModel):
    slug: str
    urls: List[str]
    license_key: Optional[str] = None # Breakdance uniquement : appliquée après l'installation
    scope: str = "parc"  # périmètre affiché au lancement : sert au journal des opérations (badge TEST)

class PluginActionRequest(BaseModel):
    plugin_path: str
    urls: List[str]
    scope: str = "parc"  # périmètre affiché au lancement : sert au journal des opérations (badge TEST)

class PluginRefreshRequest(BaseModel):
    scope: str = "parc"

_PLUGIN_PATH_RE = re.compile(r"^[a-zA-Z0-9_\-]+/[a-zA-Z0-9_\-]+\.php$")

_pz_jobs: dict = {}

async def _run_site_job(job_id: str, urls: List[str], action, label: str, refresh_after: bool = True):
    """Exécute `action(url, state)` sur chaque site, avec les protections communes des jobs de
    masse : 2 sites en parallèle, pause entre deux sites, arrêt si le serveur ou le pare-feu bloque.

    `action` tourne dans un thread et renvoie {"success": bool, "error": str} ; en cas de succès,
    {"message": str, "status": "done" (défaut) ou "error", "fields": {...}} est publié dans l'état
    du site. Avec refresh_after, results.json est relu pour ce site avant le statut final."""
    import asyncio, random
    job = _pz_jobs[job_id]
    sem = asyncio.Semaphore(_BD_CONCURRENCY)
    guard = job_guard.JobGuard()

    async def one(url: str):
        state = job["sites"][url]
        async with sem:
            try:
                ip = await asyncio.to_thread(job_guard.resolve_ip, url)
                skip = guard.skip_reason(ip)
                if skip:
                    state.update(status="skipped", message=skip)
                    job["aborted_reason"] = guard.aborted_reason
                    return

                state["status"] = "installing"
                res = await asyncio.to_thread(action, url, state)
                if not res.get("success"):
                    msg = res.get("error", "Erreur inconnue")
                    guard.record(ip, job_guard.classify_error(msg))
                    job["aborted_reason"] = guard.aborted_reason
                    print(f"[audit] ❌ {label} échoué pour {url}: {msg}")
                    state.update(status="error", message=msg)
                    return
                guard.record(ip, "ok")

                if refresh_after:
                    refresh = await asyncio.to_thread(refresh_site_in_results, url)
                    if not refresh.get("success"):
                        print(f"[audit] ⚠️  results.json non rafraîchi pour {url}: {refresh.get('error')}")
                state.update(status=res.get("status", "done"), message=res.get("message"), **res.get("fields", {}))
            except Exception as e:
                print(f"[audit] ❌ {label} : erreur inattendue pour {url}: {e}")
                state.update(status="error", message=str(e)[:200])
            finally:
                await asyncio.sleep(random.uniform(*_BD_PACE_SECONDS))

    try:
        await asyncio.gather(*(one(u) for u in urls))
    finally:
        job["finished"] = True
        operations_log.record(job.get("kind") or "action", started_at=job.get("started_at"), scope=job.get("scope"),
                              detail=None if job.get("kind") == "refresh" else job.get("title") or job.get("slug"),
                              counts=operations_log.summarize_sites(job["sites"]))

def _start_site_job(kind: str, slug: str, urls: List[str], action, label: str, refresh_after: bool = True,
                    scope: Optional[str] = None, title: Optional[str] = None) -> str:
    """Crée le job (un seul à la fois, tous types confondus) et le lance en arrière-plan."""
    import asyncio, uuid
    if _audit_progress.get("_locked"):
        raise HTTPException(status_code=409, detail="Un audit est en cours — attends qu'il se termine.")
    if any(not j["finished"] for j in list(_pz_jobs.values()) + list(_bd_jobs.values())):
        raise HTTPException(status_code=409, detail="Une opération est déjà en cours")
    job_id = uuid.uuid4().hex
    _pz_jobs[job_id] = {
        "finished": False,
        "aborted_reason": None,
        "kind": kind,  # install, delete, deactivate, activate ou refresh : l'interface s'en sert pour reprendre le suivi
        "slug": slug,
        "title": title,  # nom lisible pour le journal (« Metricool », « Breakdance 2.4.0 »)
        "scope": scope,
        "started_at": operations_log.now_utc(),
        "sites": {u: {"status": "pending"} for u in urls},
    }
    for old in list(_pz_jobs)[:-10]:
        if _pz_jobs[old]["finished"]:
            del _pz_jobs[old]
    task = asyncio.create_task(_run_site_job(job_id, urls, action, label, refresh_after))
    _bd_tasks.add(task)
    task.add_done_callback(_bd_tasks.discard)
    return job_id

def _install_action(slug: str, license_key: Optional[str]):
    key = (license_key or "").strip()

    def action(url: str, state: dict) -> dict:
        meta = plugin_zip.get_meta(slug)
        if not meta:
            raise RuntimeError("Zip du plugin introuvable (supprimé ?)")
        # Lien généré au moment de traiter CE site : il n'expire pas pendant l'attente.
        zip_url = plugin_zip.build_download_url(slug, meta["sha256"])
        inst = install_plugin_zip(url, zip_url, meta["sha256"])
        if not inst.get("success"):
            return inst

        status, message = "done", inst.get("message", "Installé")
        if slug == "breakdance":
            if key:
                state.update(message="Activation de la licence…")
                act = activate_license_via_agent(url, key)
                if act.get("success"):
                    message = act.get("message", "Installé et licence activée")
                else:
                    err = act.get("error", "Activation échouée")
                    print(f"[audit] ❌ activation licence échouée pour {url}: {err}")
                    status, message = "error", f"Installé, mais licence non activée : {err}"
            else:
                message = "Installé (aucune clé fournie, licence non activée)"
        return {
            "success": True, "status": status, "message": message,
            "fields": {k: inst.get(k) for k in ("installed", "old_version", "new_version", "is_active")},
        }
    return action

async def _run_plugin_install_job(job_id: str, slug: str, urls: List[str], license_key: Optional[str] = None):
    await _run_site_job(job_id, urls, _install_action(slug, license_key), f"installation {slug}")

@app.post("/api/plugins/install", dependencies=[Depends(require_api_key)])
async def install_plugin_on_sites(request: Request, body: PluginInstallRequest):
    """Installe (ou met à jour) le zip stocké sur les sites choisis, en arrière-plan. Suivi par
    GET /api/plugins/jobs/{job_id}. Un plugin déjà présent est remplacé en gardant son état
    d'activation ; une nouvelle installation est activée."""
    _results_files(body.scope)  # valide le scope
    meta = plugin_zip.get_meta(body.slug)
    if not meta:
        raise HTTPException(status_code=404, detail="Zip introuvable : uploade-le d'abord")
    try:
        plugin_zip.build_download_url(body.slug, "0" * 64)  # échoue tôt : PUBLIC_BACKEND_URL absent ou non HTTPS
    except plugin_zip.ZipError as e:
        raise HTTPException(status_code=500, detail=str(e))

    urls = list(dict.fromkeys(body.urls))
    if not urls:
        raise HTTPException(status_code=400, detail="Aucun site sélectionné")
    await _check_site_urls(urls)

    print(f"[audit] /api/plugins/install from {request.client.host} plugin={body.slug} v{meta['version']} sites={len(urls)}")
    job_id = _start_site_job(
        "install", body.slug, urls, _install_action(body.slug, body.license_key), f"installation {body.slug}",
        title=f"{meta.get('name') or body.slug} {meta.get('version') or ''}".strip(), scope=body.scope,
    )
    return {"job_id": job_id}

# Actions sur un plugin installé (onglet « Gérer un plugin »). Les lambdas lisent la fonction de
# l'agent à l'appel (et non à l'import), pour que les tests puissent la remplacer.
_PLUGIN_ACTIONS = {
    "delete": {
        "call": lambda url, path: delete_plugin_via_agent(url, path),
        "label": "suppression", "default": "Supprimé", "fields": {"deleted": True},
    },
    "deactivate": {
        "call": lambda url, path: deactivate_plugin_via_agent(url, path),
        "label": "désactivation", "default": "Désactivé", "fields": {"is_active": False},
    },
    "activate": {
        "call": lambda url, path: activate_plugin_via_agent(url, path),
        "label": "activation", "default": "Activé", "fields": {"is_active": True},
    },
}

_PLUGIN_WARNINGS = {
    "unexpected_output": "le plugin a affiché du texte pendant l'activation (sans gravité)",
}

def _state_label(is_active: bool) -> str:
    return "actif" if is_active else "inactif"

def _plugin_action(kind: str, plugin_path: str):
    """Action d'un job sur un site. Pour activer/désactiver, le site est relu par l'action elle-même,
    même après un échec : une erreur 500 ou un délai dépassé n'empêchent pas WordPress d'avoir changé
    l'état du plugin, et l'interface doit afficher l'état réel (voir _refreshes_itself)."""
    spec = _PLUGIN_ACTIONS[kind]

    def action(url: str, state: dict) -> dict:
        res = spec["call"](url, plugin_path)
        if kind == "delete":
            if not res.get("success"):
                return res
            return {"success": True, "message": res.get("message", spec["default"]), "fields": dict(spec["fields"])}

        expected = spec["fields"]["is_active"]
        # Agent injoignable : inutile de relire le site, ce serait un deuxième délai d'attente pour rien.
        connection_error = not res.get("success") and job_guard.classify_error(res.get("error", "")) == "connection"
        real = None
        refresh = {"success": False}
        if not connection_error:
            refresh = refresh_site_in_results(url)
            if refresh.get("success"):
                real = next((p.get("is_active") for p in refresh.get("plugins_installed") or []
                             if p.get("path") == plugin_path), None)

        if not res.get("success"):
            error = res.get("error", "Erreur inconnue")
            if real is not None:
                error = f"{error} — état relu sur le site : {_state_label(real)}"
            elif not connection_error:
                error = f"{error} — état réel non vérifié"
            return {"success": False, "error": error}

        if not refresh.get("success"):
            # Relecture impossible : on enregistre l'état annoncé par l'agent plutôt que de garder l'ancien.
            print(f"[audit] ⚠️  {url} non relu après {spec['label']} ({refresh.get('error')}) : état enregistré sans relecture")
            set_plugin_active_in_results(url, plugin_path, expected)
        fields = {"is_active": real if real is not None else expected}
        if res.get("warning"):
            fields["warning"] = _PLUGIN_WARNINGS.get(res["warning"], res["warning"])
        if real is not None and real != expected:
            return {"success": True, "status": "error", "fields": fields,
                    "message": f"L'agent a répondu « {res.get('message', spec['default'])} », mais le plugin est relu {_state_label(real)}"}
        return {"success": True, "message": res.get("message", spec["default"]), "fields": fields}
    return action

def _refreshes_itself(kind: str) -> bool:
    """Activer/désactiver relisent le site dans l'action : le runner n'a pas à le refaire."""
    return kind in ("activate", "deactivate")

async def _run_plugin_action_job(job_id: str, kind: str, plugin_path: str, urls: List[str]):
    label = f"{_PLUGIN_ACTIONS[kind]['label']} {plugin_path}"
    await _run_site_job(job_id, urls, _plugin_action(kind, plugin_path), label,
                        refresh_after=not _refreshes_itself(kind))

async def _start_plugin_action(request: Request, kind: str, body: PluginActionRequest) -> dict:
    """Valide la demande puis lance l'action sur les sites choisis, en arrière-plan.
    Suivi par GET /api/plugins/jobs/{job_id}, comme l'installation."""
    _results_files(body.scope)  # valide le scope
    if not _is_manageable_plugin_path(body.plugin_path):
        # Deux messages selon la raison du refus (même règle que _is_manageable_plugin_path).
        if body.plugin_path.split("/")[0] == AGENT_PLUGIN_FOLDER:
            raise HTTPException(status_code=400, detail="L'agent WeRocket ne peut pas être modifié depuis l'interface")
        raise HTTPException(status_code=400, detail="Chemin de plugin invalide (attendu : dossier/fichier.php)")

    urls = list(dict.fromkeys(body.urls))
    if not urls:
        raise HTTPException(status_code=400, detail="Aucun site sélectionné")
    await _check_site_urls(urls)

    label = f"{_PLUGIN_ACTIONS[kind]['label']} {body.plugin_path}"
    print(f"[audit] /api/plugins/{kind} from {request.client.host} plugin={body.plugin_path} sites={len(urls)}")
    job_id = _start_site_job(kind, body.plugin_path, urls, _plugin_action(kind, body.plugin_path), label,
                             refresh_after=not _refreshes_itself(kind), title=_plugin_display_name(body.plugin_path, body.scope),
                             scope=body.scope)
    return {"job_id": job_id}

def _plugin_display_name(plugin_path: str, scope: str) -> str:
    """Nom du plugin tel que WordPress l'affiche (lu dans les résultats du périmètre), sinon son dossier."""
    for d in _read_entries(_results_files(scope)[0]):
        for p in d.get("plugins_installed") or []:
            if p.get("path") == plugin_path and p.get("name"):
                return p["name"]
    return plugin_path.split("/")[0]

@app.post("/api/plugins/delete", dependencies=[Depends(require_api_key)])
async def delete_plugin_on_sites(request: Request, body: PluginActionRequest):
    """Supprime un plugin (désactivation + fichiers) sur les sites choisis. Agent ≥ 3.6.0."""
    return await _start_plugin_action(request, "delete", body)

@app.post("/api/plugins/deactivate", dependencies=[Depends(require_api_key)])
async def deactivate_plugin_on_sites(request: Request, body: PluginActionRequest):
    """Désactive un plugin sur les sites choisis, sans toucher à ses fichiers. Agent ≥ 3.7.0."""
    return await _start_plugin_action(request, "deactivate", body)

@app.post("/api/plugins/activate", dependencies=[Depends(require_api_key)])
async def activate_plugin_on_sites(request: Request, body: PluginActionRequest):
    """Active un plugin installé sur les sites choisis. Agent ≥ 3.8.0."""
    return await _start_plugin_action(request, "activate", body)

def _refresh_action(url: str, state: dict) -> dict:
    res = refresh_site_in_results(url)
    return res if not res.get("success") else {"success": True, "message": "Liste mise à jour"}

@app.post("/api/plugins/refresh", dependencies=[Depends(require_api_key)])
async def refresh_plugins_list(request: Request, body: PluginRefreshRequest):
    """Relit chaque site du parc (ou de l'onglet Test) : plugins, mises à jour, thèmes, licences,
    versions — sans capture ni IA. En arrière-plan, suivi par GET /api/plugins/jobs/{job_id}."""
    entries = _read_entries(_results_files(body.scope)[0])
    urls = list(dict.fromkeys(e["url"] for e in entries if isinstance(e, dict) and e.get("url")))
    if not urls:
        raise HTTPException(status_code=400, detail="Aucun site connu : lance d'abord un audit")

    print(f"[audit] /api/plugins/refresh from {request.client.host} scope={body.scope} sites={len(urls)}")
    # refresh_after=False : l'action elle-même relit le site et réécrit results.json.
    job_id = _start_site_job("refresh", "refresh", urls, _refresh_action, "actualisation", refresh_after=False,
                             scope=body.scope)
    return {"job_id": job_id}

@app.get("/api/plugins/installed", dependencies=[Depends(require_api_key)])
def list_installed_plugins(scope: str = "parc"):
    """Plugins installés sur les sites, avec leurs sites (onglet Gérer un plugin). À part du
    récap : la liste est volumineuse (tous les plugins de tous les sites) et ne sert qu'à cet onglet."""
    return {"plugins": _compute_installed_plugins(_read_entries(_results_files(scope)[0]))}

@app.get("/api/jobs/current", dependencies=[Depends(require_api_key)])
def current_job():
    """Job de masse encore en cours (install, delete, deactivate, activate, refresh ou breakdance), pour que l'interface
    reprenne son suivi après un changement de page ou un rechargement. Un seul job tourne à la fois."""
    for jobs in (_pz_jobs, _bd_jobs):
        for job_id, job in reversed(list(jobs.items())):
            if not job["finished"]:
                return {"job_id": job_id, "kind": job.get("kind")}
    return {"job_id": None, "kind": None}

@app.get("/api/plugins/jobs/{job_id}", dependencies=[Depends(require_api_key)])
def plugin_install_job_status(job_id: str):
    job = _pz_jobs.get(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Job introuvable (backend redémarré ?)")
    return job

@app.get("/api/operations", dependencies=[Depends(require_api_key)])
def list_operations(limit: int = Query(8, ge=1, le=50), scope: str = "parc"):
    """Dernières opérations terminées (audits, actualisations, installations…), la plus récente d'abord,
    et l'heure de la dernière lecture réussie des sites du périmètre (relecture ou audit)."""
    _results_files(scope)  # valide le scope
    entries = operations_log.read(operations_log.MAX_ENTRIES)
    last_read = next(
        (e for e in entries
         if e.get("kind") in ("refresh", "audit") and e.get("status") == "done" and (e.get("scope") or "parc") == scope),
        None,
    )
    return {"operations": entries[:limit], "last_read_at": last_read and last_read.get("finished_at")}

@app.get("/api/progress", dependencies=[Depends(require_api_key)])
async def get_progress():
    return {k: v for k, v in _audit_progress.items() if not k.startswith("_")}

def _read_last_audit_finished_at(path: str = LAST_AUDIT_FILE) -> Optional[str]:
    """Horodatage (UTC) de fin du dernier audit, écrit par run_audit() à côté
    de results.json — None si aucun audit n'a encore tourné."""
    if not os.path.exists(path):
        return None
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f).get("finished_at")
    except Exception:
        return None

@app.get("/api/recap", dependencies=[Depends(require_api_key)])
def get_recap(scope: str = "parc"):
    """
    Vue d'ensemble de l'audit actuel (santé visuelle, fréquence des MAJ par plugin, PHP
    obsolète, répartition Agent/Scraping…) pour le tableau de bord et la rubrique Plugins —
    calculée depuis results.json, comme la page Sites. Fallback PocketBase (vue du parc
    entier) uniquement si aucun audit n'a encore été lancé. Avec scope=test : l'échantillon
    de l'onglet Test (vide tant qu'aucun test n'a tourné, jamais de repli sur le parc).
    Synchrone (pool de threads) : la lecture du fichier ne bloque pas les jobs en cours.
    """
    results_file, last_audit_file = _results_files(scope)
    if scope == "test":
        # Jamais de repli sur le parc : un fichier absent ou illisible donne un récap vide.
        recap = _compute_recap_from_results(_read_entries(results_file))
        recap["last_audit_finished_at"] = _read_last_audit_finished_at(last_audit_file)
        return recap
    if os.path.exists(results_file):
        try:
            with open(results_file, "r", encoding="utf-8") as f:
                data = json.load(f)
            recap = _compute_recap_from_results(data)
            recap["last_audit_finished_at"] = _read_last_audit_finished_at(last_audit_file)
            return recap
        except Exception as e:
            print(f"⚠️  Erreur lecture results.json pour /api/recap: {e}")

    try:
        recap = call_pb_worker("get_recap_summary", timeout=60)
        recap["last_audit_finished_at"] = _read_last_audit_finished_at()
        return recap
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

# Pour lancer : uvicorn main:app --reload