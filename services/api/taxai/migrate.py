"""Schema bootstrap, run as the owner role.

Creates tables, grants the app role DML, and installs row-level security.
Dev data is synthetic, so schema changes to existing tables are applied by
`python -m taxai.migrate --reset`. An Alembic baseline is generated from these
models before the first production deploy (see docs/DECISIONS.md).
"""
import sys

from sqlalchemy import create_engine, text

from taxai.config import get_settings
from taxai.models import Base, tenant_tables

RLS_SQL = """
ALTER TABLE {t} ENABLE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS tenant_isolation ON {t};
CREATE POLICY tenant_isolation ON {t}
  USING (firm_id = nullif(current_setting('app.firm_id', true), '')::uuid)
  WITH CHECK (firm_id = nullif(current_setting('app.firm_id', true), '')::uuid);
"""

# A user may list their own memberships across firms (firm picker at login).
MEMBERSHIP_SQL = """
DROP POLICY IF EXISTS own_memberships ON memberships;
CREATE POLICY own_memberships ON memberships FOR SELECT
  USING (user_id = nullif(current_setting('app.user_id', true), '')::uuid);
"""

FIRMS_SQL = """
ALTER TABLE firms ENABLE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS firm_self ON firms;
CREATE POLICY firm_self ON firms
  USING (id = nullif(current_setting('app.firm_id', true), '')::uuid
         OR id IN (SELECT firm_id FROM memberships
                   WHERE user_id = nullif(current_setting('app.user_id', true), '')::uuid));
DROP POLICY IF EXISTS firm_insert ON firms;
CREATE POLICY firm_insert ON firms FOR INSERT WITH CHECK (true);
"""


# Narrow cross-tenant lookups by unguessable token hash. Each returns only the firm id;
# all further reads happen under that firm's RLS context.
TOKEN_LOOKUPS = {
    "invitation_lookup": "invitations",
    "share_link_lookup": "share_links",
}
LOOKUP_SQL = """
CREATE OR REPLACE FUNCTION {fn}(h text) RETURNS TABLE(firm_id uuid)
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public AS
$$ SELECT t.firm_id FROM {table} t WHERE t.token_hash = h $$;
REVOKE ALL ON FUNCTION {fn}(text) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION {fn}(text) TO taxai_app;
"""


def run(url: str | None = None, reset: bool = False) -> None:
    s = get_settings()
    eng = create_engine(url or s.owner_database_url, future=True)
    with eng.begin() as c:
        if reset:
            c.execute(text("DROP SCHEMA public CASCADE; CREATE SCHEMA public;"))
            c.execute(text("GRANT USAGE ON SCHEMA public TO taxai_app"))
    tables = tenant_tables()  # imports every feature module's models first
    Base.metadata.create_all(eng)
    with eng.begin() as c:
        c.execute(text("GRANT USAGE ON SCHEMA public TO taxai_app"))
        c.execute(text("GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO taxai_app"))
        c.execute(text("GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO taxai_app"))
        for t in tables:
            c.execute(text(RLS_SQL.format(t=t)))
        c.execute(text(MEMBERSHIP_SQL))
        c.execute(text(FIRMS_SQL))
        for fn, table in TOKEN_LOOKUPS.items():
            c.execute(text(LOOKUP_SQL.format(fn=fn, table=table)))
        # Audit log is append-only for the application (F-040).
        c.execute(text("REVOKE UPDATE, DELETE ON audit_events FROM taxai_app"))
    eng.dispose()


if __name__ == "__main__":
    run(reset="--reset" in sys.argv)
    print("schema ready")
