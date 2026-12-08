"""Actions à mener : les sites confirmés « bien cassés » (verdict sur une alerte de l'IA), jusqu'à
l'envoi d'un ticket à la cheffe de projet (mail Brevo à TICKET_MAIL_TO) puis la résolution.

Les actions « à traiter » ne sont PAS enregistrées : elles se déduisent des verdicts « cassé »
(ia_verdicts.json). Elles suivent donc d'elles-mêmes les changements d'avis : une fausse alerte ou
une annulation les retire, sans synchronisation à maintenir. Un verdict reste dans ia_verdicts.json
jusqu'à l'avis suivant sur le site : un nouvel audit ne fait pas disparaître l'action.

Seul ce qui arrive ensuite est enregistré dans actions.json, rattaché au verdict d'origine (site +
date de l'avis) :
  envoi     le mail part (le temps de l'appel à Brevo : empêche un double envoi) ;
  ticket    le mail est parti (date et message gardés) ;
  resolue   site réparé, ou action retirée parce qu'elle n'a plus lieu d'être.
"""

import base64
import hashlib
import html
import json
import os
import threading
from typing import Optional

from . import ia_verdicts, mailer, url_guard
from .audit_report import INK, MUTED
from .config import DATA_DIR
from .json_store import write_json_atomic
from .operations_log import now_utc

ACTIONS_FILE = os.path.join(DATA_DIR, "actions.json")
TICKET_RECIPIENTS = "TICKET_MAIL_TO"
MAX_MESSAGE_CHARS = 5000
_ORDER = {"a_traiter": 0, "envoi": 1, "ticket": 1, "resolue": 2}

_lock = threading.Lock()


class ActionError(Exception):
    """Demande impossible (action inconnue, ticket déjà envoyé...) : message pour l'utilisateur."""


