-- The app connects as taxai_app: not superuser, not table owner, no BYPASSRLS,
-- so row-level security policies always apply to it (F-049).
CREATE ROLE taxai_app LOGIN PASSWORD 'taxai_app_dev' NOSUPERUSER NOBYPASSRLS;
GRANT CONNECT ON DATABASE taxai TO taxai_app;
GRANT USAGE ON SCHEMA public TO taxai_app;
ALTER DEFAULT PRIVILEGES FOR ROLE taxai_owner IN SCHEMA public
  GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO taxai_app;
ALTER DEFAULT PRIVILEGES FOR ROLE taxai_owner IN SCHEMA public
  GRANT USAGE, SELECT ON SEQUENCES TO taxai_app;

CREATE DATABASE taxai_test OWNER taxai_owner;
