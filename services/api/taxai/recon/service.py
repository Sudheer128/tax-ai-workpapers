"""Reconciliation runs and the exceptions workflow (F-019..F-022, F-024, F-028).

run_reconciliation(db, firm_id, engagement_id, kind, actor_id) -> ReconRun

- Loads non-superseded transactions for the kind's legs (rows from duplicate/rejected documents are skipped).
- Refuses (409, with the list of what is missing) a kind that is not ready: `readiness()` says which kinds have
  rows on both sides of every required leg, so a run never turns "no counterpart document" into exceptions.
- Runs the pure engine per leg with the rule pack chosen by the engagement's tax law + financial year.
- Stores ReconRun + Match rows; upserts ReconException rows by `stable_key`, so an exception that persists
  across reruns keeps its id, status, disposition, assignee and due date (T-004). Exceptions that no longer
  occur become `obsolete` (their prior status is kept in the detail row and restored if they reappear).
"""
import hashlib
import json
import re
import uuid
from datetime import datetime, timezone

from fastapi import HTTPException
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from taxai import audit
from taxai.hooks import fire
from taxai.models import Document, Engagement, ExtractedField, Match, ReconException, ReconRun, Transaction
from taxai.recon import engine, rulepacks
from taxai.recon.models import ReconDetail

SKIP_DOC_STATUSES = ("duplicate", "rejected")
OPEN_STATUSES = ("open",)


def txn_row(t: Transaction, period_field: str = "tax_period", amount_field: str | None = None,
            counterparty: str | None = None) -> dict:
    """Engine row for a transaction. `amount_field` compares a value kept in `extra` (e.g. a salary slip's
    `hra_paise`) instead of the row amount; `counterparty` overrides the parsed one (e.g. the statement's bank)."""
    extra = t.extra or {}
    return {
        "id": str(t.id), "date": t.txn_date,
        "amount_paise": extra.get(amount_field) if amount_field else t.amount_paise,
        "direction": t.direction, "reference": t.reference, "description": t.description or "",
        "counterparty": counterparty or t.counterparty,
        "tax_id": t.tax_id, "section": t.section, "tax_paise": t.tax_paise,
        "period": extra.get(period_field) or extra.get("period"),
        "evidence": {"document_id": str(t.document_id), "page_no": t.page_no, "bbox": t.bbox,
                     "row_index": t.row_index, "source_kind": t.source_kind, "parser_version": t.parser_version},
    }


def load_transactions(db: Session, engagement_id: uuid.UUID, source_kinds: list[str]) -> list[Transaction]:
    q = (select(Transaction).join(Document, Document.id == Transaction.document_id)
         .where(Transaction.engagement_id == engagement_id, Transaction.source_kind.in_(source_kinds),
                Transaction.superseded.is_(False), Document.status.not_in(SKIP_DOC_STATUSES))
         .order_by(Transaction.document_id, Transaction.row_index))
    return list(db.scalars(q))


def _norm_name(s: str | None) -> str:
    return "".join(ch for ch in (s or "").upper() if ch.isalnum())


def scope_bank_to_books(db: Session, left: list[Transaction], right: list[Transaction]) -> tuple[list, list[str]]:
    """Rule `left_scope: bank_named_in_books_ledger` (bank_vs_books). The books here are a bank-account ledger;
    when the engagement also holds statements of other accounts (e.g. a savings account with no books), all
    their rows would surface as "missing in books". Keep only statements whose printed bank name appears in the
    name of a books ledger ("Kaveri Synthetic Bank Ltd - Current A/c"). If no statement can be tied to a
    ledger that way (names not extracted, or no match at all), every statement is kept: never silently drop
    rows we cannot place. Returns (kept rows, ids of statements left out)."""
    banks = _doc_field(db, {t.document_id for t in left}, "bank_name")
    ledgers = [_norm_name(v) for v in _doc_field(db, {t.document_id for t in right}, "ledger_name").values()]
    tied = {d for d, b in banks.items() if _norm_name(b) and any(_norm_name(b) in lg for lg in ledgers)}
    if not tied:
        return left, []
    out = sorted({str(t.document_id) for t in left if t.document_id not in tied})
    return [t for t in left if t.document_id in tied], out


