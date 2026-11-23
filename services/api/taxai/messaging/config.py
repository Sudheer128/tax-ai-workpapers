"""Messaging settings (env prefix TAXAI_). See docs/open-items/platform.md.

`messaging_mode`: "console" (default; nothing leaves the machine, messages are logged and kept in
`taxai.messaging.adapters.SANDBOX_OUTBOX`) or "live" (real providers, credentials required).
"""
from pydantic_settings import BaseSettings, SettingsConfigDict


class MessagingSettings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="TAXAI_", env_file=".env", extra="ignore")

    messaging_mode: str = "console"

    smtp_host: str | None = None
    smtp_port: int = 587
    smtp_user: str | None = None
    smtp_password: str | None = None
    smtp_from: str = "TaxAI Workpapers <no-reply@localhost>"
    smtp_starttls: bool = True

    expo_push_url: str = "https://exp.host/--/api/v2/push/send"
    expo_access_token: str | None = None  # optional "enhanced push security" token

    whatsapp_api_url: str = "https://graph.facebook.com/v21.0"
    whatsapp_token: str | None = None
    whatsapp_phone_number_id: str | None = None
    whatsapp_template: str | None = None  # Meta-approved template for business-initiated messages
    whatsapp_template_lang: str = "en"

    sms_api_url: str | None = None  # DLT-compliant gateway endpoint (e.g. MSG91 / Gupshup / Kaleyra)
    sms_api_key: str | None = None
    sms_sender_id: str | None = None  # 6-char DLT header
    sms_dlt_entity_id: str | None = None  # TRAI DLT principal entity id
    sms_dlt_template_id: str | None = None  # DLT-registered content template id


def messaging_settings() -> MessagingSettings:
    return MessagingSettings()
