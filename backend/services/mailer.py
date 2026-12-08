"""
Envoi de mails transactionnels via l'API HTTP de Brevo (https://developers.brevo.com/reference/sendtransacemail).

Configuration (variables d'environnement, voir .env.example) :
  BREVO_API_KEY   clé API Brevo (accès restreint « Emails transactionnels » suffit)
  MAIL_FROM       expéditeur vérifié dans Brevo (domaine authentifié)
  MAIL_FROM_NAME  nom affiché de l'expéditeur
  MAIL_TO         destinataires, séparés par des virgules
  MAIL_REPLY_TO   adresse de réponse (facultatif)

Sans BREVO_API_KEY, MAIL_FROM ou MAIL_TO, l'envoi est ignoré (en local, ou tant que ce n'est pas configuré).
"""
import os
from typing import Optional

import requests

BREVO_URL = "https://api.brevo.com/v3/smtp/email"


class MailError(Exception):
    """Brevo a refusé l'envoi (clé expirée ou invalide, IP non autorisée, expéditeur non vérifié...)."""


def recipients(variable: str = "MAIL_TO") -> list[str]:
    """Adresses d'une variable d'environnement, séparées par des virgules."""
    return [a.strip() for a in (os.getenv(variable) or "").split(",") if a.strip()]


def is_configured(to: Optional[list[str]] = None) -> bool:
    """Brevo et l'expéditeur réglés, et au moins un destinataire (`to`, sinon MAIL_TO)."""
    return bool(os.getenv("BREVO_API_KEY") and os.getenv("MAIL_FROM") and (recipients() if to is None else to))


def send(subject: str, html: str, text: Optional[str] = None, to: Optional[list[str]] = None,
         attachments: Optional[list[dict]] = None) -> bool:
    """Envoie le mail à `to` (MAIL_TO par défaut). `attachments` : [{"name": "capture.png",
    "content": <base64>}]. False si l'envoi n'est pas configuré ; lève MailError si Brevo le refuse
    (à remonter dans Sentry : sinon on ne recevrait plus rien sans s'en rendre compte)."""
    to = recipients() if to is None else to
    if not is_configured(to):
        print("[mail] envoi ignoré : BREVO_API_KEY, MAIL_FROM ou destinataire manquant")
        return False
    payload = {
        "sender": {"email": os.getenv("MAIL_FROM"), "name": os.getenv("MAIL_FROM_NAME") or "WeRocket Santé"},
        "to": [{"email": a} for a in to],
        "subject": subject,
        "htmlContent": html,
    }
    if text:
        payload["textContent"] = text
    if attachments:
        payload["attachment"] = attachments
    reply_to = (os.getenv("MAIL_REPLY_TO") or "").strip()
    if reply_to:
        payload["replyTo"] = {"email": reply_to}
    try:
        r = requests.post(
            BREVO_URL,
            json=payload,
            headers={"api-key": os.getenv("BREVO_API_KEY"), "accept": "application/json"},
            timeout=20,
        )
    except requests.RequestException as e:
        raise MailError(f"Brevo injoignable : {e}") from e
    if r.status_code >= 300:
        # Le corps d'erreur de Brevo est un JSON {code, message} : jamais la clé, on peut le journaliser.
        raise MailError(f"Brevo a refusé l'envoi (HTTP {r.status_code}) : {r.text[:300]}")
    print(f"[mail] envoyé à {len(payload['to'])} destinataire(s) : {subject}")
    return True