# A books ledger that is a bank / cash account, not an income or receipts ledger ("HDFC Bank", "SBI Current A/c",
# "Kaveri Synthetic Bank Ltd - Current A/c", "Cash in hand"). Matching these against AIS / 26AS only produces noise.
BANK_LEDGER_RE = re.compile(r"(?:current|savings?|sb|od|cc|bank)\s*a/?c\b|\bbank(?:\s+(?:ltd|limited))?\s*$|"
                            r"\boverdraft\b|\bcash[\s-]*credit\b|\bcash\s+(?:in\s+hand|book)\b|^\s*cash\s*$", re.I)


def _doc_field(db: Session, doc_ids, key: str) -> dict:
    """document_id -> value_text of an extracted (not rejected) field, e.g. bank_name / ledger_name."""
    ids = list(doc_ids)
    if not ids:
        return {}
    return {f.document_id: f.value_text for f in db.scalars(select(ExtractedField).where(
        ExtractedField.document_id.in_(ids), ExtractedField.field_key == key,
        ExtractedField.status != "rejected")) if f.value_text}


def bank_ledger_docs(db: Session, engagement_id: uuid.UUID, ledger_doc_ids, cache: dict | None = None) -> set:
    """Ledger documents that are a bank / cash account: the printed ledger name looks like one, or names the bank
    of an uploaded statement. A ledger without a readable name counts as an income ledger (never silently
    dropped); the reviewer sees its rows in the run."""
    names = _doc_field(db, ledger_doc_ids, "ledger_name")
    if not names:
        return set()
    bank_docs = {t.document_id for t in _load(db, engagement_id, ("bank",), cache)}
    banks = [n for n in (_norm_name(v) for v in _doc_field(db, bank_docs, "bank_name").values()) if n]
    return {d for d, n in names.items() if BANK_LEDGER_RE.search(n) or any(b in _norm_name(n) for b in banks)}


def _load(db: Session, engagement_id: uuid.UUID, kinds, cache: dict | None) -> list[Transaction]:
    key = tuple(sorted(kinds))
    if cache is None:
        return load_transactions(db, engagement_id, list(key))
    if key not in cache:
        cache[key] = load_transactions(db, engagement_id, list(key))
    return cache[key]


def leg_rows(db: Session, engagement_id: uuid.UUID, leg: dict, cache: dict | None = None) -> tuple[list, list, list]:
    """Engine rows (left, right) for one leg after its scopes, plus ids of statements scoped out. Rows whose
    compared value is absent (a slip without an HRA line for `right_amount_field: hra_paise`) are left out."""
    left, right = _load(db, engagement_id, leg["left"], cache), _load(db, engagement_id, leg["right"], cache)
    scoped_out: list[str] = []
    if leg.get("left_scope") == "bank_named_in_books_ledger":
        left, scoped_out = scope_bank_to_books(db, left, right)
    if leg.get("right_scope") == "income_ledgers":
        banks = bank_ledger_docs(db, engagement_id, {t.document_id for t in right if t.source_kind == "ledger"}, cache)
        right = [t for t in right if t.document_id not in banks]

    def rows(txns, side):
        amount, cp_key = leg.get(f"{side}_amount_field"), leg.get(f"{side}_counterparty_field")
        cps = _doc_field(db, {t.document_id for t in txns}, cp_key) if cp_key else {}
        out = [txn_row(t, amount_field=amount, counterparty=cps.get(t.document_id)) for t in txns]
        return [r for r in out if r["amount_paise"] is not None]
    return rows(left, "left"), rows(right, "right"), scoped_out


# ---------------------------------------------------------------- readiness (which kinds can run now)

