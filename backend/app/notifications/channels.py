"""Outgoing channels. A channel either sends or raises ChannelError; the outbox does the rest."""

import logging
import smtplib
from dataclasses import dataclass
from email.message import EmailMessage
from typing import Protocol

import redis

from app.config import Settings, get_settings
from app.integrations import IntegrationError, check_remote

log = logging.getLogger(__name__)

# Dev-only switch that makes the dev mailbox fail, so retries and dead rows can be shown live.
OUTAGE_KEY = "wasp:notify:dev_mailbox_outage"


class ChannelError(Exception):
    """A delivery attempt failed in a way worth retrying."""


@dataclass(frozen=True)
class Message:
    to: str
    subject: str
    body: str


class Channel(Protocol):
    name: str

    def send(self, message: Message) -> None: ...


class OutageFlag(Protocol):
    def get(self) -> bool: ...

    def set(self, broken: bool) -> None: ...


class RedisOutageFlag:
    """Shared through Redis so the API process and the Celery worker see the same switch."""

    def get(self) -> bool:
        try:  # fail open (no outage) if Redis can't be reached
            return bool(redis.Redis.from_url(get_settings().redis_url).get(OUTAGE_KEY))
        except redis.RedisError:
            return False

    def set(self, broken: bool) -> None:
        client = redis.Redis.from_url(get_settings().redis_url)
        if broken:
            client.set(OUTAGE_KEY, "1")
        else:
            client.delete(OUTAGE_KEY)


class MemoryOutageFlag:
    """In-process switch for tests, so they never touch (or leave behind) the dev stack's flag."""

    def __init__(self) -> None:
        self.broken = False

    def get(self) -> bool:
        return self.broken

    def set(self, broken: bool) -> None:
        self.broken = broken


_outage_flag: OutageFlag = RedisOutageFlag()


def set_outage_flag(flag: OutageFlag) -> None:
    global _outage_flag
    _outage_flag = flag


def outage_active() -> bool:
    """Whether the simulated dev-mailbox outage is on."""
    return _outage_flag.get()


def set_outage(broken: bool) -> None:
    _outage_flag.set(broken)


class DevMailbox:
    """The default channel: nothing leaves the machine. The delivery row keeps the rendered email,
    which the admin Delivery tab shows, so delivery can be demonstrated offline."""

    name = "dev_mailbox"

    def send(self, message: Message) -> None:
        if outage_active():
            raise ChannelError("The dev mailbox is switched off (simulated outage)")


class Smtp:
    """Plain SMTP through the standard library. Enabled only when WASP_SMTP_HOST is set."""

    name = "smtp"

    def __init__(self, settings: Settings) -> None:
        self.settings = settings

    def send(self, message: Message) -> None:
        s = self.settings
        mail = EmailMessage()
        mail["From"], mail["To"], mail["Subject"] = s.smtp_from, message.to, message.subject
        mail.set_content(message.body)
        try:
            with smtplib.SMTP(s.smtp_host, s.smtp_port, timeout=10) as server:
                if s.smtp_starttls:
                    server.starttls()
                if s.smtp_user:
                    server.login(s.smtp_user, s.smtp_password)
                server.send_message(mail)
        except (OSError, smtplib.SMTPException) as exc:
            raise ChannelError(f"{type(exc).__name__}: {exc}") from exc


class Sandes:
    """Mock SMS-style channel. Outside mock mode it fails through the shared integration stub."""

    name = "sandes"

    def send(self, message: Message) -> None:
        try:
            if get_settings().sandes_mode != "mock":
                check_remote("sandes")
        except IntegrationError as exc:
            raise ChannelError(str(exc)) from exc


def enabled_channels(settings: Settings | None = None) -> list[Channel]:
    """The email channel in use (SMTP when configured, otherwise the dev mailbox), plus Sandes
    when its mock is on."""
    settings = settings or get_settings()
    channels: list[Channel] = [Smtp(settings)] if settings.smtp_host else [DevMailbox()]
    # shortcut: no mobile on User, so the Sandes mock uses the email; add a mobile field when real
    if settings.sandes_mode != "off":
        channels.append(Sandes())
    return channels