def read_all() -> list[dict]:
    try:
        with open(ACTIONS_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return []
    return [a for a in data if isinstance(a, dict)] if isinstance(data, list) else []


def _action_id(scope: str, url: str, verdict_at: str) -> str:
    """Identifiant stable d'une action : le même avant et après enregistrement."""
    return hashlib.sha1(f"{scope}|{url}|{verdict_at}".encode("utf-8")).hexdigest()[:16]


def _pending(stored: list[dict]) -> list[dict]:
    """Verdicts « cassé » sans suite enregistrée, ni ticket encore ouvert sur le même site."""
    handled = {a.get("id") for a in stored}
    busy = {(a.get("scope"), a.get("url")) for a in stored if a.get("status") in ("envoi", "ticket")}
    items = []
    for entry in ia_verdicts.read_all().values():
        if not isinstance(entry, dict) or entry.get("verdict") != "broken":
            continue
        scope, url, verdict_at = entry.get("scope"), entry.get("url"), entry.get("decided_at") or ""
        action_id = _action_id(scope, url, verdict_at)
        if not url or action_id in handled or (scope, url) in busy:
            continue
        items.append({"id": action_id, "scope": scope, "url": url, "status": "a_traiter",
                      "client": entry.get("client"), "verdict_at": verdict_at, "scores": entry.get("scores") or {},
                      "flagged": entry.get("flagged") or [], "labels": entry.get("labels") or []})
    return items


def _existing_labels(action: dict) -> list[str]:
    """Les captures de l'action encore présentes (un changement d'avis peut avoir retiré les copies)."""
    return [label for label in action.get("labels") or [] if ia_verdicts.label_file(label)]


def default_ticket(action: dict) -> dict:
    """Objet et message proposés pour le ticket (le message reste modifiable avant l'envoi)."""
    host = url_guard.host_of(action["url"])
    name = action.get("client") or host
    pages = ", ".join(action.get("flagged") or []) or "—"
    attached = " Les captures sont en pièce jointe." if action.get("labels") else ""
    message = (
        "Bonjour,\n\n"
        f"Le site {name} ({action['url']}) semble cassé : l'audit de santé l'a signalé et nous l'avons "
        "vérifié à la main.\n\n"
        f"Page(s) concernée(s) : {pages}.{attached}\n\n"
        "Peux-tu ouvrir un ticket pour qu'il soit corrigé ?\n\n"
        "Merci !"
    )
    return {"subject": f"Site cassé : {name} ({host})", "message": message}


def list_actions(scope: str) -> list[dict]:
    """Actions du périmètre : à traiter, puis tickets, puis résolues ; les plus récentes d'abord.
    Les actions à traiter portent le ticket proposé (`ticket`)."""
    stored = read_all()
    items = []
    for action in [*_pending(stored), *stored]:
        if action.get("scope") != scope:
            continue
        action = {**action, "labels": _existing_labels(action)}
        if action["status"] == "a_traiter":
            action["ticket"] = default_ticket(action)
        items.append(action)
    items.sort(key=lambda a: a.get("verdict_at") or "", reverse=True)
    return sorted(items, key=lambda a: _ORDER.get(a.get("status"), len(_ORDER)))


def ticket_problem() -> Optional[str]:
    """Pourquoi un ticket ne peut pas partir (None s'il le peut)."""
    if mailer.is_configured(mailer.recipients(TICKET_RECIPIENTS)):
        return None
    return f"Envoi non configuré : BREVO_API_KEY, MAIL_FROM et {TICKET_RECIPIENTS} (adresse de la cheffe de projet) sont nécessaires dans le .env du backend."


def _find(action_id: str, stored: list[dict]) -> tuple[Optional[dict], Optional[dict]]:
    """(action enregistrée, action à traiter) portant cet identifiant."""
    return (next((a for a in stored if a.get("id") == action_id), None),
            next((a for a in _pending(stored) if a["id"] == action_id), None))


def _update(action_id: str, change) -> dict:
    """Applique `change(liste, action)` sous le verrou et enregistre."""
    with _lock:
        stored = read_all()
        action = next((a for a in stored if a.get("id") == action_id), None)
        result = change(stored, action)
        write_json_atomic(ACTIONS_FILE, stored)
        return result


def _attachments(action: dict) -> list[dict]:
    files = []
    for label in _existing_labels(action):
        with open(ia_verdicts.label_file(label), "rb") as f:
            files.append({"name": label.partition("/")[2], "content": base64.b64encode(f.read()).decode("ascii")})
    return files


def send_ticket(action_id: str, message: str) -> dict:
    """Envoie le ticket par mail (captures en pièces jointes) et passe l'action en « ticket ».
    L'action est marquée « envoi » avant l'appel à Brevo, fait hors verrou : un second clic ne
    renvoie pas le mail, et les autres demandes n'attendent pas Brevo. Le texte saisi est échappé
    avant d'aller dans le HTML du mail. Lève ActionError ou mailer.MailError."""
    message = (message or "").strip()
    if not message:
        raise ActionError("Le message est vide")
    if len(message) > MAX_MESSAGE_CHARS:
        raise ActionError(f"Message trop long ({MAX_MESSAGE_CHARS} caractères au plus)")
    problem = ticket_problem()
    if problem:
        raise ActionError(problem)

    with _lock:
        stored = read_all()
        saved, pending = _find(action_id, stored)
        if saved:
            raise ActionError("Le ticket de ce site a déjà été envoyé")
        if not pending:
            raise ActionError("Action inconnue (l'avis a peut-être changé : recharge la page)")
        action = {**pending, "labels": _existing_labels(pending), "status": "envoi"}
        stored.append(action)
        write_json_atomic(ACTIONS_FILE, stored)

    subject = default_ticket(action)["subject"]
    link = url_guard.with_scheme(action["url"])
    page = (f'<div style="font-family:Arial,sans-serif;font-size:14px;line-height:1.5;color:{INK}">'
            f'<p>{html.escape(message).replace(chr(10), "<br>")}</p>'
            f'<p style="color:{MUTED};font-size:12px">Site : '
            f'<a href="{html.escape(link, quote=True)}">{html.escape(action["url"])}</a></p></div>')
    forget = lambda stored, a: a and stored.remove(a)  # rien n'est parti : l'action redevient « à traiter »
    try:
        sent = mailer.send(subject, page, message, to=mailer.recipients(TICKET_RECIPIENTS),
                           attachments=_attachments(action))
    except Exception:
        _update(action_id, forget)
        raise
    if not sent:
        _update(action_id, forget)
        raise ActionError(ticket_problem() or "Le mail n'est pas parti")

    def done(stored, a):
        a.update({"status": "ticket", "ticket_sent_at": now_utc(), "ticket_message": message})
        return a
    return _update(action_id, done)


def resolve(action_id: str) -> dict:
    """Site réparé, ou action retirée (« à traiter » qui n'a plus lieu d'être). Sans effet si déjà résolue."""
    def change(stored, saved):
        if saved:
            if saved.get("status") != "resolue":
                saved.update({"status": "resolue", "resolved_at": now_utc()})
            return saved
        pending = next((a for a in _pending(stored) if a["id"] == action_id), None)
        if not pending:
            raise ActionError("Action inconnue")
        action = {**pending, "status": "resolue", "resolved_at": now_utc()}
        stored.append(action)
        return action
    return _update(action_id, change)
