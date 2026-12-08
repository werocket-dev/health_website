"""Verdicts humains sur les alertes de l'IA (« le site est bien cassé » / « fausse alerte »).

Chaque verdict copie les captures signalées dans data/ia_labels/broken ou data/ia_labels/healthy,
au format attendu par les scripts d'entraînement (scripts_entrainement) : de quoi réentraîner le
modèle sur ses propres erreurs.

Un verdict est rangé par périmètre et par site (le parc et l'onglet Test ne s'écrasent pas), et vaut
tant que les captures jugées n'ont pas été refaites : un nouvel audit de CE site demande un nouvel
avis, un audit d'autres sites ne change rien.

Quand un nouvel avis remplace un avis portant sur des captures refaites depuis, l'ancien passe dans
ia_verdicts_archive.json et ses copies restent : elles ont été jugées, ce sont des données
d'entraînement. Seul un changement d'avis sur les MÊMES captures déplace ou retire les copies.
"""

import json
import os
import re
import shutil
import threading
import zipfile
from typing import Optional

from .captures import capture_path, file_stem, taken_at
from .config import DATA_DIR
from .json_store import write_json_atomic
from .operations_log import now_utc

VERDICTS_FILE = os.path.join(DATA_DIR, "ia_verdicts.json")
ARCHIVE_FILE = os.path.join(DATA_DIR, "ia_verdicts_archive.json")
LABELS_DIR = os.path.join(DATA_DIR, "ia_labels")
VERDICTS = ("broken", "healthy")

# Nom d'une copie : « exemple.fr_contact_20261208-133716.png » (voir save). Le premier motif garde
# tout fichier lu dans les dossiers dans ces caractères (ni « / » ni « .. ») ; le second le découpe.
_LABEL_FILENAME = re.compile(r"^[a-z0-9][a-z0-9._-]*\.png$")
_LABEL_PARTS = re.compile(r"^.+_(?P<capture>accueil|contact|mobile)_\d{8}-\d{6}\.png$")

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


def _read_archive() -> list:
    try:
        with open(ARCHIVE_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return []
    return [e for e in data if isinstance(e, dict)] if isinstance(data, list) else []


def _captures_retaken(entry: dict, url: str, scope: str) -> bool:
    """Les captures jugées par ce verdict ont-elles été refaites (ou supprimées) depuis ?"""
    judged = entry.get("captures_taken_at") or {}
    return bool(judged) and _captures_taken_at(url, scope, list(judged)) != judged


def save(url: str, verdict: Optional[str], scores: dict, flagged: list[str], scope: str,
         client: Optional[str] = None) -> Optional[dict]:
    """Enregistre (ou retire, verdict=None) le verdict du site et range les captures signalées
    dans le dossier d'entraînement correspondant. Un changement d'avis sur les mêmes captures
    déplace les copies ; un ancien avis sur des captures refaites depuis est archivé avec elles."""
    if verdict is not None and verdict not in VERDICTS:
        raise ValueError(f"verdict invalide : {verdict!r}")
    with _lock:
        verdicts = read_all()
        previous = verdicts.pop(_key(scope, url), None)
        if previous and _captures_retaken(previous, url, scope):
            write_json_atomic(ARCHIVE_FILE, _read_archive() + [previous])
        else:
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
                "verdict": verdict, "url": url, "client": client, "scope": scope, "decided_at": decided_at,
                "scores": scores, "flagged": flagged, "labels": labels,
                "captures_taken_at": _captures_taken_at(url, scope, flagged),
            }
            verdicts[_key(scope, url)] = entry
        write_json_atomic(VERDICTS_FILE, verdicts)
        return entry


def list_labels() -> list[dict]:
    """Les copies présentes dans ia_labels/, avec ce que l'on sait d'elles (avis en cours ou archivé) :
    site, périmètre, capture, score de l'IA, date de l'avis. Les plus récentes d'abord."""
    known = {}
    for entry in [*read_all().values(), *_read_archive()]:
        if isinstance(entry, dict):
            for name in entry.get("labels") or []:
                known[name] = entry
    items = []
    for verdict in VERDICTS:
        try:
            filenames = sorted(os.listdir(os.path.join(LABELS_DIR, verdict)))
        except OSError:
            continue
        for filename in filenames:
            if not _LABEL_FILENAME.match(filename):
                continue
            name = f"{verdict}/{filename}"
            entry = known.get(name, {})
            parts = _LABEL_PARTS.match(filename)
            capture = parts["capture"] if parts else None
            items.append({
                "file": name, "verdict": verdict, "capture": capture,
                "url": entry.get("url"), "client": entry.get("client"), "scope": entry.get("scope"),
                "score": (entry.get("scores") or {}).get(capture), "decided_at": entry.get("decided_at"),
            })
    items.sort(key=lambda i: i["decided_at"] or "", reverse=True)
    return items


def label_path(verdict: str, filename: str) -> Optional[str]:
    """Chemin d'une copie, ou None. Le dossier est l'un des deux verdicts et le nom ne contient ni
    « / » ni « .. » : on ne lit rien en dehors de ia_labels/."""
    if verdict not in VERDICTS or not _LABEL_FILENAME.match(filename):
        return None
    path = os.path.join(LABELS_DIR, verdict, filename)
    return path if os.path.isfile(path) else None


def label_file(label: str) -> Optional[str]:
    """Chemin d'une copie désignée par « broken/nom.png » (le format de `labels`), ou None."""
    verdict, _, filename = label.partition("/")
    return label_path(verdict, filename)


def write_zip(target, items: list[dict]) -> None:
    """Zip du jeu d'entraînement : broken/ et healthy/, plus labels.json (une ligne par image, avec
    le site et l'indication « jeu de test » pour l'exclure de l'entraînement). Sans compression :
    les PNG le sont déjà."""
    with zipfile.ZipFile(target, "w", compression=zipfile.ZIP_STORED) as archive:
        kept = []
        for item in items:
            path = label_file(item["file"])
            if path:
                archive.write(path, item["file"])
                kept.append(item)
        archive.writestr("labels.json", json.dumps(kept, ensure_ascii=False, indent=2))
