"""Template catalogue: built-ins (packages/templates/*.json), firm-private templates and the marketplace."""
from __future__ import annotations

import hashlib
import json
import os
import uuid
from functools import lru_cache
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from taxai.workpapers.inputs import canonical


class TemplateNotFound(Exception):
    pass


def templates_dir() -> Path:
    env = os.environ.get("TAXAI_TEMPLATES_DIR")
    if env:
        return Path(env)
    return Path(__file__).resolve().parents[4] / "packages" / "templates"


@lru_cache
def builtins() -> dict[str, dict]:
    out = {}
    for p in sorted(templates_dir().glob("*.json")):
        tpl = json.loads(p.read_text(encoding="utf-8"))
        out[tpl["code"]] = tpl
    return out


def dsl_hash(tpl: dict) -> str:
    return hashlib.sha256(canonical(tpl).encode()).hexdigest()


def version_key(v: str) -> tuple[int, ...]:
    return tuple(int(x) for x in v.split("."))


def summary(tpl: dict, source: str, status: str, reviewed: bool, **extra) -> dict:
    return {"code": tpl["code"], "version": tpl["version"], "name": tpl["name"],
            "description": tpl.get("description"), "engagement_types": tpl.get("engagement_types") or [],
            "sheets": [s["name"] for s in tpl["sheets"]], "source": source, "status": status,
            "reviewed": reviewed, "dsl_hash": dsl_hash(tpl), **extra}


def catalogue(db: Session, firm_id: uuid.UUID) -> list[dict]:
    from taxai.workpapers.models import FirmTemplate, MarketplaceTemplate
    out = [summary(t, "builtin", "published", True, review="built-in, curated by TaxAI") for t in builtins().values()]
    latest: dict[str, MarketplaceTemplate] = {}
    for m in db.scalars(select(MarketplaceTemplate).where(MarketplaceTemplate.status == "published")):
        if m.code not in latest or version_key(m.version) > version_key(latest[m.code].version):
            latest[m.code] = m
    for m in latest.values():
        out.append(summary(m.dsl, "marketplace", "published", True, id=str(m.id),
                           reviewed_at=m.reviewed_at.isoformat() if m.reviewed_at else None))
    flatest: dict[str, FirmTemplate] = {}
    for f in db.scalars(select(FirmTemplate).where(FirmTemplate.firm_id == firm_id)):
        if f.code not in flatest or version_key(f.version) > version_key(flatest[f.code].version):
            flatest[f.code] = f
    for f in flatest.values():
        out.append(summary(f.dsl, "firm", "private", False, id=str(f.id), origin=f.origin))
    return out


def resolve(db: Session, firm_id: uuid.UUID, code: str, version: str | None = None) -> tuple[dict, str]:
    """-> (template, source). Order: built-in, firm-private, published marketplace."""
    from taxai.workpapers.models import FirmTemplate, MarketplaceTemplate
    b = builtins().get(code)
    if b and (version is None or b["version"] == version):
        return b, "builtin"
    cands = [(f.version, f.dsl, "firm") for f in db.scalars(
        select(FirmTemplate).where(FirmTemplate.firm_id == firm_id, FirmTemplate.code == code))]
    if not cands:
        cands = [(m.version, m.dsl, "marketplace") for m in db.scalars(
            select(MarketplaceTemplate).where(MarketplaceTemplate.code == code, MarketplaceTemplate.status == "published"))]
    if version:
        cands = [c for c in cands if c[0] == version]
    if not cands:
        raise TemplateNotFound(code)
    v, dsl, src = max(cands, key=lambda c: version_key(c[0]))
    return dsl, src