LABELS = {"bank_vs_books": "Bank statement vs books", "ais_vs_books": "AIS / TIS vs books",
          "26as_vs_books": "Form 26AS vs books", "form16_vs_26as": "Form 16 vs Form 26AS",
          "gstr2b_vs_books": "GSTR-2B vs purchase register", "form16_vs_salary_slips": "Form 16 vs salary slips",
          "ais_vs_26as": "AIS vs Form 26AS", "tis_vs_ais": "TIS vs AIS", "ais_interest_vs_bank": "AIS interest vs bank",
          "capital_gains_vs_ais": "Capital gains vs AIS", "rent_vs_hra": "Rent receipts vs HRA"}
SOURCE_LABELS = {"bank": "bank statement", "ledger": "books (ledger)", "ais": "AIS", "tis": "TIS",
                 "26as": "Form 26AS / Form 168", "form16": "Form 16", "gstr2b": "GSTR-2B",
                 "purchase": "purchase register", "sales": "sales register", "invoice": "invoices",
                 "salary_slip": "salary slips", "rent_receipt": "rent receipts",
                 "capital_gains": "capital gains statement"}
INCOME_LEDGER = "income / receipts ledger (books other than the bank account)"


def _need(leg: dict, side: str, have_rows: bool) -> str:
    if side == "right" and leg.get("right_scope") == "income_ledgers":
        return INCOME_LEDGER
    names = " or ".join(SOURCE_LABELS.get(k, k) for k in leg[side])
    if not have_rows:
        return names
    # the document is there but none of its rows qualify (filters) -> say which rows are needed
    return f"{leg.get(f'{side}_label') or names} (no qualifying rows in the {names})"


def readiness(db: Session, eng: Engagement, kinds: tuple = rulepacks.KINDS, cache: dict | None = None) -> list[dict]:
    """Per kind: can it run on the documents held now? Ready = every required leg has rows on both sides after
    the leg's scopes and filters (an optional leg is skipped when its left side is empty). `missing` names what
    to upload; `sources_found` counts usable rows per source kind (and bank / income ledgers for "vs books")."""
    try:
        pack = rulepacks.for_engagement(db, eng)
    except HTTPException as e:
        return [{"kind": k, "label": LABELS[k], "ready": False, "missing": [str(e.detail)], "sources_found": {}}
                for k in kinds]
    cache = {} if cache is None else cache
    out = []
    for kind in kinds:
        cfg = pack.content["kinds"].get(kind)
        if cfg is None:
            out.append({"kind": kind, "label": LABELS[kind], "ready": False,
                        "missing": [f"rules for this kind in {pack.code}@{pack.version}"], "sources_found": {}})
            continue
        missing: list[str] = []
        found: dict[str, int] = {}
        for leg in cfg["legs"]:
            rules = rulepacks.leg_rules(pack.content, leg)
            for k in (*leg["left"], *leg["right"]):
                found.setdefault(k, len(_load(db, eng.id, (k,), cache)))
            left, right, _ = leg_rows(db, eng.id, leg, cache)
            n = {"left": engine.count_rows(left, "L", rules), "right": engine.count_rows(right, "R", rules)}
            if leg.get("right_scope") == "income_ledgers":
                ledgers = {t.document_id for t in _load(db, eng.id, ("ledger",), cache)}
                banks = bank_ledger_docs(db, eng.id, ledgers, cache)
                found["bank_ledgers"], found["income_ledgers"] = len(banks), len(ledgers - banks)
            if leg.get("optional") and not n["left"]:
                continue
            for side in ("left", "right"):
                if not n[side]:
                    need = _need(leg, side, any(found.get(k) for k in leg[side]))
                    if need not in missing:
                        missing.append(need)
        out.append({"kind": kind, "label": LABELS[kind], "ready": not missing, "missing": missing,
                    "sources_found": found})
    return out


