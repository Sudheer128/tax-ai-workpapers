"""Test harness: a throwaway Postgres database per test session (safe for parallel runs).

Requires the dev stack: `docker compose -f infra/docker-compose.yml up -d`.
"""
import os
import sys
import tempfile
import uuid
from pathlib import Path

import pytest
from sqlalchemy import create_engine, text

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

OWNER = "postgresql+psycopg://taxai_owner:taxai_owner_dev@localhost:5433"
APP = "postgresql+psycopg://taxai_app:taxai_app_dev@localhost:5433"


@pytest.fixture(scope="session", autouse=True)
def test_database():
    name = f"taxai_t_{uuid.uuid4().hex[:10]}"
    admin = create_engine(f"{OWNER}/taxai", isolation_level="AUTOCOMMIT")
    with admin.connect() as c:
        c.execute(text(f'CREATE DATABASE "{name}"'))
        c.execute(text(f'GRANT CONNECT ON DATABASE "{name}" TO taxai_app'))
    tmp = tempfile.mkdtemp(prefix="taxai-store-")
    os.environ.update({
        "TAXAI_DATABASE_URL": f"{APP}/{name}",
        "TAXAI_OWNER_DATABASE_URL": f"{OWNER}/{name}",
        "TAXAI_JOBS_INLINE": "true",
        "TAXAI_STORAGE_DIR": tmp,
        "TAXAI_AI_PROVIDER": "offline",
        "TAXAI_CLAMAV_REQUIRED": "false",
        "TAXAI_MFA_DISABLED": "false",  # a local .env may switch MFA off for manual testing
        "TAXAI_ANTHROPIC_API_KEY": "",  # never use real keys from a local .env in tests
        "TAXAI_MISTRAL_API_KEY": "",
        "TAXAI_GEMINI_API_KEY": "",
    })
    from taxai import db, storage
    from taxai.config import get_settings
    get_settings.cache_clear()
    db.reset_engine()
    storage._store = None
    from taxai.migrate import run
    run()
    yield name
    db.reset_engine()
    with admin.connect() as c:
        c.execute(text(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))
    admin.dispose()


@pytest.fixture(scope="session")
def app(test_database):
    from taxai.main import create_app
    return create_app()


@pytest.fixture
def client(app):
    from fastapi.testclient import TestClient
    return TestClient(app)
