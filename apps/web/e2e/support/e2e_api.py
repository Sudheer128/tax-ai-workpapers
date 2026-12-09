"""Real TaxAI API for the web E2E tests, on a throwaway Postgres database.

    python e2e_api.py serve --port 8765 --web-origin http://localhost:3765
        drops stale taxai_e2e_* databases, creates a fresh one (owner role, AUTOCOMMIT),
        grants CONNECT to the app role, runs migrations and serves uvicorn in the foreground.
    python e2e_api.py cleanup
        drops every taxai_e2e_* database (WITH FORCE). Called from Playwright's global teardown.
    python e2e_api.py synth --out DIR
        writes the synthetic "demo" pack (python -m taxai.synthetic --pack demo).

Requires the dev stack (docker compose -f infra/docker-compose.yml up -d): Postgres on 5433.
Connection URLs can be overridden with TAXAI_E2E_OWNER_URL / TAXAI_E2E_APP_URL (no database part).
"""
import argparse
import os
import subprocess
import sys
import tempfile
import uuid
from pathlib import Path

API_DIR = Path(__file__).resolve().parents[4] / "services" / "api"
OWNER = os.environ.get("TAXAI_E2E_OWNER_URL", "postgresql+psycopg://taxai_owner:taxai_owner_dev@localhost:5433")
APP = os.environ.get("TAXAI_E2E_APP_URL", "postgresql+psycopg://taxai_app:taxai_app_dev@localhost:5433")
PREFIX = "taxai_e2e_"


def _admin():
    from sqlalchemy import create_engine
    return create_engine(f"{OWNER}/taxai", isolation_level="AUTOCOMMIT")


def cleanup() -> list[str]:
    from sqlalchemy import text
    eng = _admin()
    with eng.connect() as c:
        names = [r[0] for r in c.execute(text("select datname from pg_database where datname like :p"), {"p": PREFIX + "%"})]
        for n in names:
            c.execute(text(f'DROP DATABASE IF EXISTS "{n}" WITH (FORCE)'))
    eng.dispose()
    return names


def serve(port: int, web_origin: str) -> None:
    from sqlalchemy import text
    dropped = cleanup()
    if dropped:
        print(f"[e2e-api] dropped stale databases: {', '.join(dropped)}", flush=True)
    name = f"{PREFIX}{uuid.uuid4().hex[:10]}"
    eng = _admin()
    with eng.connect() as c:
        c.execute(text(f'CREATE DATABASE "{name}"'))
        c.execute(text(f'GRANT CONNECT ON DATABASE "{name}" TO taxai_app'))
    eng.dispose()
    env = {
        "TAXAI_DATABASE_URL": f"{APP}/{name}",
        "TAXAI_OWNER_DATABASE_URL": f"{OWNER}/{name}",
        "TAXAI_JOBS_INLINE": "true",
        "TAXAI_AI_PROVIDER": "offline",
        # The suite enrols MFA; a developer's services/api/.env may switch it off for manual testing.
        "TAXAI_MFA_DISABLED": "false",
        "TAXAI_STORAGE_DIR": tempfile.mkdtemp(prefix="taxai-e2e-store-"),
        "TAXAI_CLAMAV_REQUIRED": os.environ.get("TAXAI_CLAMAV_REQUIRED", "false"),
        "TAXAI_WEB_ORIGIN": web_origin,
    }
    os.environ.update(env)
    os.chdir(API_DIR)
    sys.path.insert(0, str(API_DIR))
    from taxai.migrate import run
    run()
    print(f"[e2e-api] database {name} ready; serving on http://localhost:{port}", flush=True)
    import uvicorn
    try:
        uvicorn.run("taxai.main:app", host="127.0.0.1", port=port, log_level="warning")
    finally:
        try:
            cleanup()
        except Exception as e:  # the process may be killed; global teardown cleans up too
            print(f"[e2e-api] cleanup failed: {e}", flush=True)


def synth(out: str) -> None:
    subprocess.run([sys.executable, "-m", "taxai.synthetic", "--pack", "demo", "--out", out], cwd=API_DIR, check=True)


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    sub = p.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("serve")
    s.add_argument("--port", type=int, default=8765)
    s.add_argument("--web-origin", default="http://localhost:3765")
    sub.add_parser("cleanup")
    g = sub.add_parser("synth")
    g.add_argument("--out", required=True)
    a = p.parse_args()
    if a.cmd == "serve":
        serve(a.port, a.web_origin)
    elif a.cmd == "cleanup":
        print("[e2e-api] dropped:", ", ".join(cleanup()) or "nothing")
    else:
        synth(a.out)