def _exceptions_for_kind(db: Session, engagement_id: uuid.UUID, kind: str) -> list[ReconException]:
    return list(db.scalars(
        select(ReconException).join(ReconRun, ReconRun.id == ReconException.run_id)
        .where(ReconException.engagement_id == engagement_id, ReconRun.kind == kind)
        .order_by(ReconException.created_at)))


def _detail(db: Session, ref_type: str, ref_id: uuid.UUID) -> ReconDetail | None:
    return db.scalar(select(ReconDetail).where(ReconDetail.ref_type == ref_type, ReconDetail.ref_id == ref_id))


def run_reconciliation(db: Session, firm_id: uuid.UUID, engagement_id: uuid.UUID, kind: str,
                       actor_id: uuid.UUID | None) -> ReconRun:
    if kind not in rulepacks.KINDS:
        raise HTTPException(422, f"kind must be one of {', '.join(rulepacks.KINDS)}")
    eng = db.get(Engagement, engagement_id)
    if eng is None or eng.firm_id != firm_id:
        raise HTTPException(404, "engagement not found")
    # One run at a time per engagement+kind, so concurrent reruns cannot duplicate exceptions.
    db.execute(text("select pg_advisory_xact_lock(hashtext(:k))"), {"k": f"recon:{engagement_id}:{kind}"})
    pack = rulepacks.for_engagement(db, eng)
    cfg = pack.content["kinds"].get(kind)
    if cfg is None:
        raise HTTPException(422, f"rule pack {pack.code}@{pack.version} has no rules for '{kind}'")
    cache: dict = {}  # rows loaded once for the readiness check and the legs
    (ready,) = readiness(db, eng, (kind,), cache)
    if not ready["ready"]:  # nothing to compare against: refuse rather than raise one exception per row
        raise HTTPException(409, {"message": f"{ready['label']} cannot run yet; needs: {'; '.join(ready['missing'])}",
                                  "kind": kind, "missing": ready["missing"], "sources_found": ready["sources_found"]})

    leg_results = []
    for leg in cfg["legs"]:
        rules = rulepacks.leg_rules(pack.content, leg)
        left, right, scoped_out = leg_rows(db, engagement_id, leg, cache)
        if leg.get("optional") and not engine.count_rows(left, "L", rules):
            continue
        res = engine.match(left, right, rules)
        res.rules["scoped_out_documents"] = scoped_out
        leg_results.append((leg, res))

    input_hash = hashlib.sha256(json.dumps(
        {"pack": f"{pack.code}@{pack.version}", "kind": kind, "engine": engine.ENGINE_VERSION,
         "legs": [[leg["name"], r.input_hash] for leg, r in leg_results]}, sort_keys=True).encode()).hexdigest()
    run = ReconRun(firm_id=firm_id, engagement_id=engagement_id, kind=kind, rule_pack=f"{pack.code}@{pack.version}",
                   engine_version=engine.ENGINE_VERSION, input_hash=input_hash, created_by=actor_id,
                   params={"rule_pack_code": pack.code, "rule_pack_version": pack.version,
                           "rule_pack_status": pack.status, "tax_law": eng.tax_law,
                           "financial_year": eng.financial_year,
                           "legs": [{"name": leg["name"], "left": leg["left"], "right": leg["right"],
                                     "rules": r.rules} for leg, r in leg_results]})
    db.add(run)
    db.flush()

    for leg, res in leg_results:
        for m in res.matches:
            row = Match(firm_id=firm_id, run_id=run.id, left_txn_id=uuid.UUID(m.left_id),
                        right_txn_id=uuid.UUID(m.right_id), match_type=m.match_type, diff_paise=m.diff_paise,
                        date_diff_days=m.date_diff_days)
            db.add(row)
            db.flush()
            db.add(ReconDetail(firm_id=firm_id, run_id=run.id, ref_type="match", ref_id=row.id, leg=leg["name"],
                               explanation=m.explanation,
                               data={"tax_diff_paise": m.tax_diff_paise, "left_members": m.left_members,
                                     "right_members": m.right_members}))

    existing: dict[str, ReconException] = {}
    for e in _exceptions_for_kind(db, engagement_id, kind):
        existing[e.stable_key] = e  # later rows win (ordered by created_at)
    seen: set[str] = set()
    for leg, res in leg_results:
        for x in res.exceptions:
            seen.add(x.stable_key)
            exc = existing.get(x.stable_key)
            fields = dict(run_id=run.id, kind=x.kind, severity=x.severity, amount_paise=x.amount_paise,
                          left_txn_id=uuid.UUID(x.left_id) if x.left_id else None,
                          right_txn_id=uuid.UUID(x.right_id) if x.right_id else None, candidates=x.candidates)
            if exc is None:
                exc = ReconException(firm_id=firm_id, engagement_id=engagement_id, stable_key=x.stable_key,
                                     status="open", **fields)
                db.add(exc)
                db.flush()
                det = ReconDetail(firm_id=firm_id, ref_type="exception", ref_id=exc.id, data={})
                db.add(det)
            else:
                for k, v in fields.items():
                    setattr(exc, k, v)
                det = _detail(db, "exception", exc.id) or ReconDetail(firm_id=firm_id, ref_type="exception",
                                                                      ref_id=exc.id, data={})
                if det.id is None:
                    db.add(det)
                if exc.status == "obsolete":
                    exc.status = (det.data or {}).get("status_before_obsolete", "open")
                    audit.record(db, firm_id, actor_id, "exception.reappeared", "exception", exc.id,
                                 before={"status": "obsolete"}, after={"status": exc.status}, run_id=run.id)
            keep = {k: v for k, v in (det.data or {}).items() if k in ("manual_match_id",)}
            det.run_id, det.leg, det.explanation = run.id, leg["name"], x.explanation
            det.data = {**x.details, **keep}
            if keep.get("manual_match_id"):  # a reviewer's manual match follows its exception into the new run
                mm = db.get(Match, uuid.UUID(keep["manual_match_id"]))
                if mm is not None:
                    mm.run_id = run.id
                    md = _detail(db, "match", mm.id)
                    if md is not None:
                        md.run_id = run.id
    for key, exc in existing.items():
        if key not in seen and exc.status != "obsolete":
            det = _detail(db, "exception", exc.id)
            if det is not None:
                det.data = {**(det.data or {}), "status_before_obsolete": exc.status}
            audit.record(db, firm_id, actor_id, "exception.obsoleted", "exception", exc.id,
                         before={"status": exc.status}, after={"status": "obsolete"}, run_id=run.id)
            exc.status = "obsolete"
    db.flush()

    run.summary = _summary(db, run, pack, leg_results)
    audit.record(db, firm_id, actor_id, "recon.run", "recon_run", run.id,
                 after={"kind": kind, "rule_pack": run.rule_pack, "engine_version": run.engine_version,
                        "input_hash": input_hash, "matched": run.summary["matched"],
                        "exceptions": run.summary["exceptions"]})
    fire("recon_completed", db, run)
    return run


