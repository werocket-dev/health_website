"""Captures d'écran de l'audit (accueil, contact, mobile) : où elles sont rangées et comment les retrouver.

Elles vont dans screenshots_audit/, monté en volume Dokploy (/app/screenshots_audit, voir le
Dockerfile) pour survivre aux redéploiements. Chaque audit écrase les captures précédentes du site.

Le nom du fichier vient de l'adresse du site (domaine et chemin), jamais du nom du client : deux
clients homonymes ou sans nom ne partagent pas leurs captures. Celles de l'onglet Test vont dans
un sous-dossier à part, pour ne jamais remplacer celles du parc.
"""

import os
import re
from datetime import datetime, timezone
from typing import Optional
from urllib.parse import urlparse

from .config import _BACKEND_DIR
from .url_guard import host_of

SCREENSHOT_DIR = os.path.join(_BACKEND_DIR, "screenshots_audit")

CAPTURES = ("accueil", "contact", "mobile")
_SUFFIX = {"accueil": "", "contact": "_contact", "mobile": "_mobile"}


def scope_dir(scope: str) -> str:
    """Dossier des captures du parc, ou de l'onglet Test (sous-dossier test/)."""
    return SCREENSHOT_DIR if scope == "parc" else os.path.join(SCREENSHOT_DIR, "test")


def file_stem(url: str) -> str:
    """« exemple.fr » ou « exemple.fr_boutique » : domaine (sans www) et chemin de l'adresse du site,
    réduits aux lettres, chiffres, points, tirets et tirets bas."""
    raw = (url or "").strip()
    path = urlparse(raw if "://" in raw else "https://" + raw).path.strip("/")
    stem = host_of(url) + (f"_{path}" if path else "")
    return re.sub(r"[^a-z0-9._-]+", "-", stem.lower()).strip("-._") or "site"


def capture_filename(url: str, capture: str) -> str:
    return f"{file_stem(url)}{_SUFFIX[capture]}.png"


def new_capture_path(url: str, capture: str, scope: str) -> str:
    """Chemin où l'audit écrit la capture (le dossier est créé au besoin)."""
    directory = scope_dir(scope)
    os.makedirs(directory, exist_ok=True)
    return os.path.join(directory, capture_filename(url, capture))


def capture_path(url: str, capture: str, scope: str) -> Optional[str]:
    """Chemin de la capture la plus récente du site dans son périmètre, ou None. Le nom vient des
    résultats (jamais de la requête) et file_stem n'y laisse ni « / » ni « .. » : il reste dans le dossier."""
    if capture not in _SUFFIX:
        return None
    path = os.path.join(scope_dir(scope), capture_filename(url, capture))
    return path if os.path.isfile(path) else None


def taken_at(url: str, capture: str, scope: str) -> Optional[str]:
    """Heure de la capture (UTC, « YYYY-MM-DD HH:MM:SS ») d'après la date du fichier, ou None s'il
    n'existe pas. Un seul appel système : sert à la fois de test d'existence et de date."""
    if capture not in _SUFFIX:
        return None
    try:
        mtime = os.stat(os.path.join(scope_dir(scope), capture_filename(url, capture))).st_mtime
    except OSError:
        return None
    return datetime.fromtimestamp(mtime, timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
