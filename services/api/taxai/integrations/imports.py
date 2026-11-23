"""F-044 Excel/CSV import and export.

Imports are non-destructive: they only ever INSERT Transaction rows linked to the source Document, with
row/column provenance in `extra["import"]`. Existing rows are never overwritten: rows whose `id` already
exists are reported as unchanged/conflict, rows already imported from the same document row are skipped.
Exports carry the transaction ids, so a round-trip re-import maps rows back to the same ids.
"""
import csv
import io
import uuid
from decimal import Decimal

from fastapi import HTTPException
from openpyxl.utils import get_column_letter
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import delete, or_, select
from sqlalchemy.exc import IntegrityError

from taxai import audit
from taxai.deps import Ctx
from taxai.integrations.common import IMPORT_PARSER_VERSION, engagement_txns, iso, sid
from taxai.integrations.models import ImportMapping, ImportRun
from taxai.integrations.money import (
    NUMBER_FORMATS, AmountError, DateError, paise_to_str, parse_amount, parse_date, parse_paise,
)
from taxai.models import Document, Engagement, ReconException, Transaction
from taxai.sandbox import SandboxError, run as sandbox_run
from taxai.storage import store

SOURCE_KINDS = {"bank", "ledger", "ais", "tis", "26as", "form16", "gstr2b", "purchase", "sales", "invoice"}
TEXT_FIELDS = ("description", "counterparty", "reference", "tax_id", "section", "account_code")
MONEY_FIELDS = ("amount", "debit", "credit", "balance", "tax")
PAISE_FIELDS = ("amount_paise", "balance_paise", "tax_paise")
ALL_FIELDS = {"id", "txn_date", "direction", "source_kind", *TEXT_FIELDS, *MONEY_FIELDS, *PAISE_FIELDS}
SUMMARY_WORDS = ("total", "grand total", "closing balance", "opening balance", "sub total", "subtotal")
GUARD_CHARS = ("=", "+", "-", "@", "\t", "\r")


class MappingConfig(BaseModel):
    """Mapping template. `columns` maps a canonical field to a header name (case-insensitive), a list of
    alternative header names, or a column letter prefixed with '$' (e.g. "$C")."""
    source_kind: str = "bank"
    sheet: str | int | None = None
    header_row: int = Field(default=1, ge=1)
    columns: dict[str, str | list[str]]
    date_formats: list[str] = Field(default_factory=lambda: ["%d/%m/%Y", "%d-%m-%Y", "%d-%b-%Y", "%Y-%m-%d", "%d.%m.%Y"])
    number_format: str = "indian"
    amount_mode: str = "signed"  # signed | debit_credit | type_column | paise
    negative_means: str = "dr"
    direction_values: dict[str, list[str]] = Field(default_factory=lambda: {
        "dr": ["dr", "d", "debit", "withdrawal", "w"], "cr": ["cr", "c", "credit", "deposit"]})
    unguard: bool = False  # strip our CSV-injection guard (our own export format)

    @field_validator("columns")
    @classmethod
    def _cols(cls, v):
        unknown = set(v) - ALL_FIELDS
        if unknown:
            raise ValueError(f"unknown canonical fields: {sorted(unknown)}")
        return v

    @field_validator("number_format")
    @classmethod
    def _nf(cls, v):
        if v not in NUMBER_FORMATS:
            raise ValueError(f"number_format must be one of {NUMBER_FORMATS}")
        return v

    @field_validator("amount_mode")
    @classmethod
    def _am(cls, v):
        if v not in ("signed", "debit_credit", "type_column", "paise"):
            raise ValueError("amount_mode must be signed, debit_credit, type_column or paise")
        return v

    @field_validator("source_kind")
    @classmethod
    def _sk(cls, v):
        if v not in SOURCE_KINDS:
            raise ValueError(f"source_kind must be one of {sorted(SOURCE_KINDS)}")
        return v

    def check_complete(self) -> None:
        c = self.columns
        need = {"signed": ["amount"], "debit_credit": ["debit", "credit"], "type_column": ["amount", "direction"],
                "paise": ["amount_paise", "direction"]}[self.amount_mode]
        missing = [f for f in need if f not in c]
        if missing:
            raise ValueError(f"amount_mode {self.amount_mode} needs columns {missing}")


