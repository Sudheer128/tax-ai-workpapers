"""F-031 / AI-05: Ask this engagement, with citations or explicit abstention.

1. Retrieval: Postgres full-text search over `pages`, restricted to ONE engagement's reviewed (`ready`)
   documents (plus RLS on firm). Cross-client retrieval is impossible by construction. Documents still
   awaiting review are not searched; the answer says how many were skipped.
2. Nothing relevant -> abstain WITHOUT calling a model.
3. Top pages go to the model as citable documents (native citations).
4. Post-check: every number in the answer must appear in a cited page; unsupported sentences are
   removed; no surviving cited content -> abstain.
"""
import re
import uuid

from sqlalchemy import func, select, text

from taxai.ai import gateway, grounding
from taxai.ai.gateway import AIResult
from taxai.copilot.common import doc_text, text_document, user_text
from taxai.models import Document, ExtractedField

NOT_FOUND = "NOT_FOUND"
_QUANTITY = re.compile(r"\b(how much|how many|amount|total|value|sum)\b", re.I)
ABSTAIN_TEXT = "Not found in this engagement's documents. No answer was generated."
TOP_K = 5
MIN_COVERAGE = 0.5
MAX_PAGE_CHARS = 20000

SYSTEM = (
    "You answer questions about ONE client engagement for an Indian chartered-accountancy firm, using ONLY the "
    "provided documents. Quote figures exactly as they appear in the documents and cite them. Never calculate, "
    "estimate, convert or infer amounts, and never use outside knowledge. If the documents do not contain the "
    f"answer, reply with exactly: {NOT_FOUND}"
)

_UNREVIEWED_STATUSES = ("uploaded", "processing", "needs_review")

_SQL = text("""
SELECT p.id, p.document_id, p.page_no, p.text, coalesce(d.generated_name, d.original_filename) AS name,
       ts_rank_cd(to_tsvector('english', p.text), to_tsquery('english', :q)) AS rank
FROM pages p JOIN documents d ON d.id = p.document_id
WHERE d.engagement_id = :eid AND p.firm_id = :fid AND d.firm_id = :fid
  AND d.status = 'ready'
  AND to_tsvector('english', p.text) @@ to_tsquery('english', :q)
ORDER BY rank DESC, d.created_at, p.page_no
LIMIT :k
""")


def retrieve(db, firm_id: uuid.UUID, engagement_id: uuid.UUID, question: str, k: int = TOP_K) -> tuple[list[dict], list[str]]:
    q_terms = grounding.terms(question)
    if not q_terms:
        return [], q_terms
    tsq = " | ".join(q_terms)  # terms are [a-z0-9]+ only: safe for to_tsquery
    rows = db.execute(_SQL, {"q": tsq, "eid": engagement_id, "fid": firm_id, "k": k}).mappings().all()
    pages = [dict(r) | {"coverage": grounding.coverage(q_terms, r["text"])} for r in rows]
    return pages, q_terms


def _abstain(reason: str, **extra) -> dict:
    return {"answer": ABSTAIN_TEXT, "citations": [], "abstained": True, "draft": True, "reason": reason, **extra}


def _field_for(db, document_id, page_no, cited: str) -> str | None:
    for f in db.scalars(select(ExtractedField).where(ExtractedField.document_id == document_id,
                                                     ExtractedField.page_no == page_no,
                                                     ExtractedField.snippet.is_not(None))):
        s = (f.snippet or "").strip()
        if s and (s in cited or (len(cited) > 8 and cited.strip() in s)):
            return str(f.id)
    return None


def _unreviewed(db, engagement_id: uuid.UUID) -> int:
    return db.scalar(select(func.count(Document.id)).where(Document.engagement_id == engagement_id,
                                                           Document.status.in_(_UNREVIEWED_STATUSES))) or 0


