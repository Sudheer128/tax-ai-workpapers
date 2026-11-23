"""Integration settings (env prefix TAXAI_). Kept in this module so core config.py stays untouched.

All external connectors default to the real public endpoints; tests inject an httpx MockTransport
via `set_transport()`, so no network is ever used in tests.
"""
from functools import lru_cache

import httpx
from pydantic_settings import BaseSettings, SettingsConfigDict


class IntegSettings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="TAXAI_", env_file=".env", extra="ignore")

    public_api_url: str = "http://localhost:8000"  # where providers reach /v1 (OAuth redirect, webhooks)

    # Zoho Books (India data centre). Register a "Server-based application" at https://api-console.zoho.in
    zoho_client_id: str | None = None
    zoho_client_secret: str | None = None
    zoho_redirect_uri: str | None = None  # default: {public_api_url}/v1/integrations/zoho/callback
    zoho_accounts_url: str = "https://accounts.zoho.in"
    zoho_api_url: str = "https://www.zohoapis.in"
    zoho_scopes: str = "ZohoBooks.settings.READ,ZohoBooks.banking.READ,ZohoBooks.accountants.READ"

    # Inbound email (per-engagement forwarding address) and provider webhook signing secret.
    inbound_email_domain: str = "in.taxai.local"
    inbound_webhook_secret: str | None = None  # HMAC secret for the generic raw-MIME relay format
    mailgun_signing_key: str | None = None     # Mailgun "HTTP webhook signing key" (routes forward)
    inbound_max_skew_seconds: int = 300

    # Google Drive / Microsoft Graph endpoints (overridable for sandboxes)
    google_drive_api_url: str = "https://www.googleapis.com/drive/v3"
    graph_api_url: str = "https://graph.microsoft.com/v1.0"

    # ITR JSON: software id issued by the Income Tax Department to registered utilities (CreationInfo.SWCreatedBy)
    itd_software_id: str | None = None

    # Public API
    api_default_rate_per_minute: int = 120
    webhook_allow_http: bool = False  # only https targets in production
    webhook_timeout_seconds: float = 10.0


@lru_cache
def integ_settings() -> IntegSettings:
    return IntegSettings()


_transport: httpx.BaseTransport | None = None


def set_transport(transport: httpx.BaseTransport | None) -> None:
    """Route every outbound connector call through `transport` (tests: httpx.MockTransport)."""
    global _transport
    _transport = transport


def http_client(timeout: float = 30.0) -> httpx.Client:
    return httpx.Client(transport=_transport, timeout=timeout, follow_redirects=False)
