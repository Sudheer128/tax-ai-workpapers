"""Evidence completeness score (F-025).

The score is a weighted average of four visible components and can never hide a critical gap:
if any critical gap exists the score is capped at CRITICAL_CAP and every gap is listed.

Critical gaps: a critical field awaiting review, an open critical/high exception, a required
checklist item that is missing, or an engagement with no usable documents.
"""
from __future__ import annotations

from taxai.docai.fields import is_other
from taxai.workpapers.engine import rupees

WEIGHTS = {"evidence": 30, "matching": 25, "review": 25, "exceptions": 20}
CRITICAL_CAP = 50


def score(snap: dict) -> dict:
    # generic `other.*` captures are informational and never reviewed: they must not move the review ratio
    fields = [f for f in snap["fields"] if not is_other(f["field_key"])]
    excs = snap["exceptions"]
    required = [i for i in snap["checklist"] if i["required"]]
    missing = [i for i in required if i["status"] == "missing"]
    reviewed = [f for f in fields if f["status"] in ("confirmed", "corrected")]
    unreviewed = [f for f in fields if f["status"] == "needs_review"]
    auto = [f for f in fields if f["status"] == "auto"]
    matched = sum(r["matches"] for r in snap["recon_runs"])
    open_x = [x for x in excs if x["status"] == "open"]
    closed_x = [x for x in excs if x["status"] != "open"]
    stale = [i for i in snap.get("rollforward", []) if i["stale"]] + [n for n in snap.get("notes", []) if n["stale"]]

    gaps = []
    if not snap["documents"]:
        gaps.append({"type": "no_documents", "ref_id": None, "detail": "no usable documents uploaded"})
    for f in unreviewed:
        if f["critical"]:
            gaps.append({"type": "critical_field_unreviewed", "ref_id": f["id"],
                         "detail": f"{f['field_key']} in {f['document']} p.{f['page_no'] or '?'} needs review"})
    for x in open_x:
        if x["severity"] in ("critical", "high"):
            gaps.append({"type": f"open_{x['severity']}_exception", "ref_id": x["id"],
                         "detail": f"{x['kind']} ({x.get('recon_kind')}) {rupees(x['amount_paise'])}"})
    for i in missing:
        gaps.append({"type": "required_document_missing", "ref_id": i["id"], "detail": f"{i['label']} ({i['code']})"})

    def ratio(num, den, empty=1.0):
        return round(num / den, 4) if den else empty

    has_txns = bool(snap["transactions"])
    parts = {
        "evidence": ratio(len(required) - len(missing), len(required), 1.0 if snap["documents"] else 0.0),
        # Transactions that were never reconciled count as unmatched.
        "matching": ratio(matched, matched + len(excs), 0.0 if has_txns else 1.0),
        "review": ratio(len(fields) - len(unreviewed), len(fields)),
        "exceptions": ratio(len(closed_x), len(excs)),
    }
    raw = round(sum(parts[k] * w for k, w in WEIGHTS.items()))
    capped = bool(gaps) and raw > CRITICAL_CAP
    final = min(raw, CRITICAL_CAP) if gaps else raw
    sev = {s: sum(1 for x in open_x if x["severity"] == s) for s in ("critical", "high", "medium", "low")}
    return {
        "score": final,
        "raw_score": raw,
        "capped": capped,
        "cap": CRITICAL_CAP if gaps else None,
        "components": {
            "matched": matched,
            "reviewed": len(reviewed),
            "auto_accepted": len(auto),
            "unreviewed": len(unreviewed),
            "missing": [{"id": i["id"], "code": i["code"], "label": i["label"]} for i in missing],
            "open_exceptions": sev,
            "resolved_exceptions": len(closed_x),
            "stale_rollforward": len(stale),
            "critical_gaps": gaps,
            "subscores": parts,
            "weights": WEIGHTS,
        },
        "explanation": _explain(final, raw, gaps, parts),
    }


def _explain(final, raw, gaps, parts) -> str:
    bits = [f"{k} {round(v * 100)}%" for k, v in parts.items()]
    s = f"Score {final}/100 from " + ", ".join(bits) + "."
    if gaps:
        s += f" {len(gaps)} critical gap(s) cap the score at {CRITICAL_CAP} (uncapped {raw})."
    return s