EXPORT_COLUMNS = ["id", "engagement_id", "document_id", "source_kind", "row_index", "txn_date", "description",
                  "direction", "amount", "amount_paise", "balance_paise", "counterparty", "reference", "tax_id",
                  "section", "tax_paise", "account_code", "page_no", "parser_version"]

BUILTIN_MAPPINGS: dict[str, dict] = {
    "builtin:taxai-transactions-v1": {
        "name": "TaxAI transactions export (round-trip)", "version": 1,
        "config": {"source_kind": "ledger", "sheet": "Transactions", "amount_mode": "paise", "unguard": True,
                   "date_formats": ["%Y-%m-%d"], "number_format": "international",
                   "columns": {"id": "id", "source_kind": "source_kind", "txn_date": "txn_date",
                               "description": "description", "direction": "direction",
                               "amount_paise": "amount_paise", "balance_paise": "balance_paise",
                               "counterparty": "counterparty", "reference": "reference", "tax_id": "tax_id",
                               "section": "section", "tax_paise": "tax_paise", "account_code": "account_code"}},
    },
    "builtin:bank-generic-v1": {
        "name": "Bank statement (Date / Narration / Withdrawal / Deposit / Balance)", "version": 1,
        "config": {"source_kind": "bank", "amount_mode": "debit_credit", "number_format": "indian",
                   "columns": {"txn_date": ["date", "txn date", "transaction date", "value date"],
                               "description": ["narration", "description", "particulars", "remarks"],
                               "reference": ["chq/ref no", "chq no", "ref no", "reference", "cheque no"],
                               "debit": ["withdrawal", "withdrawals", "debit", "withdrawal amt", "dr"],
                               "credit": ["deposit", "deposits", "credit", "deposit amt", "cr"],
                               "balance": ["balance", "closing balance"]}},
    },
    "builtin:tally-daybook-csv-v1": {
        "name": "Tally Day Book (ASCII/CSV export: Date, Particulars, Vch Type, Vch No., Debit, Credit)",
        "version": 1,
        "config": {"source_kind": "ledger", "amount_mode": "debit_credit", "number_format": "indian",
                   "date_formats": ["%d-%b-%y", "%d-%b-%Y", "%d/%m/%Y", "%d-%m-%Y"],
                   "columns": {"txn_date": "date", "account_code": "particulars", "description": ["narration", "particulars"],
                               "reference": ["vch no.", "vch no", "voucher no"], "section": ["vch type", "voucher type"],
                               "debit": ["debit", "debit amount"], "credit": ["credit", "credit amount"]}},
    },
}


# ---------------------------------------------------------------- mapping lookup

def mapping_out(m: ImportMapping) -> dict:
    return {"id": str(m.id), "name": m.name, "version": m.version, "config": m.config, "builtin": False,
            "created_at": m.created_at.isoformat()}


def list_mappings(c: Ctx) -> list[dict]:
    out = [{"id": k, "name": v["name"], "version": v["version"], "config": v["config"], "builtin": True}
           for k, v in BUILTIN_MAPPINGS.items()]
    out += [mapping_out(m) for m in c.db.scalars(select(ImportMapping).order_by(ImportMapping.created_at))]
    return out


def resolve_mapping(c: Ctx, mapping_id: str) -> tuple[str, str, MappingConfig]:
    if mapping_id in BUILTIN_MAPPINGS:
        b = BUILTIN_MAPPINGS[mapping_id]
        return mapping_id, str(b["version"]), MappingConfig(**b["config"])
    try:
        m = c.db.get(ImportMapping, uuid.UUID(mapping_id))
    except ValueError:
        m = None
    if not m:
        raise HTTPException(404, "mapping not found")
    return str(m.id), str(m.version), MappingConfig(**m.config)


