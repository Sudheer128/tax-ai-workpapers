"""INTEG tables. All tenant-scoped (firm_id => row-level security applied automatically).

Two narrow cross-tenant lookups by unguessable token hash (API keys, inbound email addresses) are
installed as SECURITY DEFINER functions right after their tables are created, mirroring the core
`invitation_lookup` pattern. They return only firm_id; every further read runs under that firm's RLS.
"""
import uuid
from datetime import datetime

from sqlalchemy import DDL, BigInteger, Boolean, DateTime, ForeignKey, Integer, String, Text, UniqueConstraint, event
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from taxai.models import Base, created, firm_fk, pk, utcnow


def _uuid_col(nullable: bool = True, fk: str | None = None, index: bool = False):
    args = [ForeignKey(fk, ondelete="CASCADE")] if fk else []
    return mapped_column(UUID(as_uuid=True), *args, nullable=nullable, index=index)


# ---------------------------------------------------------------- F-044 / F-045 imports & mappings

class ImportMapping(Base):
    """Column mapping template: source columns -> canonical Transaction fields (F-044)."""
    __tablename__ = "integ_import_mappings"
    id: Mapped[uuid.UUID] = pk()
    firm_id: Mapped[uuid.UUID] = firm_fk()
    name: Mapped[str] = mapped_column(String(200))
    version: Mapped[int] = mapped_column(Integer, default=1)
    config: Mapped[dict] = mapped_column(JSONB)
    created_by: Mapped[uuid.UUID | None] = _uuid_col()
    created_at: Mapped[datetime] = created()


class ImportRun(Base):
    __tablename__ = "integ_import_runs"
    id: Mapped[uuid.UUID] = pk()
    firm_id: Mapped[uuid.UUID] = firm_fk()
    engagement_id: Mapped[uuid.UUID] = _uuid_col(False, "engagements.id", index=True)
    document_id: Mapped[uuid.UUID | None] = _uuid_col()
    kind: Mapped[str] = mapped_column(String(30))  # mapped | tally_xml | zoho
    mapping_ref: Mapped[str | None] = mapped_column(String(120))
    mapping_version: Mapped[str | None] = mapped_column(String(20))
    status: Mapped[str] = mapped_column(String(20), default="done")  # done | partial | failed
    summary: Mapped[dict] = mapped_column(JSONB, default=dict)
    errors: Mapped[list] = mapped_column(JSONB, default=list)
    created_by: Mapped[uuid.UUID | None] = _uuid_col()
    created_at: Mapped[datetime] = created()


class TallyLedger(Base):
    """Ledger master imported from Tally (F-045)."""
    __tablename__ = "integ_tally_ledgers"
    __table_args__ = (UniqueConstraint("engagement_id", "name"),)
    id: Mapped[uuid.UUID] = pk()
    firm_id: Mapped[uuid.UUID] = firm_fk()
    engagement_id: Mapped[uuid.UUID] = _uuid_col(False, "engagements.id", index=True)
    name: Mapped[str] = mapped_column(String(300))
    parent: Mapped[str | None] = mapped_column(String(300))
    opening_balance_paise: Mapped[int | None] = mapped_column(BigInteger)
    opening_direction: Mapped[str | None] = mapped_column(String(2))
    guid: Mapped[str | None] = mapped_column(String(120))
    document_id: Mapped[uuid.UUID | None] = _uuid_col()


class LedgerMap(Base):
    """Our account_code -> Tally ledger name (used when exporting to TallyPrime)."""
    __tablename__ = "integ_ledger_maps"
    __table_args__ = (UniqueConstraint("engagement_id", "account_code"),)
    id: Mapped[uuid.UUID] = pk()
    firm_id: Mapped[uuid.UUID] = firm_fk()
    engagement_id: Mapped[uuid.UUID] = _uuid_col(False, "engagements.id", index=True)
    account_code: Mapped[str] = mapped_column(String(300))
    tally_ledger: Mapped[str] = mapped_column(String(300))


# ---------------------------------------------------------------- F-008 consent, inbox, held items

class IntegrationConsent(Base):
    """Explicit consent per source (email inbox, drive, outlook, zoho). Revocable."""
    __tablename__ = "integ_consents"
    id: Mapped[uuid.UUID] = pk()
    firm_id: Mapped[uuid.UUID] = firm_fk()
    user_id: Mapped[uuid.UUID | None] = _uuid_col()
    source: Mapped[str] = mapped_column(String(20))  # email | drive | outlook | zoho
    engagement_id: Mapped[uuid.UUID | None] = _uuid_col()
    scope: Mapped[str] = mapped_column(Text, default="")
    granted_at: Mapped[datetime] = created()
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    revoked_by: Mapped[uuid.UUID | None] = _uuid_col()


