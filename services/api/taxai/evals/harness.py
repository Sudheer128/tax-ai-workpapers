"""F-057 evaluation harness: runs the production docai code over a gold set and scores it.

Metrics
- classification: per-type precision/recall/F1 and macro-F1 over the gold types ("unknown" counts as wrong)
- fields: precision (correct / predicted non-null), recall (correct / gold), critical-field accuracy
- citation validity: the text inside the cited page box really contains the value (AI-03)
- hallucination rate: predicted values that do not occur anywhere in the source text (AI-02)
- language detection accuracy; every metric is also broken down by language and by doc type (F-016 benchmark)

Blocking: thresholds (configurable) + regression against the last stored run of the same pack.
"""
import logging
import mimetypes
import re
import uuid
from collections import defaultdict

from taxai.docai import ENGINE_VERSION, engine
from taxai.docai import classify as classifymod
from taxai.docai import text as textmod
from taxai.docai.extract import citation_valid
from taxai.docai.fields import (DATE_PATTERNS, ascii_digits, critical_keys, is_other, parse_date, parse_money,
                                specs_for, text_in, values_equal)
from taxai.evals.gold import GoldDoc, load

log = logging.getLogger("taxai.evals")

EVAL_FIRM = uuid.UUID(int=0)  # gateway calls without a DB: no tenant data involved
# metric -> (direction, limit). ">=" metrics must be at least the limit, "<=" at most.
DEFAULT_THRESHOLDS = {
    "classification_macro_f1": [">=", 0.90],
    "critical_field_accuracy": [">=", 0.95],
    "citation_validity": [">=", 0.98],
    "hallucination_rate": ["<=", 0.0],
}
REGRESSION_TOLERANCE = 0.02


def _mime(filename: str) -> str:
    ext = filename.rsplit(".", 1)[-1].lower()
    return {"pdf": "application/pdf", "png": "image/png", "jpg": "image/jpeg", "jpeg": "image/jpeg",
            "csv": "text/csv", "txt": "text/plain", "json": "application/json",
            "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"}.get(
        ext, mimetypes.guess_type(filename)[0] or "application/octet-stream")


def _truth_value(gd: GoldDoc, key: str):
    if f"{key}_paise" in gd.fields:
        return int(gd.fields[f"{key}_paise"])
    return gd.fields.get(key)


def _pred_value(f: dict):
    if f.get("data_type") == "money":
        return f.get("value_paise")
    if f.get("data_type") == "date":
        return f.get("value_date")
    return f.get("value_text")


def in_source(data_type: str, value, text: str) -> bool:
    """Is a predicted value literally present somewhere in the document text?"""
    if value is None:
        return False
    if data_type == "money":
        t = ascii_digits(text)
        # whitespace tokens ("1,23,456.00") and numbers inside delimited rows ("Opening Balance,345238.50")
        toks = t.replace(":", " ").split() + _NUM_RE.findall(t) + re.split(r"[\s,;|^]+", t)
        for tok in toks:
            p = parse_money(tok)
            if p is not None and abs(p) == abs(int(value)):
                return True
        return False
    if data_type == "date":
        t = ascii_digits(text)
        if value.isoformat() in t:  # spreadsheet cells hold ISO datetimes ("2025-04-01T00:00:00")
            return True
        return any(parse_date(m.group(0)) == value for pat in DATE_PATTERNS for m in pat.finditer(t))
    return text_in(str(value), text)


_NUM_RE = re.compile(r"\d{1,3}(?:,\d{2,3})+(?:\.\d{1,2})?|\d+(?:\.\d+)?")
NOT_READ = ("derived", "computed")  # labelled deterministic results, not claims about the document text


def _structured_ref(f: dict) -> str | None:
    """Row/cell provenance of a CSV/XLSX/JSON/TXT value: the snippet is "[Sheet!B12] <cell text>"."""
    sn = f.get("snippet") or ""
    if f.get("page_no") is None and sn.startswith("[") and "]" in sn:
        return sn[sn.index("]") + 1:]
    return None