def ask(db, firm_id: uuid.UUID, engagement_id: uuid.UUID, question: str) -> dict:
    skipped = {"unreviewed_documents_skipped": _unreviewed(db, engagement_id)}
    pages, q_terms = retrieve(db, firm_id, engagement_id, question)
    if not pages or max(p["coverage"] for p in pages) < MIN_COVERAGE:
        return _abstain("no relevant pages in this engagement's reviewed documents", model_called=False, **skipped)
    docs = [text_document(f"{p['name']} - page {p['page_no']}", p["text"][:MAX_PAGE_CHARS]) for p in pages]
    res = gateway.complete(firm_id, "ask", system=SYSTEM, documents=docs, citations=True, db=db,
                           messages=[{"role": "user", "content": f"Question: {question}"}])
    return verify_answer(db, res, pages) | skipped


def verify_answer(db, res: AIResult, pages: list[dict]) -> dict:
    meta = {"model_called": True, "route": res.route, "model": res.model}
    cites = [c for c in res.citations if isinstance(c.get("document_index"), int) and 0 <= c["document_index"] < len(pages)]
    raw = (res.text or "").strip()
    if not raw or NOT_FOUND in raw or not cites:
        return _abstain("model found no supported answer" if cites or NOT_FOUND in raw else "answer had no citations",
                        **meta)
    cited_pages = {c["document_index"] for c in cites}
    allowed = grounding.number_set(*(pages[i]["text"] for i in cited_pages))
    kept, removed = [], []
    for s in grounding.sentences(raw):
        (removed if grounding.unsupported_numbers(s, allowed) else kept).append(s)
    if not kept or not any(grounding.terms(s) for s in kept):
        return _abstain("every statement contained a number not found in the cited sources",
                        removed_unsupported=len(removed), **meta)
    out, seen = [], set()
    for c in cites:
        p = pages[c["document_index"]]
        snippet = (c.get("cited_text") or "").strip()[:500]
        key = (str(p["document_id"]), p["page_no"], snippet)
        if key in seen:
            continue
        seen.add(key)
        out.append({"document_id": str(p["document_id"]), "page_no": p["page_no"], "snippet": snippet,
                    "document_name": p["name"], "field_id": _field_for(db, p["document_id"], p["page_no"], snippet)})
    return {"answer": " ".join(kept), "citations": out, "abstained": False, "draft": True,
            "removed_unsupported": len(removed), **meta}


# ---------------------------------------------------------------- offline (deterministic, extractive)

def offline_ask(system, messages, schema, documents) -> AIResult:
    """Extractive: return the single best-matching line, cited; otherwise NOT_FOUND. Never composes numbers."""
    q = user_text(messages).split("Question:", 1)[-1]
    q_terms = grounding.terms(q)
    quantity = bool(_QUANTITY.search(q))
    best = None
    for i, d in enumerate(documents or []):
        body = doc_text(d)
        pos, prev = 0, ""
        for line in body.splitlines(keepends=True):
            ln = line.strip()
            has_num = any(grounding.significant(n) for _, n in grounding.numbers_in(ln))
            # The previous line gives context (e.g. a heading); only the line itself is cited.
            cov = grounding.coverage(q_terms, f"{prev} {ln}") if ln else 0.0
            score = (cov, has_num, grounding.term_hits(q_terms, ln))
            if ln and cov >= 0.6 and (has_num or not quantity) and (best is None or score > best[0]):
                start = pos + line.index(ln)
                best = (score, i, ln, start)
            pos += len(line)
            prev = ln or prev
    if best is None:
        return AIResult(text=NOT_FOUND, model="offline-extractive")
    _, i, ln, start = best
    cite = {"type": "char_location", "document_index": i, "document_title": documents[i].get("title"),
            "cited_text": ln, "start": start, "end": start + len(ln), "claim": ln}
    return AIResult(text=ln, citations=[cite], model="offline-extractive")


gateway.register_offline("ask", offline_ask)
