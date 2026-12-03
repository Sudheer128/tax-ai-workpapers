"""F-036 / AI-11: law & rule research with effective dates.

- Only corpus entries in force during the requested tax year are retrievable (expired excluded).
- Nothing relevant -> abstain without calling a model.
- The model gets the entries as citable documents. Only cited statements survive; numbers must
  appear in the cited entry; no cited statement left -> abstain. No uncited legal claim.
- Answers carry each cited entry's review status, effective dates and rule-change warnings.
- Research only: the module never files, submits or changes any engagement data.
"""
import re

from taxai.ai import gateway, grounding
from taxai.ai.gateway import AIResult
from taxai.copilot.common import doc_text, text_document, user_text
from taxai.research import corpus

NOT_FOUND = "NOT_FOUND"
TOP_K = 4
MIN_COVERAGE = 0.5
DISCLAIMER = ("Research aid only, drafted by AI from a curated corpus. Not legal or filing advice; a qualified tax "
              "reviewer must verify before reliance. Nothing is filed or submitted by this feature.")
ABSTAIN_TEXT = "No cited source in the curated corpus answers this for the selected tax year. No answer was generated."
SYSTEM = (
    "You are a research assistant for Indian chartered accountants. Answer ONLY from the provided legal sources, "
    "citing them for every statement. State the effective period of the provisions you rely on. Do not use outside "
    "knowledge, do not give filing advice and do not calculate tax. If the sources do not answer the question, reply "
    f"with exactly: {NOT_FOUND}"
)
_YEAR_IN_Q = re.compile(r"\b(20\d{2})-(\d{2})\b")


def _search_terms(question: str) -> list[str]:
    return [t for t in grounding.terms(question) if not t.isdigit()]  # years are handled by the tax-year filter


def _doc_title(e: corpus.Entry) -> str:
    to = e.effective_to.isoformat() if e.effective_to else "until amended"
    return f"{e.act} s.{e.section}: {e.title} [effective {e.effective_from.isoformat()} to {to}; {e.review_status}]"


def retrieve(question: str, tax_year: str) -> tuple[list[corpus.Entry], int]:
    start, end = corpus.fy_window(tax_year)
    all_entries = corpus.entries()
    live = [e for e in all_entries if e.applies(start, end)]
    q = _search_terms(question)
    scored = []
    for e in live:
        hay = " ".join([e.title, e.section, " ".join(e.keywords), e.text])
        cov = grounding.coverage(q, hay)
        if cov >= MIN_COVERAGE:
            scored.append((cov, grounding.term_hits(q, hay), e))
    scored.sort(key=lambda x: (-x[0], -x[1], x[2].id))
    return [e for _, _, e in scored[:TOP_K]], len(all_entries) - len(live)


def _warnings(cited: list[corpus.Entry], tax_year: str) -> list[str]:
    start, end = corpus.fy_window(tax_year)
    out = []
    for e in cited:
        for o in corpus.entries():
            if o.topic == e.topic and o.id != e.id and not o.applies(start, end):
                when = (f"from {o.effective_from.isoformat()}" if o.effective_from > end
                        else f"until {o.effective_to.isoformat()}" if o.effective_to else "")
                out.append(f"Rule change: '{o.title}' applies {when} - check the tax year before relying on this.")
        if e.effective_to and e.effective_to <= end:
            out.append(f"'{e.title}' ceases to apply after {e.effective_to.isoformat()}.")
    return list(dict.fromkeys(out))


def ask(db, firm_id, question: str, tax_year: str | None) -> dict:
    if not tax_year:
        m = _YEAR_IN_Q.search(question)
        tax_year = f"{m.group(1)}-{m.group(2)}" if m else corpus.current_tax_year()
    hits, expired = retrieve(question, tax_year)
    base = {"tax_year": tax_year, "draft": True, "disclaimer": DISCLAIMER, "excluded_not_in_force": expired}
    if not hits:
        return {**base, "answer": ABSTAIN_TEXT, "citations": [], "abstained": True, "warnings": [],
                "review_status": None, "model_called": False}
    docs = [text_document(_doc_title(e), e.text, context=e.source_url) for e in hits]
    res = gateway.complete(firm_id, "research", system=SYSTEM, documents=docs, citations=True, db=db,
                           messages=[{"role": "user", "content": f"Tax year {tax_year}. Question: {question}"}])
    return {**base, **verify(res, hits, tax_year)}


