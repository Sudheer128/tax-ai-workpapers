"""KPIs from the tracker's "KPIs & Targets" sheet that can be computed from data.

Firm KPIs are computed from the caller's own tenant data (RLS). Product KPIs are computed from the
privacy-safe analytics stream across all actors and are visible to platform operators only.
Not computed here (need labelled data / SME scoring): critical field precision, exception explainability.
"""
import statistics
import uuid
from collections import defaultdict
from datetime import datetime, timedelta, timezone

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from taxai.analytics.events import EVENTS, FUNNEL
from taxai.models import AnalyticsEvent, Document, Engagement, ExtractedField, Transaction, UsageEvent, Workpaper

PAID_MEDIUMS = {"cpc", "ppc", "paid", "paid_social", "display", "ads", "affiliate"}


def _kpi(value, target, unit, definition, n, **extra) -> dict:
    return {"value": value, "target": target, "unit": unit, "definition": definition, "n": n,
            "measured": value is not None, **extra}


def _pct(a: int, b: int) -> float | None:
    return round(100.0 * a / b, 2) if b else None


def _pctile(xs: list[float], p: float) -> float | None:
    if not xs:
        return None
    xs = sorted(xs)
    k = max(0, min(len(xs) - 1, int(round(p * (len(xs) - 1)))))
    return xs[k]


# ---------------------------------------------------------------- firm KPIs (tenant data)

def time_to_first_workpaper(db: Session) -> dict:
    first_doc = dict(db.execute(select(Document.engagement_id, func.min(Document.created_at))
                                .group_by(Document.engagement_id)).all())
    first_wp = dict(db.execute(select(Workpaper.engagement_id, func.min(Workpaper.created_at))
                               .group_by(Workpaper.engagement_id)).all())
    secs = [(first_wp[e] - d).total_seconds() for e, d in first_doc.items() if e in first_wp and first_wp[e] >= d]
    return _kpi(round(statistics.median(secs), 1) if secs else None, "< 180", "seconds (median)",
                "Median seconds from first upload to first workbook per engagement", len(secs))


def evidence_coverage(db: Session) -> dict:
    engs = [e for (e,) in db.execute(select(Workpaper.engagement_id).distinct())]
    if not engs:
        return _kpi(None, "100", "% of exported numeric lines", "Numeric lines with document, page and box evidence", 0)
    doc_ids = select(Document.id).where(Document.engagement_id.in_(engs))
    f_total, f_ok = db.execute(select(func.count(), func.count().filter(
        ExtractedField.page_no.is_not(None), ExtractedField.bbox.is_not(None)))
        .where(ExtractedField.document_id.in_(doc_ids), ExtractedField.data_type == "money",
               ExtractedField.status != "rejected", ExtractedField.field_key.notlike("other.%"))).one()
    t_total, t_ok = db.execute(select(func.count(), func.count().filter(
        Transaction.page_no.is_not(None), Transaction.bbox.is_not(None)))
        .where(Transaction.engagement_id.in_(engs), Transaction.superseded.is_(False))).one()
    total, ok = f_total + t_total, f_ok + t_ok
    return _kpi(_pct(ok, total), "100", "% of exported numeric lines",
                "Numeric lines (money fields + transactions) in exported engagements with document, page and box evidence",
                total, with_evidence=ok)


def _txn_totals(db: Session, engagement_id) -> dict:
    out: dict = defaultdict(lambda: {"dr_paise": 0, "cr_paise": 0})
    for kind, direction, s in db.execute(select(Transaction.source_kind, Transaction.direction, func.sum(Transaction.amount_paise))
                                         .where(Transaction.engagement_id == engagement_id, Transaction.superseded.is_(False))
                                         .group_by(Transaction.source_kind, Transaction.direction)).all():
        out[kind][f"{direction}_paise"] = int(s)
    return out


def mismatched_total_rate(db: Session) -> dict:
    """A workpaper is mismatched when its exported totals differ from the deterministic recompute.
    Uses `manifest.totals_check.ok` when the workpaper engine records it, else compares
    `manifest.totals[source_kind] = {dr_paise, cr_paise}` with a fresh sum of canonical transactions."""
    measured = mismatched = unmeasurable = 0
    for wp in db.scalars(select(Workpaper)):
        m = wp.manifest or {}
        check = m.get("totals_check")
        if isinstance(check, dict) and "ok" in check:
            measured += 1
            mismatched += not check["ok"]
            continue
        totals = m.get("totals")
        if not isinstance(totals, dict) or not totals:
            unmeasurable += 1
            continue
        actual = _txn_totals(db, wp.engagement_id)
        measured += 1
        bad = any(int(v.get("dr_paise", 0)) != actual[k]["dr_paise"] or int(v.get("cr_paise", 0)) != actual[k]["cr_paise"]
                  for k, v in totals.items() if isinstance(v, dict))
        mismatched += bad
    return _kpi(_pct(mismatched, measured), "0", "% of workpapers",
                "Workpapers whose exported sums differ from the validated rules engine", measured,
                mismatched=mismatched, unmeasurable=unmeasurable)


def repeat_use_30d_firm(db: Session) -> dict:
    created = [d for (d,) in db.execute(select(Engagement.created_at).order_by(Engagement.created_at))]
    if not created:
        return _kpi(None, ">= 30", "% (this firm: yes/no)", "Second engagement within 30 days of the first", 0)
    repeat = len(created) > 1 and created[1] - created[0] <= timedelta(days=30)
    return _kpi(100.0 if repeat else 0.0, ">= 30", "% (this firm: yes/no)",
                "Second engagement within 30 days of the first", 1, repeat=repeat)


