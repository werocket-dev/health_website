"""Verdicts humains sur les alertes de l'IA (« le site est bien cassé » / « fausse alerte »).

Chaque verdict copie les captures signalées dans data/ia_labels/broken ou data/ia_labels/healthy,
au format attendu par les scripts d'entraînement (scripts_entrainement) : de quoi réentraîner le
modèle sur ses propres erreurs. Un verdict vaut pour un audit donné : après un nouvel audit, les
captures ont changé et il faut un nouveau verdict.
"""

import json
import os
import shutil
import threading
from typing import Optional

from .captures import capture_path, file_stem
from .config import DATA_DIR
from .json_store import write_json_atomic
from .operations_log import now_utc

VERDICTS_FILE = os.path.join(DATA_DIR, "ia_verdicts.json")
LABELS_DIR = os.path.join(DATA_DIR, "ia_labels")
VERDICTS = ("broken", "healthy")

_lock = threading.Lock()


def read_all(path: Optional[str] = None) -> dict:
    try:
        with open(path or VERDICTS_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def current(url: str, audit_at: Optional[str], verdicts: Optional[dict] = None) -> Optional[dict]:
    """Verdict du site pour l'audit affiché (None s'il date d'un autre audit ou n'existe pas)."""
    entry = (verdicts if verdicts is not None else read_all()).get(url)
    if entry and entry.get("audit_at") == audit_at:
        return entry
    return None


def save(url: str, client: Optional[str], verdict: Optional[str], scores: dict, flagged: list[str],
         audit_at: Optional[str], scope: str) -> Optional[dict]:
    """Enregistre (ou retire, verdict=None) le verdict du site et range les captures signalées
    dans le dossier d'entraînement correspondant. Un changement d'avis déplace les copies."""
    if verdict is not None and verdict not in VERDICTS:
        raise ValueError(f"verdict invalide : {verdict!r}")
    with _lock:
        verdicts = read_all()
        previous = verdicts.pop(url, None)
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
                source = capture_path(client, capture)
                if not source:
                    continue
                name = f"{verdict}/{file_stem(client)}_{capture}_{stamp}.png"
                shutil.copyfile(source, os.path.join(LABELS_DIR, name))
                labels.append(name)
            entry = {
                "verdict": verdict, "client": client, "scope": scope, "audit_at": audit_at,
                "decided_at": decided_at, "scores": scores, "flagged": flagged, "labels": labels,
            }
            verdicts[url] = entry
        write_json_atomic(VERDICTS_FILE, verdicts)
        return entry