def evaluate_doc(gd: GoldDoc) -> dict:
    mime = _mime(gd.filename)
    analysis = engine.read(gd.filename, mime, gd.data)
    engine.ocr(EVAL_FIRM, analysis)
    text = engine.full_text(analysis)
    lang, _ = textmod.detect_language(text)
    pages = [{"page_no": p["page_no"], "width": p["width"], "height": p["height"], "text": p.get("text") or "",
              "words": p.get("words") or [], "ocr": bool(p.get("ocr"))} for p in analysis.get("pages") or []]
    cls = classifymod.classify(text, gd.filename, mime, gd.data, pages, firm_id=EVAL_FIRM)
    predicted_type = cls["doc_type"]
    fields = engine.extract(EVAL_FIRM, predicted_type, pages, gd.filename, mime, gd.data) \
        if predicted_type not in ("unknown", "other") else []
    by_key: dict[str, dict] = {}
    for f in fields:
        if is_other(f["field_key"]):
            continue  # generic `other.*` captures are not claims about the field catalogue: not scored
        if _pred_value(f) is not None and f["field_key"] not in by_key:
            by_key[f["field_key"]] = f
    # the same criticality rule the pipeline routes with (canonical parser keys first)
    critical = set(gd.critical) if gd.critical is not None else set(critical_keys(gd.doc_type))
    spec_types = {s.key: s.data_type for s in specs_for(gd.doc_type)}
    gold_keys = [k for k in spec_types if _truth_value(gd, k) is not None]
    rows = []
    for k in gold_keys:
        p = by_key.get(k)
        ok = bool(p) and values_equal(spec_types[k], _truth_value(gd, k), _pred_value(p))
        rows.append({"field_key": k, "critical": k in critical, "correct": ok, "predicted": _pred_value(p) if p else None})
    pages_by_no = {p["page_no"]: p for p in pages}
    cites, halluc = [], []
    for k, p in by_key.items():
        dt = p.get("data_type") or spec_types.get(k, "text")
        if p.get("extractor") in NOT_READ:
            continue  # computed totals / derived years are labelled as such and not scored as citations
        cell = _structured_ref(p)
        if cell is not None:  # structured file: the cited cell must hold the value (same rule as stage 75)
            cites.append(in_source(dt, _pred_value(p), cell))
        elif p.get("page_no") in pages_by_no and p.get("bbox"):
            cites.append(bool(citation_valid(dt, p.get("value_text"), p.get("value_paise"), p.get("value_date"),
                                             pages_by_no[p["page_no"]], p["bbox"])))
        else:
            cites.append(False)  # a value without a resolvable location is an invalid citation
        halluc.append(not in_source(dt, _pred_value(p), text))
    return {"file": gd.filename, "language": gd.language, "detected_language": lang, "doc_type": gd.doc_type,
            "predicted_type": predicted_type, "type_confidence": cls["confidence"], "fields": rows,
            "predicted_count": len(by_key), "predicted_in_gold": sum(1 for k in by_key if k in gold_keys),
            "citations": cites, "hallucinated": halluc}


def _ratio(n, d):
    return round(n / d, 4) if d else None


def aggregate(results: list[dict]) -> dict:
    types = sorted({r["doc_type"] for r in results})
    per_type = {}
    for t in types:
        tp = sum(1 for r in results if r["doc_type"] == t and r["predicted_type"] == t)
        fp = sum(1 for r in results if r["doc_type"] != t and r["predicted_type"] == t)
        fn = sum(1 for r in results if r["doc_type"] == t and r["predicted_type"] != t)
        prec = tp / (tp + fp) if tp + fp else 0.0
        rec = tp / (tp + fn) if tp + fn else 0.0
        per_type[t] = {"precision": round(prec, 4), "recall": round(rec, 4),
                       "f1": round(2 * prec * rec / (prec + rec), 4) if prec + rec else 0.0, "support": tp + fn}
    rows = [f for r in results for f in r["fields"]]
    correct = sum(1 for f in rows if f["correct"])
    crit = [f for f in rows if f["critical"]]
    predicted_in_gold = sum(r["predicted_in_gold"] for r in results)
    cites = [c for r in results for c in r["citations"]]
    hall = [h for r in results for h in r["hallucinated"]]
    return {
        "documents": len(results),
        "classification_macro_f1": round(sum(v["f1"] for v in per_type.values()) / len(per_type), 4) if per_type else None,
        "classification_accuracy": _ratio(sum(1 for r in results if r["doc_type"] == r["predicted_type"]), len(results)),
        "classification_per_type": per_type,
        "field_precision": _ratio(correct, predicted_in_gold),
        "field_recall": _ratio(correct, len(rows)),
        "critical_field_accuracy": _ratio(sum(1 for f in crit if f["correct"]), len(crit)),
        "citation_validity": _ratio(sum(cites), len(cites)),
        "hallucination_rate": _ratio(sum(hall), len(hall)) if hall else 0.0,
        "language_accuracy": _ratio(sum(1 for r in results if r["language"] == r["detected_language"]), len(results)),
    }


