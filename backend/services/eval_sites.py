"""Sites du jeu de test de l'IA (backend/eval_sites.txt) : relus à la main pour MESURER le modèle,
ils ne doivent jamais servir à l'entraîner, sinon la mesure ne vaut plus rien.

Le fichier est dans backend/ (et dans l'image Docker) pour que l'espace « Entraînement IA » signale
ces sites ; scripts_entrainement/ le lit au même endroit.
"""

import os
import re
import unicodedata
from typing import Optional

from .config import _BACKEND_DIR

EVAL_SITES_FILE = os.path.join(_BACKEND_DIR, "eval_sites.txt")


def normalize(text: str) -> str:
    """'Château de Roques' et 'CHATEAU_DE_ROQUES' doivent être reconnus comme le même site."""
    text = unicodedata.normalize("NFD", text or "").encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]", "", text)


def load(path: Optional[str] = None) -> set[str]:
    """Noms normalisés des sites du jeu de test (vide si le fichier manque)."""
    try:
        with open(path or EVAL_SITES_FILE, encoding="utf-8") as f:
            return {normalize(line) for line in f if line.strip() and not line.startswith("#")}
    except OSError:
        return set()
