"""Historique des mises à jour de plugins lancées depuis la plateforme.

Une ligne par demande de mise à jour (site, plugin, versions avant/après, état actif avant/après,
réactivation éventuelle), pour pouvoir répondre à « qu'a-t-on mis à jour tel jour ? ». Le journal
des opérations (operations.json) ne garde que les jobs de masse et seulement les 50 derniers.
"""

import json
import os
import threading
from typing import Optional

from .config import DATA_DIR
from .json_store import write_json_atomic
from .operations_log import now_utc

HISTORY_FILE = os.path.join(DATA_DIR, "plugin_updates_history.json")
MAX_ENTRIES = 5000

_lock = threading.Lock()


def record(entry: dict, path: Optional[str] = None) -> None:
    """Ajoute une mise à jour en tête de l'historique. Ne lève jamais : un historique illisible
    ou impossible à écrire ne doit pas faire échouer la mise à jour qu'il décrit."""
    path = path or HISTORY_FILE
    try:
        with _lock:
            entries = read(limit=MAX_ENTRIES, path=path)
            write_json_atomic(path, [{"at": now_utc(), **entry}, *entries][:MAX_ENTRIES])
    except Exception as e:
        print(f"⚠️  Historique des mises à jour non écrit : {e}")


def read(limit: int = 200, path: Optional[str] = None, since: Optional[str] = None,
         until: Optional[str] = None, url: Optional[str] = None, plugin: Optional[str] = None) -> list[dict]:
    """Les mises à jour les plus récentes d'abord ([] si l'historique est absent ou illisible).
    `since`/`until` : dates « AAAA-MM-JJ » (UTC, bornes incluses) ; `plugin` : slug exact."""
    try:
        with open(path or HISTORY_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return []
    if not isinstance(data, list):
        return []
    out = []
    for e in data:
        if not isinstance(e, dict):
            continue
        day = str(e.get("at", ""))[:10]
        if (since and day < since) or (until and day > until):
            continue
        if (url and e.get("url") != url) or (plugin and e.get("plugin_slug") != plugin):
            continue
        out.append(e)
        if len(out) >= limit:
            break
    return out