def _breakdown(results: list[dict], key: str) -> dict:
    groups = defaultdict(list)
    for r in results:
        groups[r[key]].append(r)
    keep = ("documents", "classification_accuracy", "field_precision", "field_recall", "critical_field_accuracy",
            "citation_validity", "hallucination_rate", "language_accuracy")
    return {g: {k: v for k, v in aggregate(rs).items() if k in keep} for g, rs in sorted(groups.items())}


def check(metrics: dict, thresholds: dict, baseline: dict | None) -> tuple[list[str], list[str]]:
    failures, regressions = [], []
    for name, (op, limit) in thresholds.items():
        v = metrics.get(name)
        if v is None:
            failures.append(f"{name}: no data (cannot be verified)")
        elif (op == ">=" and v < limit) or (op == "<=" and v > limit):
            failures.append(f"{name} = {v} (must be {op} {limit})")
        if baseline and baseline.get(name) is not None and v is not None:
            worse = baseline[name] - v if op == ">=" else v - baseline[name]
            if worse > REGRESSION_TOLERANCE:
                regressions.append(f"{name} regressed from {baseline[name]} to {v}")
    return failures, regressions


def parse_thresholds(overrides: dict | None) -> dict:
    th = {k: list(v) for k, v in DEFAULT_THRESHOLDS.items()}
    for k, v in (overrides or {}).items():
        if isinstance(v, (list, tuple)) and len(v) == 2:
            th[k] = [str(v[0]), float(v[1])]
        else:
            th[k] = [th.get(k, [">=", 0])[0], float(v)]
    return th


def run_pack(pack: str, thresholds: dict | None = None, db=None, store: bool = True, triggered_by: str = "cli",
             block_on_regression: bool = True, docs: list[GoldDoc] | None = None) -> dict:
    docs = load(pack) if docs is None else docs
    results = [evaluate_doc(d) for d in docs]
    metrics = aggregate(results)
    th = parse_thresholds(thresholds)
    baseline_run = None
    if db is not None:
        from sqlalchemy import select
        from taxai.evals.models import EvalRun
        baseline_run = db.scalar(select(EvalRun).where(EvalRun.pack == pack).order_by(EvalRun.created_at.desc()).limit(1))
    failures, regressions = check(metrics, th, baseline_run.metrics if baseline_run else None)
    if not docs:
        failures.append("pack is empty (no gold documents could be loaded)")
    passed = not failures and not (block_on_regression and regressions)
    from taxai.config import get_settings
    out = {"pack": pack, "engine_version": ENGINE_VERSION, "ai_route": get_settings().ai_provider, "metrics": metrics,
           "breakdown": {"by_language": _breakdown(results, "language"), "by_doc_type": _breakdown(results, "doc_type"),
                         "per_document": results},
           "thresholds": th, "failures": failures, "regressions": regressions, "passed": passed,
           "baseline_run_id": str(baseline_run.id) if baseline_run else None, "id": None}
    if db is not None and store:
        from taxai.evals.models import EvalRun
        run = EvalRun(pack=pack, engine_version=ENGINE_VERSION, ai_route=out["ai_route"], metrics=metrics,
                      breakdown=_jsonable(out["breakdown"]), thresholds=th, failures=failures, regressions=regressions,
                      baseline_run_id=baseline_run.id if baseline_run else None, passed=passed,
                      triggered_by=triggered_by[:80])
        db.add(run)
        db.flush()
        out["id"], out["created_at"] = str(run.id), run.created_at.isoformat()
    return out


def _jsonable(x):
    if isinstance(x, dict):
        return {k: _jsonable(v) for k, v in x.items()}
    if isinstance(x, list):
        return [_jsonable(v) for v in x]
    if hasattr(x, "isoformat"):
        return x.isoformat()
    return x


def run_out(r) -> dict:
    return {"id": str(r.id), "pack": r.pack, "engine_version": r.engine_version, "ai_route": r.ai_route,
            "metrics": r.metrics, "breakdown": {k: v for k, v in (r.breakdown or {}).items() if k != "per_document"},
            "thresholds": r.thresholds, "failures": r.failures, "regressions": r.regressions, "passed": r.passed,
            "baseline_run_id": str(r.baseline_run_id) if r.baseline_run_id else None, "triggered_by": r.triggered_by,
            "created_at": r.created_at.isoformat()}
