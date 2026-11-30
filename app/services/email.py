"""Outgoing email: a console sender for dev and an SMTP sender for staging/prod."""

import asyncio
import logging
import smtplib
import ssl
from dataclasses import dataclass
from email.message import EmailMessage as MimeMessage
from email.utils import make_msgid
from functools import lru_cache
from typing import Protocol

from app.core.config import Settings, get_settings

logger = logging.getLogger("yron.email")


@dataclass
class EmailMessage:
    to: str
    subject: str
    text: str


class EmailSender(Protocol):
    async def send(self, message: EmailMessage) -> None: ...


class ConsoleEmailSender:
    """Logs emails instead of sending them (dev). Links can be copied from the log."""

    async def send(self, message: EmailMessage) -> None:
        logger.warning(
            "EMAIL (console backend)\nTo: %s\nSubject: %s\n\n%s",
            message.to,
            message.subject,
            message.text,
        )


class SmtpEmailSender:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings

    def _send_sync(self, message: EmailMessage) -> None:
        s = self.settings
        mime = MimeMessage()
        mime["From"] = s.email_from
        mime["To"] = message.to
        mime["Subject"] = message.subject
        mime["Message-ID"] = make_msgid(domain=s.email_from.rpartition("@")[2].strip("> ") or None)
        mime.set_content(message.text)
        context = ssl.create_default_context()
        if s.smtp_ssl:
            smtp: smtplib.SMTP = smtplib.SMTP_SSL(
                s.smtp_host, s.smtp_port, timeout=s.smtp_timeout_seconds, context=context
            )
        else:
            smtp = smtplib.SMTP(s.smtp_host, s.smtp_port, timeout=s.smtp_timeout_seconds)
        with smtp:
            if s.smtp_starttls and not s.smtp_ssl:
                smtp.starttls(context=context)
            if s.smtp_username:
                smtp.login(s.smtp_username, s.smtp_password or "")
            smtp.send_message(mime)

    async def send(self, message: EmailMessage) -> None:
        await asyncio.to_thread(self._send_sync, message)


@lru_cache
def get_email_sender() -> EmailSender:
    settings = get_settings()
    if settings.email_backend == "smtp":
        return SmtpEmailSender(settings)
    return ConsoleEmailSender()


async def deliver(sender: EmailSender, message: EmailMessage) -> None:
    """Send in the background; failures are logged, never surfaced to the requester."""
    try:
        await sender.send(message)
    except Exception:  # noqa: BLE001
        logger.exception("Failed to send email to %s", message.to)


_TEMPLATES: dict[str, dict[str, tuple[str, str]]] = {
    "password_reset": {
        "en": (
            "Reset your Yron password",
            "Hi{name},\n\nWe received a request to reset your Yron password. Open the link "
            "below to choose a new one. It expires in {ttl} minutes and can be used once.\n\n"
            "{link}\n\nIf you didn't request this, you can ignore this email.",
        ),
        "de": (
            "Setze dein Yron-Passwort zurück",
            "Hallo{name},\n\nwir haben eine Anfrage zum Zurücksetzen deines Yron-Passworts "
            "erhalten. Öffne den folgenden Link, um ein neues zu wählen. Er ist {ttl} Minuten "
            "gültig und kann einmal verwendet werden.\n\n{link}\n\nFalls du das nicht "
            "angefordert hast, kannst du diese E-Mail ignorieren.",
        ),
        "hr": (
            "Ponovno postavi Yron lozinku",
            "Bok{name},\n\nzaprimili smo zahtjev za ponovno postavljanje tvoje Yron lozinke. "
            "Otvori poveznicu u nastavku i odaberi novu. Vrijedi {ttl} minuta i može se "
            "iskoristiti jednom.\n\n{link}\n\nAko to nisi zatražio/la, zanemari ovaj e-mail.",
        ),
    },
    "email_verify": {
        "en": (
            "Confirm your email for Yron",
            "Hi{name},\n\nPlease confirm your email address by opening the link below. It "
            "expires in {ttl} hours.\n\n{link}\n\nIf you didn't create a Yron account, you can "
            "ignore this email.",
        ),
        "de": (
            "Bestätige deine E-Mail für Yron",
            "Hallo{name},\n\nbitte bestätige deine E-Mail-Adresse über den folgenden Link. Er "
            "ist {ttl} Stunden gültig.\n\n{link}\n\nFalls du kein Yron-Konto erstellt hast, "
            "kannst du diese E-Mail ignorieren.",
        ),
        "hr": (
            "Potvrdi svoju e-mail adresu za Yron",
            "Bok{name},\n\npotvrdi svoju e-mail adresu otvaranjem poveznice u nastavku. "
            "Vrijedi {ttl} sati.\n\n{link}\n\nAko nisi otvorio/la Yron račun, zanemari ovaj "
            "e-mail.",
        ),
    },
}


def render(
    template: str, locale: str, to: str, *, link: str, ttl: int, name: str | None
) -> EmailMessage:
    variants = _TEMPLATES[template]
    subject, body = variants.get(locale) or variants["en"]
    return EmailMessage(
        to=to,
        subject=subject,
        text=body.format(name=f" {name}" if name else "", link=link, ttl=ttl),
    )