# ---------------------------------------------------------------- reading files

def read_sheets(doc: Document) -> list[dict]:
    data = store().get(doc.storage_key)
    try:
        if doc.mime.endswith("spreadsheetml.sheet"):
            return sandbox_run("xlsx_read", data)["sheets"]
        if doc.mime in ("text/csv", "text/plain"):
            return sandbox_run("taxai.integrations.tabular:read_csv", data)["sheets"]
    except SandboxError as e:
        raise HTTPException(422, f"could not read file: {e}")
    raise HTTPException(422, f"cannot import {doc.mime}; upload a CSV or XLSX file")


def _pick_sheet(sheets: list[dict], sel) -> dict:
    if sel is None:
        return sheets[0]
    if isinstance(sel, int):
        if sel >= len(sheets):
            raise HTTPException(422, f"sheet index {sel} not found")
        return sheets[sel]
    for s in sheets:
        if s["name"].strip().lower() == str(sel).strip().lower():
            return s
    if len(sheets) == 1:  # CSV has a single unnamed sheet
        return sheets[0]
    raise HTTPException(422, f"sheet '{sel}' not found")


def _letter_to_index(s: str) -> int:
    n = 0
    for ch in s.upper():
        n = n * 26 + (ord(ch) - 64)
    return n - 1


def resolve_columns(cfg: MappingConfig, header: list) -> dict[str, int]:
    norm = [str(h).strip().lower() if h is not None else "" for h in header]
    out, missing = {}, []
    for field, ref in cfg.columns.items():
        refs = ref if isinstance(ref, list) else [ref]
        idx = None
        for r in refs:
            if r.startswith("$"):
                idx = _letter_to_index(r[1:])
                break
            if r.strip().lower() in norm:
                idx = norm.index(r.strip().lower())
                break
        if idx is None:
            missing.append(field)
        else:
            out[field] = idx
    required = {"signed": ["amount"], "debit_credit": ["debit", "credit"], "type_column": ["amount", "direction"],
                "paise": ["amount_paise", "direction"]}[cfg.amount_mode]
    if cfg.amount_mode == "debit_credit" and ("debit" in out or "credit" in out):
        required = []
    hard = [f for f in missing if f in required]
    if hard:
        raise HTTPException(422, f"columns not found in file for {hard}; headers are {header}")
    return out


# ---------------------------------------------------------------- row mapping (pure)

class RowError(ValueError):
    pass


def _cell(row: list, idx: int | None):
    if idx is None or idx >= len(row):
        return None
    v = row[idx]
    if isinstance(v, str):
        v = v.strip()
        if v == "":
            return None
    return v


def _unguard(v, on: bool):
    if on and isinstance(v, str) and len(v) > 1 and v[0] == "'" and v[1] in GUARD_CHARS:
        return v[1:]
    return v


def _direction(cfg: MappingConfig, raw) -> str:
    s = str(raw).strip().lower().rstrip(".")
    for d, values in cfg.direction_values.items():
        if s in [x.lower() for x in values]:
            return d
    raise RowError(f"unknown Dr/Cr value {raw!r}")


