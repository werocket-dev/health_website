"""Actions à mener : les sites confirmés « bien cassés » (verdict sur une alerte de l'IA), jusqu'à
l'envoi d'un ticket à la cheffe de projet puis la résolution.

Cycle d'une action :
  a_traiter    créée par le verdict « le site est bien cassé » ;
  ticket       le mail de ticket est parti (date et message gardés) ;
  resolue      marquée comme réglée à la main.

Une action « à traiter » suit le verdict : changer d'avis (fausse alerte) ou annuler la retire. Une
fois le ticket envoyé, elle reste jusqu'à sa résolution, quoi qu'il arrive au verdict. Un nouveau
verdict « cassé » sur un site qui a déjà une action ouverte la met à jour au lieu d'en créer une autre.
"""

import base64
import html
import json
import os
import threading
import uuid
from typing import Optional
from urllib.parse import urlparse

from . import ia_verdicts, mailer
from .config import DATA_DIR
from .json_store import write_json_atomic
from .operations_log import now_utc

ACTIONS_FILE = os.path.join(DATA_DIR, "actions.json")
STATUSES = ("a_traiter", "ticket", "resolue")
TICKET_RECIPIENTS = "TICKET_MAIL_TO"
MAX_MESSAGE_CHARS = 5000

_lock = threading.Lock()


class ActionError(Exception):
    """Demande impossible (action inconnue, ticket déjà envoyé...) : message pour l'utilisateur."""


def read_all(path: Optional[str] = None) -> list[dict]:
    try:
        with open(path or ACTIONS_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return []
    return [a for a in data if isinstance(a, dict)] if isinstance(data, list) else []


def _open_action(actions: list[dict], scope: str, url: str) -> Optional[dict]:
    return next((a for a in actions if a.get("scope") == scope and a.get("url") == url
                 and a.get("status") != "resolue"), None)


def on_verdict(scope: str, url: str, client: Optional[str], entry: Optional[dict]) -> None:
    """À appeler après chaque verdict (entry = verdict enregistré, ou None s'il a été retiré)."""
    with _lock:
        actions = read_all()
        current = _open_action(actions, scope, url)
        if entry and entry.get("verdict") == "broken":
            details = {"client": client, "verdict_at": entry.get("decided_at"), "scores": entry.get("scores") or {},
                       "flagged": entry.get("flagged") or [], "labels": entry.get("labels") or []}
            if current:
                current.update(details)
            else:
                actions.append({"id": uuid.uuid4().hex, "scope": scope, "url": url, "status": "a_traiter",
                                "created_at": now_utc(), **details})
        elif current and current.get("status") == "a_traiter":
            actions.remove(current)  # fausse alerte ou avis annulé avant tout ticket
        else:
            return
        write_json_atomic(ACTIONS_FILE, actions)


def list_actions(scope: str) -> list[dict]:
    """Actions du périmètre : à traiter d'abord, puis tickets envoyés, puis résolues ; récentes d'abord."""
    order = {s: i for i, s in enumerate(STATUSES)}
    items = sorted((a for a in read_all() if a.get("scope") == scope),
                   key=lambda a: a.get("created_at") or "", reverse=True)
    return sorted(items, key=lambda a: order.get(a.get("status"), len(order)))


def _get(actions: list[dict], action_id: str) -> dict:
    action = next((a for a in actions if a.get("id") == action_id), None)
    if not action:
        raise ActionError("Action inconnue")
    return action


def _domain(url: str) -> str:
    return urlparse(url if "://" in url else "https://" + url).netloc or url


def default_ticket(action: dict) -> dict:
    """Objet et message proposés pour le ticket (le message reste modifiable avant l'envoi)."""
    name = action.get("client") or _domain(action["url"])
    captures = ", ".join(action.get("flagged") or []) or "—"
    subject = f"Site cassé : {name} ({_domain(action['url'])})"
    message = (
        "Bonjour,\n\n"
        f"Le site {name} ({action['url']}) semble cassé : l'audit de santé l'a signalé et nous l'avons "
        "vérifié à la main.\n\n"
        f"Page(s) concernée(s) : {captures}. Les captures sont en pièce jointe.\n\n"
        "Peux-tu ouvrir un ticket pour qu'il soit corrigé ?\n\n"
        "Merci !"
    )
    return {"subject": subject, "message": message}


def _attachments(action: dict) -> list[dict]:
    """Les captures jugées, en pièces jointes (celles qui existent encore dans ia_labels/)."""
    files = []
    for label in action.get("labels") or []:
        verdict, _, filename = label.partition("/")
        path = ia_verdicts.label_path(verdict, filename)
        if path:
            with open(path, "rb") as f:
                files.append({"name": filename, "content": base64.b64encode(f.read()).decode("ascii")})
    return files


def ticket_configured() -> bool:
    return mailer.is_configured(TICKET_RECIPIENTS)


def send_ticket(action_id: str, message: str) -> dict:
    """Envoie le ticket de l'action par mail (Brevo) et la passe en « ticket ». Le texte saisi est
    échappé avant d'aller dans le HTML du mail. Lève ActionError ou mailer.MailError."""
    message = (message or "").strip()
    if not message:
        raise ActionError("Le message est vide")
    if len(message) > MAX_MESSAGE_CHARS:
        raise ActionError(f"Message trop long ({MAX_MESSAGE_CHARS} caractères au plus)")
    if not ticket_configured():
        raise ActionError("Envoi non configuré : BREVO_API_KEY, MAIL_FROM et TICKET_MAIL_TO sont nécessaires")
    with _lock:
        actions = read_all()
        action = _get(actions, action_id)
        if action.get("status") != "a_traiter":
            raise ActionError("Le ticket de ce site a déjà été envoyé")
        subject = default_ticket(action)["subject"]
        body = html.escape(message).replace("\n", "<br>")
        link = action["url"] if action["url"].startswith(("http://", "https://")) else "https://" + action["url"]
        page = (f'<div style="font-family:Arial,sans-serif;font-size:14px;line-height:1.5;color:#17191C">'
                f'<p>{body}</p><p style="color:#5C636B;font-size:12px">Site : '
                f'<a href="{html.escape(link, quote=True)}">{html.escape(action["url"])}</a></p></div>')
        mailer.send(subject, page, message, recipients_variable=TICKET_RECIPIENTS, attachments=_attachments(action))
        action.update({"status": "ticket", "ticket_sent_at": now_utc(), "ticket_message": message,
                       "ticket_subject": subject})
        write_json_atomic(ACTIONS_FILE, actions)
        return action


def resolve(action_id: str) -> dict:
    with _lock:
        actions = read_all()
        action = _get(actions, action_id)
        action.update({"status": "resolue", "resolved_at": now_utc()})
        write_json_atomic(ACTIONS_FILE, actions)
        return action
