"""Journal des dernières opérations (audits, actualisations, installations…) pour le tableau de bord.

Les jobs vivent en mémoire et disparaissent au redémarrage du backend : ce petit fichier garde
leur bilan (quand, quoi, combien de sites réussis / en erreur) pour l'encart « Dernières opérations ».
"""

import json
import os
import threading
from datetime import datetime, timezone
from typing import Optional

from .config import DATA_DIR
from .json_store import write_json_atomic

OPERATIONS_FILE = os.path.join(DATA_DIR, "operations.json")
MAX_ENTRIES = 50

_lock = threading.Lock()


def now_utc() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


def summarize_sites(sites: dict) -> dict:
    """Compte les sites d'un job par issue : réussis, en erreur, ignorés (pare-feu, arrêt du job)."""
    counts = {"total": len(sites), "ok": 0, "errors": 0, "skipped": 0}
    for state in sites.values():
        status = state.get("status")
        if status == "error":
            counts["errors"] += 1
        elif status == "skipped":
            counts["skipped"] += 1
        elif status in ("done", "installed"):
            counts["ok"] += 1
    return counts


def record(kind: str, *, started_at: Optional[str], status: str = "done", scope: Optional[str] = None,
           detail: Optional[str] = None, counts: Optional[dict] = None, path: Optional[str] = None) -> None:
    """Ajoute une opération terminée en tête du journal. Ne lève jamais : un journal illisible
    ou impossible à écrire ne doit pas faire échouer le job qu'il décrit."""
    entry = {
        "kind": kind,
        "status": status,
        "scope": scope,
        "detail": detail,
        "started_at": started_at,
        "finished_at": now_utc(),
        **(counts or {}),
    }
    path = path or OPERATIONS_FILE
    try:
        with _lock:
            entries = read(path=path, limit=MAX_ENTRIES)
            write_json_atomic(path, [entry, *entries][:MAX_ENTRIES])
    except Exception as e:
        print(f"⚠️  Journal des opérations non écrit : {e}")


def read(limit: int = 10, path: Optional[str] = None) -> list[dict]:
    """Les `limit` dernières opérations, la plus récente d'abord ([] si le journal est absent ou illisible)."""
    try:
        with open(path or OPERATIONS_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return []
    return [e for e in data if isinstance(e, dict)][:limit] if isinstance(data, list) else []
