#!/bin/sh
# First start of the database only. The app connects as taxai_app: not superuser, not table owner,
# no BYPASSRLS, so row-level security always applies to it (F-049).
set -e
psql -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d "$POSTGRES_DB" <<SQL
CREATE ROLE taxai_app LOGIN PASSWORD '${PG_APP_PASSWORD}' NOSUPERUSER NOBYPASSRLS;
GRANT CONNECT ON DATABASE taxai TO taxai_app;
GRANT USAGE ON SCHEMA public TO taxai_app;
ALTER DEFAULT PRIVILEGES FOR ROLE taxai_owner IN SCHEMA public GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO taxai_app;
ALTER DEFAULT PRIVILEGES FOR ROLE taxai_owner IN SCHEMA public GRANT USAGE, SELECT ON SEQUENCES TO taxai_app;
SQL
