"""Captures d'écran de l'audit (accueil, contact, mobile) : où elles sont rangées et comment les retrouver.

Elles vont dans screenshots_audit/, monté en volume Dokploy (/app/screenshots_audit, voir le
Dockerfile) pour survivre aux redéploiements. Chaque audit écrase les captures précédentes du site.
"""

import os
from datetime import datetime, timezone
from typing import Optional

from .config import DATA_DIR, _BACKEND_DIR

SCREENSHOT_DIR = os.path.join(_BACKEND_DIR, "screenshots_audit")
# Emplacement essayé un temps sur la branche dashboard : encore lu si une capture y a été écrite.
LEGACY_SCREENSHOT_DIR = os.path.join(DATA_DIR, "screenshots")

CAPTURES = ("accueil", "contact", "mobile")
_SUFFIX = {"accueil": "", "contact": "_contact", "mobile": "_mobile"}


def file_stem(client: Optional[str]) -> str:
    """Nom de fichier tiré du nom du client, comme le fait l'audit au moment de la capture."""
    return (client or "Projet sans nom").replace(" ", "_").replace("/", "-")


def capture_filename(client: Optional[str], capture: str) -> str:
    return f"{file_stem(client)}{_SUFFIX[capture]}.png"


def capture_path(client: Optional[str], capture: str) -> Optional[str]:
    """Chemin de la capture la plus récente du site, ou None. Le nom vient des résultats, jamais de
    la requête, et doit rester dans le dossier des captures."""
    if capture not in _SUFFIX:
        return None
    name = capture_filename(client, capture)
    for directory in (SCREENSHOT_DIR, LEGACY_SCREENSHOT_DIR):
        path = os.path.realpath(os.path.join(directory, name))
        if os.path.dirname(path) == os.path.realpath(directory) and os.path.isfile(path):
            return path
    return None


def taken_at(path: str) -> Optional[str]:
    """Heure de la capture (UTC, « YYYY-MM-DD HH:MM:SS »), d'après la date du fichier."""
    try:
        return datetime.fromtimestamp(os.path.getmtime(path), timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
    except OSError:
        return None