class InboxAddress(Base):
    __tablename__ = "integ_inbox_addresses"
    id: Mapped[uuid.UUID] = pk()
    firm_id: Mapped[uuid.UUID] = firm_fk()
    engagement_id: Mapped[uuid.UUID] = _uuid_col(False, "engagements.id", index=True)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    token_enc: Mapped[str] = mapped_column(Text)
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    consent_id: Mapped[uuid.UUID | None] = _uuid_col()
    created_by: Mapped[uuid.UUID | None] = _uuid_col()
    created_at: Mapped[datetime] = created()


class InboundEmail(Base):
    __tablename__ = "integ_inbound_emails"
    __table_args__ = (UniqueConstraint("firm_id", "raw_sha256"),)
    id: Mapped[uuid.UUID] = pk()
    firm_id: Mapped[uuid.UUID] = firm_fk()
    engagement_id: Mapped[uuid.UUID] = _uuid_col(False)
    inbox_id: Mapped[uuid.UUID] = _uuid_col(False)
    provider: Mapped[str] = mapped_column(String(30))
    message_id: Mapped[str | None] = mapped_column(String(500))
    sender: Mapped[str | None] = mapped_column(String(320))
    subject: Mapped[str | None] = mapped_column(String(500))
    raw_sha256: Mapped[str] = mapped_column(String(64))
    summary: Mapped[dict] = mapped_column(JSONB, default=dict)
    received_at: Mapped[datetime] = created()


class InboundItem(Base):
    """One file arriving through email/drive/outlook. Wrong-client files are held here (never assigned)."""
    __tablename__ = "integ_inbound_items"
    id: Mapped[uuid.UUID] = pk()
    firm_id: Mapped[uuid.UUID] = firm_fk()
    engagement_id: Mapped[uuid.UUID] = _uuid_col(False, index=True)  # engagement the file was addressed to
    source: Mapped[str] = mapped_column(String(20))
    inbound_email_id: Mapped[uuid.UUID | None] = _uuid_col()
    external_ref: Mapped[str | None] = mapped_column(String(300))  # drive file id / graph message+attachment id
    filename: Mapped[str] = mapped_column(String(400))
    sha256: Mapped[str] = mapped_column(String(64))
    size_bytes: Mapped[int] = mapped_column(BigInteger, default=0)
    storage_key: Mapped[str | None] = mapped_column(String(300))  # held bytes (encrypted)
    # ingested | duplicate | held_wrong_client | rejected | assigned | discarded
    status: Mapped[str] = mapped_column(String(30))
    reason: Mapped[str | None] = mapped_column(Text)
    detection: Mapped[dict] = mapped_column(JSONB, default=dict)
    document_id: Mapped[uuid.UUID | None] = _uuid_col()
    resolved_by: Mapped[uuid.UUID | None] = _uuid_col()
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = created()


# ---------------------------------------------------------------- F-046 Zoho Books

class ZohoOAuthState(Base):
    __tablename__ = "integ_zoho_oauth_states"
    id: Mapped[uuid.UUID] = pk()
    firm_id: Mapped[uuid.UUID] = firm_fk()
    user_id: Mapped[uuid.UUID] = _uuid_col(False)
    nonce_hash: Mapped[str] = mapped_column(String(64), unique=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    used: Mapped[bool] = mapped_column(Boolean, default=False)


class ZohoConnection(Base):
    __tablename__ = "integ_zoho_connections"
    id: Mapped[uuid.UUID] = pk()
    firm_id: Mapped[uuid.UUID] = firm_fk()
    status: Mapped[str] = mapped_column(String(20), default="active")  # active | revoked | error
    accounts_server: Mapped[str] = mapped_column(String(200))
    api_domain: Mapped[str] = mapped_column(String(200))
    scopes: Mapped[str] = mapped_column(Text)
    access_token_enc: Mapped[str] = mapped_column(Text)
    refresh_token_enc: Mapped[str | None] = mapped_column(Text)
    access_expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    organizations: Mapped[list] = mapped_column(JSONB, default=list)
    connected_by: Mapped[uuid.UUID | None] = _uuid_col()
    consent_id: Mapped[uuid.UUID | None] = _uuid_col()
    created_at: Mapped[datetime] = created()
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class ZohoSyncLog(Base):
    __tablename__ = "integ_zoho_sync_logs"
    id: Mapped[uuid.UUID] = pk()
    firm_id: Mapped[uuid.UUID] = firm_fk()
    engagement_id: Mapped[uuid.UUID] = _uuid_col(False, "engagements.id", index=True)
    connection_id: Mapped[uuid.UUID] = _uuid_col(False)
    organization_id: Mapped[str] = mapped_column(String(40))
    document_id: Mapped[uuid.UUID | None] = _uuid_col()
    status: Mapped[str] = mapped_column(String(20), default="running")  # running | done | failed
    counts: Mapped[dict] = mapped_column(JSONB, default=dict)
    totals: Mapped[dict] = mapped_column(JSONB, default=dict)
    reconciled: Mapped[bool] = mapped_column(Boolean, default=False)
    errors: Mapped[list] = mapped_column(JSONB, default=list)
    params: Mapped[dict] = mapped_column(JSONB, default=dict)
    created_by: Mapped[uuid.UUID | None] = _uuid_col()
    started_at: Mapped[datetime] = created()
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


# ---------------------------------------------------------------- F-048 public API & webhooks

class ApiClient(Base):
    __tablename__ = "integ_api_clients"
    id: Mapped[uuid.UUID] = pk()
    firm_id: Mapped[uuid.UUID] = firm_fk()
    name: Mapped[str] = mapped_column(String(200))
    key_prefix: Mapped[str] = mapped_column(String(16))
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)  # sha256 of the API key; key shown once
    scopes: Mapped[list] = mapped_column(JSONB, default=list)
    rate_limit_per_minute: Mapped[int] = mapped_column(Integer, default=120)
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_by: Mapped[uuid.UUID | None] = _uuid_col()
    created_at: Mapped[datetime] = created()
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class ApiIdempotency(Base):
    __tablename__ = "integ_api_idempotency"
    __table_args__ = (UniqueConstraint("api_client_id", "key"),)
    id: Mapped[uuid.UUID] = pk()
    firm_id: Mapped[uuid.UUID] = firm_fk()
    api_client_id: Mapped[uuid.UUID] = _uuid_col(False, "integ_api_clients.id")
    key: Mapped[str] = mapped_column(String(200))
    method: Mapped[str] = mapped_column(String(10))
    path: Mapped[str] = mapped_column(String(500))
    request_hash: Mapped[str] = mapped_column(String(64))
    status_code: Mapped[int] = mapped_column(Integer)
    response: Mapped[dict] = mapped_column(JSONB)
    created_at: Mapped[datetime] = created()


