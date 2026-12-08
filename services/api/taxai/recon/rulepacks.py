"""Rule packs: versioned JSON files in packages/rulepacks, loaded into the global RulePack table on demand.

A pack holds per-kind legs (left/right source kinds + engine rules). Packs ship as `draft` and say
"SME approval required" (R-01); approval is recorded in the DB (`status`, `approved_by`), never in code.
"""
import json
import os
import re
from pathlib import Path

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from taxai.models import Engagement, RulePack
from taxai.recon.engine import Rules

KINDS = ("bank_vs_books", "ais_vs_books", "26as_vs_books", "form16_vs_26as", "gstr2b_vs_books",
         "form16_vs_salary_slips", "ais_vs_26as", "tis_vs_ais", "ais_interest_vs_bank", "capital_gains_vs_ais",
         "rent_vs_hra")
SCOPES = {"left_scope": (None, "bank_named_in_books_ledger"), "right_scope": (None, "income_ledgers")}


def packs_dir() -> Path:
    env = os.environ.get("TAXAI_RULEPACKS_DIR")
    if env:
        return Path(env)
    for p in Path(__file__).resolve().parents:
        cand = p / "packages" / "rulepacks"
        if cand.is_dir():
            return cand
    raise RuntimeError("packages/rulepacks not found; set TAXAI_RULEPACKS_DIR")


def _version_key(v: str) -> tuple:
    return tuple(int(x) if x.isdigit() else x for x in re.split(r"[.\-]", v))


def validate(content: dict) -> None:
    for k in ("code", "version", "jurisdiction", "tax_law", "tax_year", "applies_to", "kinds"):
        if k not in content:
            raise ValueError(f"rule pack missing '{k}'")
    for kind, cfg in content["kinds"].items():
        if kind not in KINDS:
            raise ValueError(f"unknown recon kind '{kind}'")
        if not cfg.get("legs"):
            raise ValueError(f"{kind}: no legs")
        for leg in cfg["legs"]:
            if not leg.get("left") or not leg.get("right"):
                raise ValueError(f"{kind}: leg needs left and right source kinds")
            leg_rules(content, leg)  # raises on bad values (e.g. float tolerances)
            for key, allowed in SCOPES.items():
                if leg.get(key) not in allowed:
                    raise ValueError(f"{kind}: unknown {key} {leg[key]!r}")


def leg_rules(content: dict, leg: dict) -> Rules:
    d = {k: v for k, v in leg.items()}
    d.setdefault("severity", content.get("severity") or Rules().severity)
    return Rules.coerce(d)


def read_files() -> list[dict]:
    out = []
    for f in sorted(packs_dir().glob("*.json")):
        content = json.loads(f.read_text(encoding="utf-8"))
        validate(content)
        out.append(content)
    return out


def sync(db: Session) -> list[RulePack]:
    """Upsert every pack file into rule_packs. Drafts may be refreshed in place; an approved/retired version
    is immutable, so changed content for it is refused (bump the version instead)."""
    rows = []
    for content in read_files():
        db.execute(insert(RulePack).values(
            code=content["code"], version=content["version"], jurisdiction=content["jurisdiction"],
            tax_year=content["tax_year"], content=content, status="draft",
        ).on_conflict_do_nothing(index_elements=["code", "version"]))
        rp = db.scalar(select(RulePack).where(RulePack.code == content["code"],
                                              RulePack.version == content["version"]))
        if rp.content != content:
            if rp.status != "draft":
                raise RuntimeError(f"rule pack {rp.code}@{rp.version} is {rp.status}; content changes need a "
                                   f"new version")
            rp.content = content
            rp.tax_year = content["tax_year"]
        rows.append(rp)
    db.flush()
    return rows


def all_packs(db: Session) -> list[RulePack]:
    sync(db)
    return list(db.scalars(select(RulePack).order_by(RulePack.code, RulePack.version)))


def get(db: Session, code: str, version: str | None = None) -> RulePack | None:
    sync(db)
    rows = list(db.scalars(select(RulePack).where(RulePack.code == code)))
    if version:
        rows = [r for r in rows if r.version == version]
    return max(rows, key=lambda r: _version_key(r.version)) if rows else None


def for_engagement(db: Session, eng: Engagement) -> RulePack:
    """Pick the pack for the engagement's jurisdiction + tax law + financial year (highest version;
    a retired pack is never selected)."""
    sync(db)
    rows = [r for r in db.scalars(select(RulePack).where(RulePack.jurisdiction == eng.jurisdiction))
            if r.status != "retired" and r.content.get("tax_law") == eng.tax_law
            and eng.financial_year in r.content.get("applies_to", [])]
    if not rows:
        raise HTTPException(422, f"no rule pack for {eng.jurisdiction} {eng.tax_law} {eng.financial_year}; "
                                 f"reconciliation rules for this year have not been prepared")
    approved = [r for r in rows if r.status == "approved"]
    return max(approved or rows, key=lambda r: _version_key(r.version))


def pack_out(rp: RulePack, full: bool = False) -> dict:
    c = rp.content
    out = {"id": str(rp.id), "code": rp.code, "version": rp.version, "jurisdiction": rp.jurisdiction,
           "tax_year": rp.tax_year, "tax_law": c.get("tax_law"), "applies_to": c.get("applies_to", []),
           "status": rp.status, "approved_by": rp.approved_by,
           "approval_note": (c.get("approval") or {}).get("note"),
           "sme_approval_required": rp.status != "approved",
           "kinds": sorted(c.get("kinds", {}))}
    if full:
        out["content"] = c
    return out