def _summary(db: Session, run: ReconRun, pack, leg_results) -> dict:
    statuses = {"open": 0, "resolved": 0, "waived": 0}
    for e in db.scalars(select(ReconException).where(ReconException.run_id == run.id)):
        statuses[e.status] = statuses.get(e.status, 0) + 1
    by_kind: dict[str, dict] = {}
    totals = {"left_paise": 0, "right_paise": 0, "matched_left_paise": 0, "matched_right_paise": 0,
              "unmatched_left_paise": 0, "unmatched_right_paise": 0, "difference_paise": 0,
              "exception_amount_paise": 0}
    legs = {}
    for leg, res in leg_results:
        s = res.summary
        legs[leg["name"]] = {**s, "left_label": res.rules["left_label"], "right_label": res.rules["right_label"],
                             "input_hash": res.input_hash}
        for k, v in s["exceptions_by_kind"].items():
            d = by_kind.setdefault(k, {"count": 0, "amount_paise": 0})
            d["count"] += v["count"]
            d["amount_paise"] += v["amount_paise"]
        totals["left_paise"] += s["left"]["total_paise"]
        totals["right_paise"] += s["right"]["total_paise"]
        totals["matched_left_paise"] += s["left"]["matched_paise"]
        totals["matched_right_paise"] += s["right"]["matched_paise"]
        totals["unmatched_left_paise"] += s["left"]["unmatched_paise"]
        totals["unmatched_right_paise"] += s["right"]["unmatched_paise"]
        totals["difference_paise"] += s["difference_paise"]
        totals["exception_amount_paise"] += s["exception_amount_paise"]
    manual = len(list(db.scalars(select(Match.id).where(Match.run_id == run.id, Match.match_type == "manual"))))
    return {
        "matched": sum(r.summary["matched"] for _, r in leg_results),
        "matched_manual": manual,
        "matched_exact": sum(r.summary["matched_exact"] for _, r in leg_results),
        "matched_tolerance": sum(r.summary["matched_tolerance"] for _, r in leg_results),
        "exceptions": sum(r.summary["exceptions"] for _, r in leg_results),
        "exceptions_open": statuses.get("open", 0), "exceptions_resolved": statuses.get("resolved", 0),
        "exceptions_waived": statuses.get("waived", 0),
        "exceptions_by_kind": dict(sorted(by_kind.items())),
        "totals": totals, "legs": legs,
        "rule_pack_status": pack.status,
        "sme_approval_required": pack.status != "approved",
        "approval_note": (pack.content.get("approval") or {}).get("note"),
    }


