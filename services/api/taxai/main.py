"""API application. Feature routers are discovered automatically (taxai/**/api.py)."""
import logging

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware

from taxai.config import get_settings
from taxai.registry import routers

log = logging.getLogger("taxai")


def create_app() -> FastAPI:
    s = get_settings()
    app = FastAPI(title="TaxAI Workpapers API", version="1.0.0", docs_url="/docs", openapi_url="/openapi.json")
    app.add_middleware(
        CORSMiddleware,
        allow_origins=[s.web_origin, "http://localhost:8081", "http://localhost:19006"],
        allow_credentials=True, allow_methods=["*"], allow_headers=["*"],
    )

    @app.middleware("http")
    async def security_headers(request: Request, call_next):
        resp = await call_next(request)
        resp.headers["X-Content-Type-Options"] = "nosniff"
        resp.headers["X-Frame-Options"] = "DENY"
        resp.headers["Referrer-Policy"] = "no-referrer"
        resp.headers["Cache-Control"] = resp.headers.get("Cache-Control", "no-store")
        return resp

    for r in routers():
        app.include_router(r, prefix="/v1")

    @app.get("/health")
    def health():
        return {"ok": True}

    return app


app = create_app()