def cost_per_successful_document(db: Session) -> dict:
    total_cost = int(db.scalar(select(func.coalesce(func.sum(UsageEvent.cost_micros), 0))) or 0)
    accepted = int(db.scalar(select(func.count()).select_from(Document).where(Document.status.in_(("ready", "needs_review")))) or 0)
    per_doc = [float(c) for (c,) in db.execute(
        select(func.sum(UsageEvent.cost_micros)).where(UsageEvent.ref["document_id"].astext.is_not(None))
        .group_by(UsageEvent.ref["document_id"].astext)).all()]
    value = round(total_cost / accepted, 1) if accepted else None
    return _kpi(value, "set after pilot", "USD micros per accepted document",
                "Total model + OCR cost / accepted documents", accepted, total_cost_micros=total_cost,
                p50=_pctile(per_doc, 0.5), p95=_pctile(per_doc, 0.95))


def firm_kpis(db: Session) -> dict:
    return {"time_to_first_workpaper": time_to_first_workpaper(db), "evidence_coverage": evidence_coverage(db),
            "mismatched_total_rate": mismatched_total_rate(db), "repeat_use_30d": repeat_use_30d_firm(db),
            "cost_per_successful_document": cost_per_successful_document(db)}


# ---------------------------------------------------------------- product KPIs (analytics stream)

def _actor(e: AnalyticsEvent) -> str:
    return f"f:{e.firm_id}" if e.firm_id else f"a:{e.anon_id}"


def _events(db: Session, since: datetime, firm_id: uuid.UUID | None = None) -> list[AnalyticsEvent]:
    q = select(AnalyticsEvent).where(AnalyticsEvent.at >= since).order_by(AnalyticsEvent.at)
    if firm_id:
        q = q.where(AnalyticsEvent.firm_id == firm_id)
    return list(db.scalars(q))


def funnel(db: Session, days: int = 30, firm_id: uuid.UUID | None = None) -> dict:
    """sample -> upload -> review -> export -> return. An actor counts at a step only if it reached every
    earlier step first. `return` = any activity >= 24 h after the actor's first export."""
    since = datetime.now(timezone.utc) - timedelta(days=days)
    by_actor: dict[str, list[AnalyticsEvent]] = defaultdict(list)
    for e in _events(db, since, firm_id):
        if e.firm_id is None and not e.anon_id:
            continue
        by_actor[_actor(e)].append(e)
    counts = dict.fromkeys(FUNNEL, 0)
    for evs in by_actor.values():
        reached_at: dict[str, datetime] = {}
        for e in evs:
            step = EVENTS.get(e.event)
            if step is None or step in reached_at:
                continue
            i = FUNNEL.index(step)
            if all(s in reached_at for s in FUNNEL[:i]):
                reached_at[step] = e.at
        if "export" in reached_at and any(e.at >= reached_at["export"] + timedelta(hours=24) for e in evs):
            reached_at["return"] = reached_at["export"]
        for s in reached_at:
            counts[s] += 1
    steps, prev = [], None
    for s in FUNNEL:
        steps.append({"step": s, "actors": counts[s],
                      "conversion_from_previous": _pct(counts[s], prev) if prev is not None else None})
        prev = counts[s]
    return {"days": days, "actors": len(by_actor), "steps": steps}


def product_kpis(db: Session, days: int = 30) -> dict:
    since = datetime.now(timezone.utc) - timedelta(days=days)
    evs = _events(db, since)
    by_actor: dict[str, list[AnalyticsEvent]] = defaultdict(list)
    for e in evs:
        by_actor[_actor(e)].append(e)
    demo_actors = {a for a, xs in by_actor.items() if any(x.event == "demo_started" for x in xs)}
    activated = {a for a in demo_actors if any(x.event == "demo_export" for x in by_actor[a])}
    organic = set()
    weekly: dict[str, int] = defaultdict(int)
    for a in activated:
        start = next(x for x in by_actor[a] if x.event == "demo_started")
        if (start.props or {}).get("utm_medium", "").lower() not in PAID_MEDIUMS:
            organic.add(a)
            exp = next(x for x in by_actor[a] if x.event == "demo_export")
            weekly[exp.at.strftime("%G-W%V")] += 1
    durations = [x.props["duration_ms"] / 1000 for x in evs
                 if x.event == "demo_export" and isinstance((x.props or {}).get("duration_ms"), int)]
    eng: dict[str, list[datetime]] = defaultdict(list)
    for e in evs:
        if e.event == "engagement_created" and e.firm_id and not (e.props or {}).get("is_demo"):
            eng[str(e.firm_id)].append(e.at)
    repeat = sum(1 for ts in eng.values() if len(ts) > 1 and sorted(ts)[1] - sorted(ts)[0] <= timedelta(days=30))
    return {
        "activation": _kpi(_pct(len(activated), len(demo_actors)), ">= 25", "% of trial visitors",
                           "Trial visitors who produce a first reviewed sample (demo_export / demo_started)",
                           len(demo_actors), activated=len(activated)),
        "time_to_first_workpaper_demo": _kpi(round(statistics.median(durations), 1) if durations else None, "< 180",
                                             "seconds (median)", "Demo upload to workbook ready", len(durations)),
        "repeat_use_30d": _kpi(_pct(repeat, len(eng)), ">= 30", "% of firms",
                               "Firms creating a second engagement within 30 days of the first", len(eng), repeat_firms=repeat),
        "qualified_organic_trials": _kpi(len(organic), "monitor weekly", "trials",
                                         "Organic (non-paid) visitors who completed a useful demo", len(demo_actors),
                                         weekly=dict(sorted(weekly.items()))),
        "funnel": funnel(db, days),
    }