def map_row(cfg: MappingConfig, cols: dict[str, int], row: list) -> dict:
    """One source row -> canonical values (raises RowError). Money via Decimal -> integer paise."""
    g = lambda f: _unguard(_cell(row, cols.get(f)), cfg.unguard)  # noqa: E731
    out: dict = {}
    try:
        mode = cfg.amount_mode
        if mode == "paise":
            raw = g("amount_paise")
            if raw is None:
                raise RowError("amount_paise is empty")
            p = parse_paise(raw)
            out["amount_paise"], out["direction"] = abs(p), _direction(cfg, g("direction"))
        elif mode == "debit_credit":
            dr, cr = g("debit"), g("credit")
            dra = parse_amount(dr, cfg.number_format) if dr is not None else None
            cra = parse_amount(cr, cfg.number_format) if cr is not None else None
            dr_p, cr_p = (dra.paise if dra else 0), (cra.paise if cra else 0)
            if dr_p and cr_p:
                raise RowError("both debit and credit are filled")
            if not dr_p and not cr_p:
                raise RowError("no debit or credit amount")
            out["amount_paise"], out["direction"] = (dr_p, "dr") if dr_p else (cr_p, "cr")
        else:
            raw = g("amount")
            if raw is None:
                raise RowError("amount is empty")
            a = parse_amount(raw, cfg.number_format)
            if mode == "type_column":
                d = _direction(cfg, g("direction"))
            elif a.dr_cr:
                d = a.dr_cr
            elif "direction" in cols and g("direction") is not None:
                d = _direction(cfg, g("direction"))
            else:
                other = "cr" if cfg.negative_means == "dr" else "dr"
                d = cfg.negative_means if a.negative else other
            out["amount_paise"], out["direction"] = a.paise, d
        if out["amount_paise"] == 0:
            raise RowError("zero amount")
        out["txn_date"] = parse_date(g("txn_date"), cfg.date_formats) if "txn_date" in cols else None
        for f, target in (("balance", "balance_paise"), ("tax", "tax_paise")):
            v = g(f)
            if v is not None:
                a = parse_amount(v, cfg.number_format)
                sign = -1 if (a.negative or a.dr_cr == "dr" and f == "balance") else 1
                out[target] = sign * a.paise
        for f in ("balance_paise", "tax_paise"):
            v = g(f)
            if v is not None:
                out[f] = parse_paise(v)
    except (AmountError, DateError) as e:
        raise RowError(str(e))
    for f in TEXT_FIELDS:
        v = g(f)
        if v is not None:
            out[f] = str(v)[:2000] if f == "description" else str(v)[:300]
    sk = g("source_kind")
    if sk is not None:
        if str(sk) not in SOURCE_KINDS:
            raise RowError(f"unknown source_kind {sk!r}")
        out["source_kind"] = str(sk)
    rid = g("id")
    if rid is not None:
        try:
            out["id"] = uuid.UUID(str(rid))
        except ValueError:
            raise RowError(f"id {rid!r} is not a UUID")
    return out


def _is_summary(cfg: MappingConfig, cols: dict, row: list) -> bool:
    if "txn_date" in cols and _cell(row, cols["txn_date"]) is not None:
        return False
    texts = [str(v).strip().lower() for v in row if isinstance(v, str) and v.strip()]
    return any(t.startswith(w) for t in texts for w in SUMMARY_WORDS)


COMPARE = ("txn_date", "amount_paise", "direction", "description", "account_code", "reference", "counterparty")


def _diff(t: Transaction, vals: dict) -> dict:
    d = {}
    for f in COMPARE:
        if f in vals and vals[f] != getattr(t, f):
            d[f] = {"existing": iso(getattr(t, f)) if f == "txn_date" else getattr(t, f),
                    "file": iso(vals[f]) if f == "txn_date" else vals[f]}
    return d


# ---------------------------------------------------------------- import service

