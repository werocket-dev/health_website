"""Verdicts humains sur les alertes de l'IA (« le site est bien cassé » / « fausse alerte »).

Chaque verdict copie les captures signalées dans data/ia_labels/broken ou data/ia_labels/healthy,
au format attendu par les scripts d'entraînement (scripts_entrainement) : de quoi réentraîner le
modèle sur ses propres erreurs.

Un verdict est rangé par périmètre et par site (le parc et l'onglet Test ne s'écrasent pas), et vaut
tant que les captures jugées n'ont pas été refaites : un nouvel audit de CE site demande un nouvel
avis, un audit d'autres sites ne change rien.
"""

import json
import os
import shutil
import threading
from typing import Optional

from .captures import capture_path, file_stem, taken_at
from .config import DATA_DIR
from .json_store import write_json_atomic
from .operations_log import now_utc

VERDICTS_FILE = os.path.join(DATA_DIR, "ia_verdicts.json")
LABELS_DIR = os.path.join(DATA_DIR, "ia_labels")
VERDICTS = ("broken", "healthy")

_lock = threading.Lock()


def _key(scope: str, url: str) -> str:
    return f"{scope}:{url}"


def read_all(path: Optional[str] = None) -> dict:
    try:
        with open(path or VERDICTS_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _captures_taken_at(url: str, scope: str, captures: list[str]) -> dict:
    """Heure de prise des captures du site (None pour une capture absente)."""
    return {c: taken_at(url, c, scope) for c in captures}


def current(url: str, scope: str, verdicts: Optional[dict] = None, shots_taken_at: Optional[dict] = None) -> Optional[dict]:
    """Verdict du site s'il porte encore sur les captures affichées (None sinon, ou s'il n'existe pas).
    `shots_taken_at` : heures des captures déjà lues par l'appelant, pour ne pas relire les fichiers."""
    entry = (verdicts if verdicts is not None else read_all()).get(_key(scope, url))
    if not entry:
        return None
    judged = entry.get("captures_taken_at") or {}
    now = {c: shots_taken_at.get(c) for c in judged} if shots_taken_at is not None else _captures_taken_at(url, scope, list(judged))
    if not judged or now != judged:
        return None  # captures refaites depuis le verdict
    return entry


def save(url: str, verdict: Optional[str], scores: dict, flagged: list[str], scope: str) -> Optional[dict]:
    """Enregistre (ou retire, verdict=None) le verdict du site et range les captures signalées
    dans le dossier d'entraînement correspondant. Un changement d'avis déplace les copies."""
    if verdict is not None and verdict not in VERDICTS:
        raise ValueError(f"verdict invalide : {verdict!r}")
    with _lock:
        verdicts = read_all()
        previous = verdicts.pop(_key(scope, url), None)
        for copy in (previous or {}).get("labels", []):
            try:
                os.remove(os.path.join(LABELS_DIR, copy))
            except OSError:
                pass

        entry = None
        if verdict is not None:
            decided_at = now_utc()
            stamp = decided_at.replace("-", "").replace(":", "").replace(" ", "-")
            os.makedirs(os.path.join(LABELS_DIR, verdict), exist_ok=True)
            labels = []
            for capture in flagged:
                source = capture_path(url, capture, scope)
                if not source:
                    continue
                name = f"{verdict}/{file_stem(url)}_{capture}_{stamp}.png"
                shutil.copyfile(source, os.path.join(LABELS_DIR, name))
                labels.append(name)
            entry = {
                "verdict": verdict, "url": url, "scope": scope, "decided_at": decided_at,
                "scores": scores, "flagged": flagged, "labels": labels,
                "captures_taken_at": _captures_taken_at(url, scope, flagged),
            }
            verdicts[_key(scope, url)] = entry
        write_json_atomic(VERDICTS_FILE, verdicts)
        return entry