# ---------------------------------------------------------------- exception workflow

DISPOSITIONS = {
    "manual_match": "Matched manually to a specific counterpart row",
    "timing_difference": "Timing difference; expected to clear in a later period",
    "books_adjusted": "Books corrected / adjusting entry passed",
    "source_error": "Error in the source statement or return; follow-up raised",
    "accepted_difference": "Difference accepted as immaterial or explained",
    "duplicate_entry": "Duplicate entry identified",
    "not_applicable": "Not applicable to this engagement",
    "other": "Other (explained in reason)",
}


def _now():
    return datetime.now(timezone.utc)


def _snap(e: ReconException) -> dict:
    return {"status": e.status, "disposition": e.disposition, "reason": e.reason,
            "assignee_id": e.assignee_id, "due_date": e.due_date.isoformat() if e.due_date else None}


def _require_reason(reason: str | None) -> str:
    r = (reason or "").strip()
    if len(r) < 3:
        raise HTTPException(422, "a reason is required")
    return r


def resolve(db: Session, firm_id: uuid.UUID, actor_id: uuid.UUID, exc: ReconException, disposition: str,
            reason: str, match_txn_id: uuid.UUID | None = None) -> ReconException:
    """Resolve with a recorded disposition and mandatory reason (F-024); optional manual match."""
    if exc.status != "open":
        raise HTTPException(409, f"exception is {exc.status}; reopen it first" if exc.status != "obsolete"
                            else "exception no longer occurs in the latest run")
    if disposition not in DISPOSITIONS:
        raise HTTPException(422, f"disposition must be one of {', '.join(sorted(DISPOSITIONS))}")
    reason = _require_reason(reason)
    before = _snap(exc)
    det = _detail(db, "exception", exc.id)
    if disposition == "manual_match" and match_txn_id is None:
        raise HTTPException(422, "manual_match requires match_txn_id")
    if match_txn_id is not None:
        if disposition != "manual_match":
            raise HTTPException(422, "match_txn_id is only allowed with disposition manual_match")
        m = _manual_match(db, firm_id, exc, match_txn_id)
        if det is not None:
            det.data = {**(det.data or {}), "manual_match_id": str(m.id)}
    exc.status, exc.disposition, exc.reason = "resolved", disposition, reason
    exc.resolved_by, exc.resolved_at = actor_id, _now()
    audit.record(db, firm_id, actor_id, "exception.resolved", "exception", exc.id, before=before,
                 after={**_snap(exc), "match_txn_id": str(match_txn_id) if match_txn_id else None})
    fire("exception_resolved", db, exc)
    return exc