def run_import(c: Ctx, engagement: Engagement, mapping_id: str, document_id: uuid.UUID) -> ImportRun:
    doc = c.db.get(Document, document_id)
    if not doc or doc.engagement_id != engagement.id:
        raise HTTPException(404, "document not found in this engagement")
    if doc.status in ("rejected", "duplicate"):
        raise HTTPException(409, f"document is {doc.status}; resolve it before importing")
    ref, version, cfg = resolve_mapping(c, mapping_id)
    sheets = read_sheets(doc)
    sheet = _pick_sheet(sheets, cfg.sheet)
    rows = sheet["rows"]
    if len(rows) < cfg.header_row:
        raise HTTPException(422, "file has no header row")
    header = rows[cfg.header_row - 1]
    cols = resolve_columns(cfg, header)
    letters = {f: get_column_letter(i + 1) for f, i in cols.items()}

    run = ImportRun(firm_id=c.firm_id, engagement_id=engagement.id, document_id=doc.id, kind="mapped",
                    mapping_ref=ref, mapping_version=version, created_by=c.user_id)
    c.db.add(run)
    c.db.flush()

    # The person chose a mapping for this file, so the mapped rows replace whatever the generic
    # parsers (stage 60) derived from it on upload; keeping both would double-post every line.
    # Stage 60 leaves documents with integration rows alone from now on.
    generic = c.db.execute(delete(Transaction).where(
        Transaction.document_id == doc.id,
        or_(Transaction.parser_version.is_(None), Transaction.parser_version.notlike("integ-%"))))
    already = {(t.extra or {}).get("import", {}).get("sheet_row") for t in c.db.scalars(
        select(Transaction).where(Transaction.document_id == doc.id, Transaction.parser_version == IMPORT_PARSER_VERSION))}
    s = {"rows_read": 0, "created": 0, "existing_unchanged": 0, "conflicts": 0, "skipped_existing": 0,
         "skipped_blank": 0, "skipped_summary": 0, "errors": 0, "ids_preserved": 0, "ids_reassigned": 0,
         "parsed_dr_paise": 0, "parsed_cr_paise": 0, "created_dr_paise": 0, "created_cr_paise": 0,
         "replaced_parser_rows": generic.rowcount or 0}
    errors, conflicts = [], []
    for n, row in enumerate(rows[cfg.header_row:], start=cfg.header_row + 1):
        if all(v is None or (isinstance(v, str) and not v.strip()) for v in row):
            s["skipped_blank"] += 1
            continue
        s["rows_read"] += 1
        if _is_summary(cfg, cols, row):
            s["skipped_summary"] += 1
            continue
        try:
            vals = map_row(cfg, cols, row)
        except RowError as e:
            s["errors"] += 1
            errors.append({"row": n, "error": str(e)})
            continue
        s[f"parsed_{vals['direction']}_paise"] += vals["amount_paise"]
        sheet_row = f"{sheet['name']}!{n}"
        if sheet_row in already:
            s["skipped_existing"] += 1
            continue
        wanted_id = vals.pop("id", None)
        if wanted_id is not None:
            existing = c.db.get(Transaction, wanted_id)
            if existing is not None and existing.engagement_id == engagement.id:
                d = _diff(existing, vals)
                if d:  # never overwrite: report the difference for a human to apply via PATCH /transactions
                    s["conflicts"] += 1
                    conflicts.append({"row": n, "id": str(wanted_id), "differences": d})
                else:
                    s["existing_unchanged"] += 1
                continue
            if existing is not None:  # same firm, other engagement: keep both, remember the origin
                vals["_original_id"], wanted_id = str(wanted_id), None
        raw = {str(header[i]) if i < len(header) and header[i] is not None else get_column_letter(i + 1):
               (v if isinstance(v, (str, int, float, bool)) or v is None else str(v))
               for i, v in enumerate(row) if v not in (None, "")}
        extra = {"import": {"run_id": str(run.id), "mapping": ref, "mapping_version": version,
                            "sheet": sheet["name"], "row": n, "sheet_row": sheet_row,
                            "cells": {f: f"{letters[f]}{n}" for f in cols}},
                 "raw": raw}
        if "_original_id" in vals:
            extra["original_id"] = vals.pop("_original_id")
        t = Transaction(firm_id=c.firm_id, engagement_id=engagement.id, entity_id=doc.entity_id, document_id=doc.id,
                        source_kind=vals.pop("source_kind", cfg.source_kind), row_index=n,
                        parser_version=IMPORT_PARSER_VERSION, extra=extra, page_no=None, bbox=None, **vals)
        if wanted_id is not None:
            t.id = wanted_id
            try:
                with c.db.begin_nested():
                    c.db.add(t)
                    c.db.flush()
                s["ids_preserved"] += 1
            except IntegrityError:  # id taken outside this firm (invisible under RLS): new id, origin kept
                t = Transaction(**{k: getattr(t, k) for k in (
                    "firm_id", "engagement_id", "entity_id", "document_id", "source_kind", "row_index",
                    "parser_version", "page_no", "bbox", *COMPARE, "balance_paise", "tax_id", "section", "tax_paise")},
                    extra={**extra, "original_id": str(wanted_id)})
                c.db.add(t)
                s["ids_reassigned"] += 1
        else:
            c.db.add(t)
            if "original_id" in extra:
                s["ids_reassigned"] += 1
        s["created"] += 1
        s[f"created_{t.direction}_paise"] += t.amount_paise
    c.db.flush()
    run.summary = s
    run.errors = errors + [{"row": x["row"], "conflict": x} for x in conflicts]
    run.status = "partial" if errors else "done"
    audit.record(c.db, c.firm_id, c.user_id, "import.completed", "import_run", run.id,
                 after={"document_id": str(doc.id), "mapping": ref, "created": s["created"], "errors": s["errors"],
                        "conflicts": s["conflicts"]})
    return run