def verify(res: AIResult, hits: list[corpus.Entry], tax_year: str) -> dict:
    meta = {"model_called": True, "route": res.route, "model": res.model}
    cites = [c for c in res.citations if isinstance(c.get("document_index"), int) and 0 <= c["document_index"] < len(hits)]
    if NOT_FOUND in (res.text or "") or not cites:
        return {"answer": ABSTAIN_TEXT, "citations": [], "abstained": True, "warnings": [], "review_status": None,
                **meta}
    # Only statements that carry a citation survive (no uncited legal claim).
    claims: dict[str, list[dict]] = {}
    for c in cites:
        claims.setdefault((c.get("claim") or c.get("cited_text") or "").strip(), []).append(c)
    kept, used, removed = [], [], 0
    for claim, cs in claims.items():
        idxs = sorted({c["document_index"] for c in cs})
        allowed = grounding.number_set(tax_year, *(f"{_doc_title(hits[i])} {hits[i].text}" for i in idxs))
        if not claim or grounding.unsupported_numbers(claim, allowed):
            removed += 1
            continue
        kept.append(claim)
        used += cs
    if not kept:
        return {"answer": ABSTAIN_TEXT, "citations": [], "abstained": True, "warnings": [], "review_status": None,
                "removed_unsupported": removed, **meta}
    citations, seen = [], set()
    for c in used:
        e = hits[c["document_index"]]
        key = (e.id, (c.get("cited_text") or "")[:200])
        if key in seen:
            continue
        seen.add(key)
        citations.append({**e.out(), "cited_text": (c.get("cited_text") or "")[:1000]})
    cited_entries = [hits[i] for i in sorted({c["document_index"] for c in used})]
    statuses = sorted({e.review_status for e in cited_entries})
    return {"answer": " ".join(kept), "citations": citations, "abstained": False,
            "warnings": _warnings(cited_entries, tax_year), "review_status": "; ".join(statuses),
            "removed_unsupported": removed, **meta}


def sources(tax_year: str | None) -> list[dict]:
    window = corpus.fy_window(tax_year) if tax_year else None
    return [{**e.out(), "in_force": e.applies(*window) if window else None} for e in corpus.entries()]


# ---------------------------------------------------------------- offline (extractive)

def offline_research(system, messages, schema, documents) -> AIResult:
    """Quote (and cite) up to two best-matching sentences of the best-matching entry; never paraphrase numbers."""
    q = _search_terms(user_text(messages).split("Question:", 1)[-1])
    best_doc, best_score, picks = None, None, []
    for i, d in enumerate(documents or []):
        body, title = doc_text(d), d.get("title") or ""
        scored = []
        for n, s in enumerate(grounding.sentences(body)):
            cov = grounding.coverage(q, f"{title} {s}")
            if cov >= 0.34:
                scored.append(((cov, grounding.term_hits(q, s)), n, s))
        if scored:
            top = max(sc for sc, _, _ in scored)
            if best_score is None or top > best_score:
                best_doc, best_score = i, top
                picks = [(n, s) for _, n, s in sorted(scored, key=lambda x: x[0], reverse=True)[:2]]
    if best_doc is None:
        return AIResult(text=NOT_FOUND, model="offline-extractive")
    body, cites = doc_text(documents[best_doc]), []
    for _, s in sorted(picks):
        start = body.find(s)
        cites.append({"type": "char_location", "document_index": best_doc,
                      "document_title": documents[best_doc].get("title"), "cited_text": s, "start": start,
                      "end": start + len(s), "claim": s})
    return AIResult(text=" ".join(c["claim"] for c in cites), model="offline-extractive", citations=cites)


gateway.register_offline("research", offline_research)