def _manual_match(db: Session, firm_id: uuid.UUID, exc: ReconException, txn_id: uuid.UUID) -> Match:
    own_id = exc.left_txn_id or exc.right_txn_id
    own = db.get(Transaction, own_id) if own_id else None
    other = db.get(Transaction, txn_id)
    if other is None or other.engagement_id != exc.engagement_id:
        raise HTTPException(422, "match_txn_id is not a transaction of this engagement")
    if other.superseded:
        raise HTTPException(422, "cannot match a superseded transaction")
    run = db.get(ReconRun, exc.run_id)
    legs = {leg["name"]: leg for leg in (run.params or {}).get("legs", [])}
    det = _detail(db, "exception", exc.id)
    leg = legs.get(det.leg) if det else None
    if exc.left_txn_id:  # our row is on the left -> counterpart must come from the right side
        allowed = leg["right"] if leg else None
        left, right = exc.left_txn_id, other.id
    else:
        allowed = leg["left"] if leg else None
        left, right = other.id, exc.right_txn_id
    if allowed is not None and other.source_kind not in allowed:
        raise HTTPException(422, f"match_txn_id must be a {'/'.join(allowed)} row")
    if own is not None and own.id == other.id:
        raise HTTPException(422, "cannot match a row to itself")
    lt, rt = db.get(Transaction, left), db.get(Transaction, right)
    dd = (rt.txn_date - lt.txn_date).days if lt.txn_date and rt.txn_date else 0
    m = Match(firm_id=firm_id, run_id=exc.run_id, left_txn_id=left, right_txn_id=right, match_type="manual",
              diff_paise=lt.amount_paise - rt.amount_paise, date_diff_days=dd)
    db.add(m)
    db.flush()
    db.add(ReconDetail(firm_id=firm_id, run_id=exc.run_id, ref_type="match", ref_id=m.id,
                       leg=det.leg if det else "", explanation="Manual match recorded by reviewer.",
                       data={"exception_id": str(exc.id)}))
    return m


def waive(db: Session, firm_id: uuid.UUID, actor_id: uuid.UUID, exc: ReconException, reason: str) -> ReconException:
    if exc.status != "open":
        raise HTTPException(409, f"exception is {exc.status}")
    reason = _require_reason(reason)
    before = _snap(exc)
    exc.status, exc.disposition, exc.reason = "waived", "waived", reason
    exc.resolved_by, exc.resolved_at = actor_id, _now()
    audit.record(db, firm_id, actor_id, "exception.waived", "exception", exc.id, before=before, after=_snap(exc))
    fire("exception_resolved", db, exc)
    return exc


def reopen(db: Session, firm_id: uuid.UUID, actor_id: uuid.UUID, exc: ReconException,
           reason: str | None = None) -> ReconException:
    if exc.status not in ("resolved", "waived"):
        raise HTTPException(409, f"exception is {exc.status}")
    before = _snap(exc)
    det = _detail(db, "exception", exc.id)
    mid = (det.data or {}).get("manual_match_id") if det else None
    if mid:
        m = db.get(Match, uuid.UUID(mid))
        if m is not None:
            md = _detail(db, "match", m.id)
            if md is not None:
                db.delete(md)
            db.delete(m)
        det.data = {k: v for k, v in det.data.items() if k != "manual_match_id"}
    exc.status, exc.disposition, exc.reason, exc.resolved_by, exc.resolved_at = "open", None, None, None, None
    audit.record(db, firm_id, actor_id, "exception.reopened", "exception", exc.id, before=before,
                 after={**_snap(exc), "reopen_reason": (reason or "").strip() or None,
                        "removed_manual_match_id": mid})
    return exc