def run_out(r: ImportRun) -> dict:
    return {"id": str(r.id), "engagement_id": str(r.engagement_id), "document_id": sid(r.document_id), "kind": r.kind,
            "mapping_ref": r.mapping_ref, "mapping_version": r.mapping_version, "status": r.status,
            "summary": r.summary, "errors": r.errors, "created_at": r.created_at.isoformat()}


# ---------------------------------------------------------------- exports

def guard(v):
    """Neutralise spreadsheet formula injection in text cells (undone by `unguard` on re-import)."""
    if isinstance(v, str) and v and v[0] in GUARD_CHARS:
        return "'" + v
    return v


def txn_export_rows(txns: list[Transaction]) -> list[list]:
    return [[str(t.id), str(t.engagement_id), str(t.document_id), t.source_kind, t.row_index, iso(t.txn_date) or "",
             guard(t.description or ""), t.direction, paise_to_str(t.amount_paise), t.amount_paise,
             t.balance_paise if t.balance_paise is not None else "", guard(t.counterparty or ""),
             guard(t.reference or ""), guard(t.tax_id or ""), guard(t.section or ""),
             t.tax_paise if t.tax_paise is not None else "", guard(t.account_code or ""),
             t.page_no if t.page_no is not None else "", t.parser_version] for t in txns]


def to_csv(header: list[str], rows: list[list]) -> bytes:
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\n")
    w.writerow(header)
    w.writerows(rows)
    return buf.getvalue().encode("utf-8-sig")


def transactions_xlsx(engagement: Engagement, txns: list[Transaction]) -> bytes:
    import openpyxl
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Transactions"
    header = EXPORT_COLUMNS + ["signed_rupees"]
    ws.append(header)
    col = {h: get_column_letter(i + 1) for i, h in enumerate(header)}
    for i, r in enumerate(txn_export_rows(txns), start=2):
        r = list(r)
        r[EXPORT_COLUMNS.index("amount")] = Decimal(r[EXPORT_COLUMNS.index("amount")])
        for j, v in enumerate(r, start=1):
            cell = ws.cell(row=i, column=j, value=v)
            if isinstance(v, str):
                cell.data_type = "s"  # never let a value become a formula
        # Intended formula: signed amount in rupees (dr negative), recalculates if a user edits paise.
        ws.cell(row=i, column=len(header),
                value=f'=IF({col["direction"]}{i}="dr",-{col["amount_paise"]}{i},{col["amount_paise"]}{i})/100')
    last = len(txns) + 1
    sm = wb.create_sheet("Summary")
    ap, dc = col["amount_paise"], col["direction"]
    sm.append(["Engagement", engagement.name])
    sm.append(["Financial year", engagement.financial_year])
    sm.append(["Export format", "taxai-transactions-v1 (re-import with mapping builtin:taxai-transactions-v1)"])
    sm.append(["Rows", f"=COUNTA(Transactions!A2:A{max(last, 2)})"])
    sm.append(["Total debit (Rs)", f'=SUMIF(Transactions!{dc}2:{dc}{max(last, 2)},"dr",Transactions!{ap}2:{ap}{max(last, 2)})/100'])
    sm.append(["Total credit (Rs)", f'=SUMIF(Transactions!{dc}2:{dc}{max(last, 2)},"cr",Transactions!{ap}2:{ap}{max(last, 2)})/100'])
    sm.append(["Net (Rs)", "=B6-B5"])
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