class WebhookSubscription(Base):
    __tablename__ = "integ_webhook_subscriptions"
    id: Mapped[uuid.UUID] = pk()
    firm_id: Mapped[uuid.UUID] = firm_fk()
    url: Mapped[str] = mapped_column(String(1000))
    events: Mapped[list] = mapped_column(JSONB, default=list)
    secret_enc: Mapped[str] = mapped_column(Text)
    description: Mapped[str | None] = mapped_column(String(300))
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_by: Mapped[uuid.UUID | None] = _uuid_col()
    created_at: Mapped[datetime] = created()


class WebhookDelivery(Base):
    __tablename__ = "integ_webhook_deliveries"
    id: Mapped[uuid.UUID] = pk()
    firm_id: Mapped[uuid.UUID] = firm_fk()
    subscription_id: Mapped[uuid.UUID] = _uuid_col(False, "integ_webhook_subscriptions.id", index=True)
    event_type: Mapped[str] = mapped_column(String(60))
    event_id: Mapped[str] = mapped_column(String(64))
    payload: Mapped[dict] = mapped_column(JSONB)
    status: Mapped[str] = mapped_column(String(20), default="pending")  # pending | retrying | delivered | failed
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    last_status_code: Mapped[int | None] = mapped_column(Integer)
    last_error: Mapped[str | None] = mapped_column(Text)
    attempt_log: Mapped[list] = mapped_column(JSONB, default=list)
    delivered_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = created()


# ---------------------------------------------------------------- F-047 / F-044 export runs

class ExportRun(Base):
    __tablename__ = "integ_export_runs"
    id: Mapped[uuid.UUID] = pk()
    firm_id: Mapped[uuid.UUID] = firm_fk()
    engagement_id: Mapped[uuid.UUID] = _uuid_col(False, "engagements.id", index=True)
    kind: Mapped[str] = mapped_column(String(30))  # itr_json | tax_software_csv | tax_software_xlsx | tally_xml
    mapping_code: Mapped[str] = mapped_column(String(80))
    mapping_version: Mapped[str] = mapped_column(String(80))
    exported_count: Mapped[int] = mapped_column(Integer, default=0)
    rejected_count: Mapped[int] = mapped_column(Integer, default=0)
    rejects: Mapped[list] = mapped_column(JSONB, default=list)
    summary: Mapped[dict] = mapped_column(JSONB, default=dict)
    output_sha256: Mapped[str | None] = mapped_column(String(64))
    created_by: Mapped[uuid.UUID | None] = _uuid_col()
    created_at: Mapped[datetime] = created()


# ---------------------------------------------------------------- token lookups (run as owner at create time)

_LOOKUP_SQL = """
CREATE OR REPLACE FUNCTION {fn}(h text) RETURNS TABLE(firm_id uuid)
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public AS
$$ SELECT t.firm_id FROM {table} t WHERE t.token_hash = h $$;
REVOKE ALL ON FUNCTION {fn}(text) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION {fn}(text) TO taxai_app;
"""

TOKEN_LOOKUPS = {"integ_api_client_lookup": ApiClient, "integ_inbox_lookup": InboxAddress}
for _fn, _model in TOKEN_LOOKUPS.items():
    event.listen(_model.__table__, "after_create", DDL(_LOOKUP_SQL.format(fn=_fn, table=_model.__tablename__)))
