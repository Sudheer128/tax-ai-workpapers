"""Channel adapters. Each has a real provider implementation and a sandbox/console mode.

Adapters only transport an already-approved message; approval is enforced by `taxai.messaging.service`.
`transport` arguments accept an `httpx` transport so the live HTTP code paths are testable offline.
"""
import logging
import re
import smtplib
import uuid
from dataclasses import dataclass, field
from email.message import EmailMessage

import httpx

from taxai.messaging.config import MessagingSettings, messaging_settings

log = logging.getLogger("taxai.messaging")

# Messages "sent" in console/sandbox mode (process-local; for dev inspection and tests).
SANDBOX_OUTBOX: list[dict] = []

EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
EXPO_RE = re.compile(r"^Expo(nent)?PushToken\[[A-Za-z0-9_\-]+\]$")
E164_IN = re.compile(r"^\+91[6-9][0-9]{9}$")


class SendError(Exception):
    pass


@dataclass
class Envelope:
    channel: str
    recipient: str
    body: str
    subject: str | None = None
    data: dict = field(default_factory=dict)


def validate_recipient(channel: str, recipient: str) -> None:
    ok = {
        "email": EMAIL_RE.match(recipient),
        "push": EXPO_RE.match(recipient) or recipient.startswith("user:"),
        "whatsapp": E164_IN.match(recipient),
        "sms": E164_IN.match(recipient),
    }.get(channel)
    if channel not in ("email", "push", "whatsapp", "sms"):
        raise SendError(f"unknown channel '{channel}'")
    if not ok:
        raise SendError(f"invalid {channel} recipient")


def _sandbox(env: Envelope, mode: str) -> str:
    ref = f"{mode}-{uuid.uuid4().hex[:12]}"
    SANDBOX_OUTBOX.append({"channel": env.channel, "recipient": env.recipient, "subject": env.subject,
                           "body": env.body, "data": env.data, "provider_ref": ref})
    log.info("[%s] %s -> %s: %s", mode, env.channel, env.recipient, env.subject or env.body[:60])
    return ref


class EmailAdapter:
    def __init__(self, s: MessagingSettings | None = None, smtp_factory=smtplib.SMTP):
        self.s = s or messaging_settings()
        self.smtp_factory = smtp_factory

    def send(self, env: Envelope) -> str:
        if self.s.messaging_mode != "live":
            return _sandbox(env, "console")
        if not self.s.smtp_host:
            raise SendError("SMTP not configured (TAXAI_SMTP_HOST)")
        m = EmailMessage()
        m["From"], m["To"], m["Subject"] = self.s.smtp_from, env.recipient, env.subject or "(no subject)"
        mid = f"<{uuid.uuid4().hex}@taxai>"
        m["Message-ID"] = mid
        m.set_content(env.body)
        try:
            with self.smtp_factory(self.s.smtp_host, self.s.smtp_port, timeout=30) as smtp:
                if self.s.smtp_starttls:
                    smtp.starttls()
                if self.s.smtp_user:
                    smtp.login(self.s.smtp_user, self.s.smtp_password or "")
                smtp.send_message(m)
        except (smtplib.SMTPException, OSError) as e:
            raise SendError(f"smtp: {e}")
        return mid


class ExpoPushAdapter:
    def __init__(self, s: MessagingSettings | None = None, transport: httpx.BaseTransport | None = None):
        self.s = s or messaging_settings()
        self.transport = transport

    def send(self, env: Envelope) -> str:
        if self.s.messaging_mode != "live":
            return _sandbox(env, "fake-push")
        headers = {"Accept": "application/json", "Content-Type": "application/json"}
        if self.s.expo_access_token:
            headers["Authorization"] = f"Bearer {self.s.expo_access_token}"
        payload = [{"to": env.recipient, "title": env.subject or "TaxAI", "body": env.body, "data": env.data,
                    "sound": "default"}]
        try:
            with httpx.Client(transport=self.transport, timeout=15) as h:
                r = h.post(self.s.expo_push_url, json=payload, headers=headers)
        except httpx.HTTPError as e:
            raise SendError(f"expo: {e}")
        if r.status_code != 200:
            raise SendError(f"expo HTTP {r.status_code}")
        ticket = (r.json().get("data") or [{}])[0]
        if ticket.get("status") != "ok":
            raise SendError(f"expo: {ticket.get('message') or ticket.get('details') or 'error'}")
        return ticket.get("id", "")


class WhatsAppAdapter:
    """Meta WhatsApp Cloud API. Business-initiated messages must use a Meta-approved template;
    the approved message body is sent as the template's single body parameter."""

    def __init__(self, s: MessagingSettings | None = None, transport: httpx.BaseTransport | None = None):
        self.s = s or messaging_settings()
        self.transport = transport

    def send(self, env: Envelope) -> str:
        if self.s.messaging_mode != "live":
            return _sandbox(env, "sandbox-whatsapp")
        if not (self.s.whatsapp_token and self.s.whatsapp_phone_number_id and self.s.whatsapp_template):
            raise SendError("WhatsApp not configured (needs Meta business verification, token, phone id, template)")
        payload = {"messaging_product": "whatsapp", "to": env.recipient.lstrip("+"), "type": "template",
                   "template": {"name": self.s.whatsapp_template, "language": {"code": self.s.whatsapp_template_lang},
                                "components": [{"type": "body", "parameters": [{"type": "text", "text": env.body[:1000]}]}]}}
        url = f"{self.s.whatsapp_api_url}/{self.s.whatsapp_phone_number_id}/messages"
        try:
            with httpx.Client(transport=self.transport, timeout=15) as h:
                r = h.post(url, json=payload, headers={"Authorization": f"Bearer {self.s.whatsapp_token}"})
        except httpx.HTTPError as e:
            raise SendError(f"whatsapp: {e}")
        if r.status_code >= 300:
            raise SendError(f"whatsapp HTTP {r.status_code}")
        return (r.json().get("messages") or [{}])[0].get("id", "")


class SmsAdapter:
    """Generic DLT-compliant SMS gateway. TRAI rules: registered entity id, sender header and a
    content template id must accompany every commercial SMS in India."""

    def __init__(self, s: MessagingSettings | None = None, transport: httpx.BaseTransport | None = None):
        self.s = s or messaging_settings()
        self.transport = transport

    def send(self, env: Envelope) -> str:
        if self.s.messaging_mode != "live":
            return _sandbox(env, "sandbox-sms")
        s = self.s
        if not (s.sms_api_url and s.sms_api_key and s.sms_sender_id and s.sms_dlt_entity_id and s.sms_dlt_template_id):
            raise SendError("SMS not configured (needs TRAI DLT entity id, header and template id)")
        payload = {"to": env.recipient, "sender": s.sms_sender_id, "message": env.body[:480],
                   "dlt_entity_id": s.sms_dlt_entity_id, "dlt_template_id": s.sms_dlt_template_id}
        try:
            with httpx.Client(transport=self.transport, timeout=15) as h:
                r = h.post(s.sms_api_url, json=payload, headers={"Authorization": f"Bearer {s.sms_api_key}"})
        except httpx.HTTPError as e:
            raise SendError(f"sms: {e}")
        if r.status_code >= 300:
            raise SendError(f"sms HTTP {r.status_code}")
        body = r.json() if r.headers.get("content-type", "").startswith("application/json") else {}
        return str(body.get("id") or body.get("message_id") or "")


def adapter_for(channel: str):
    return {"email": EmailAdapter, "push": ExpoPushAdapter, "whatsapp": WhatsAppAdapter, "sms": SmsAdapter}[channel]()