EXCEPTION_COLUMNS = ["id", "stable_key", "run_id", "kind", "severity", "status", "amount", "amount_paise",
                     "left_txn_id", "right_txn_id", "disposition", "reason", "assignee_id", "due_date",
                     "resolved_by", "resolved_at", "created_at"]


def exception_rows(db, engagement_id: uuid.UUID) -> list[list]:
    q = select(ReconException).where(ReconException.engagement_id == engagement_id).order_by(ReconException.created_at)
    return [[str(e.id), e.stable_key, str(e.run_id), e.kind, e.severity, e.status, paise_to_str(e.amount_paise),
             e.amount_paise, sid(e.left_txn_id) or "", sid(e.right_txn_id) or "", guard(e.disposition or ""),
             guard(e.reason or ""), sid(e.assignee_id) or "", iso(e.due_date) or "", sid(e.resolved_by) or "",
             iso(e.resolved_at) or "", iso(e.created_at) or ""] for e in db.scalars(q)]


def simple_xlsx(sheet: str, header: list[str], rows: list[list]) -> bytes:
    import openpyxl
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = sheet
    ws.append(header)
    for i, r in enumerate(rows, start=2):
        for j, v in enumerate(r, start=1):
            cell = ws.cell(row=i, column=j, value=v)
            if isinstance(v, str):
                cell.data_type = "s"
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def export_transactions(c: Ctx, engagement: Engagement, fmt: str) -> tuple[bytes, str]:
    txns = engagement_txns(c.db, engagement.id)
    audit.record(c.db, c.firm_id, c.user_id, "export.transactions", "engagement", engagement.id,
                 after={"format": fmt, "rows": len(txns)})
    if fmt == "csv":
        return to_csv(EXPORT_COLUMNS, txn_export_rows(txns)), "text/csv; charset=utf-8"
    return transactions_xlsx(engagement, txns), "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


def export_exceptions(c: Ctx, engagement: Engagement, fmt: str) -> tuple[bytes, str]:
    rows = exception_rows(c.db, engagement.id)
    audit.record(c.db, c.firm_id, c.user_id, "export.exceptions", "engagement", engagement.id,
                 after={"format": fmt, "rows": len(rows)})
    if fmt == "csv":
        return to_csv(EXCEPTION_COLUMNS, rows), "text/csv; charset=utf-8"
    return simple_xlsx("Exceptions", EXCEPTION_COLUMNS, rows), \
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


class MappingIn(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    config: MappingConfig


def create_mapping(c: Ctx, body: MappingIn) -> ImportMapping:
    try:
        body.config.check_complete()
    except ValueError as e:
        raise HTTPException(422, str(e))
    prior = c.db.scalar(select(ImportMapping).where(ImportMapping.name == body.name)
                        .order_by(ImportMapping.version.desc()).limit(1))
    m = ImportMapping(firm_id=c.firm_id, name=body.name, version=(prior.version + 1) if prior else 1,
                      config=body.config.model_dump(), created_by=c.user_id)
    c.db.add(m)
    c.db.flush()
    audit.record(c.db, c.firm_id, c.user_id, "import_mapping.created", "import_mapping", m.id,
                 after={"name": m.name, "version": m.version})
    return m
