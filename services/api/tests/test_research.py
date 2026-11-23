"""F-036 + AI-11 law/rule research with effective dates: cited or abstain, expired excluded, review status shown."""
import json
from pathlib import Path
from urllib.parse import urlparse

import pytest

from helpers import new_firm
from taxai.ai import gateway
from taxai.ai.gateway import AIResult
from taxai.research import corpus


def test_F036_cited_answer_shows_source_effective_dates_and_review_status(app):
    a = new_firm(app)
    r = a.post("/v1/research/ask", json={"question": "What is the maximum deduction under section 80C?",
                                         "tax_year": "2025-26"})
    assert r.status_code == 200, r.text
    b = r.json()
    assert b["abstained"] is False and "1,50,000" in b["answer"] and b["draft"] is True
    c = b["citations"][0]
    assert c["id"] == "in-ita1961-80c" and c["act"] == "ITA1961" and c["section"] == "80C"
    assert urlparse(c["source_url"]).hostname in corpus.OFFICIAL_HOSTS
    assert c["effective_from"] == "2014-04-01" and c["effective_to"] == "2026-03-31"
    assert c["review_status"] == "unreviewed – SME must verify" and "unreviewed" in b["review_status"]
    assert "Not legal or filing advice" in b["disclaimer"] and "Nothing is filed" in b["disclaimer"]


def test_AI11_expired_entries_excluded_by_tax_year(app):
    a = new_firm(app)
    q = {"question": "What are the new regime slab rates for individuals?"}
    b24 = a.post("/v1/research/ask", json={**q, "tax_year": "2024-25"}).json()
    b25 = a.post("/v1/research/ask", json={**q, "tax_year": "2025-26"}).json()
    assert [c["id"] for c in b24["citations"]] == ["in-ita1961-115bac-slabs-fy2024-25"]
    assert [c["id"] for c in b25["citations"]] == ["in-ita1961-115bac-slabs-fy2025-26"]
    assert "7,00,000" in b24["answer"] and "24,00,000" in b25["answer"]
    assert b24["excluded_not_in_force"] > 0
    assert any("Rule change" in w and "2025-04-01" in w for w in b24["warnings"])
    # tax year inferred from the question when not given
    b = a.post("/v1/research/ask", json={"question": "New regime slab rates for 2024-25?"}).json()
    assert b["tax_year"] == "2024-25" and b["citations"][0]["id"].endswith("fy2024-25")


def test_AI11_repealed_law_not_cited_for_later_tax_year(app):
    a = new_firm(app)
    b = a.post("/v1/research/ask", json={"question": "What is the maximum deduction under section 80C?",
                                         "tax_year": "2026-27"}).json()
    assert b["abstained"] is True and b["citations"] == [] and b["model_called"] is False
    b = a.post("/v1/research/ask", json={"question": "When does the Income-tax Act 2025 commence and replace 1961?",
                                         "tax_year": "2026-27"}).json()
    assert b["abstained"] is False and b["citations"][0]["act"] == "ITA2025"


def test_F036_no_uncited_legal_claim(app, monkeypatch):
    a = new_firm(app)

    def mixed(system, messages, schema, documents):
        i = next(n for n, d in enumerate(documents) if "80C" in d["title"])
        good = "The aggregate deduction is limited to Rs. 1,50,000."
        bad_num = "The limit was raised to Rs. 2,00,000 this year."
        return AIResult(text=f"Generally deductions are generous. {good} {bad_num}", citations=[
            {"document_index": i, "cited_text": "up to an aggregate of Rs. 1,50,000", "claim": good},
            {"document_index": i, "cited_text": "up to an aggregate of Rs. 1,50,000", "claim": bad_num}])
    monkeypatch.setitem(gateway._offline, "research", mixed)
    b = a.post("/v1/research/ask", json={"question": "What is the maximum deduction under section 80C?",
                                         "tax_year": "2025-26"}).json()
    assert b["answer"] == "The aggregate deduction is limited to Rs. 1,50,000."
    assert "generous" not in b["answer"] and "2,00,000" not in b["answer"] and b["removed_unsupported"] == 1


def test_F036_unrelated_question_abstains_without_model(app, monkeypatch):
    a = new_firm(app)
    calls = []
    monkeypatch.setitem(gateway._offline, "research", lambda **kw: calls.append(1) or AIResult(text="x"))
    b = a.post("/v1/research/ask", json={"question": "Customs duty on imported solar panels?", "tax_year": "2025-26"}).json()
    assert b["abstained"] is True and calls == []


def test_F036_sources_endpoint_and_corpus_rules(app):
    a = new_firm(app)
    src = a.get("/v1/research/sources", params={"tax_year": "2024-25"}).json()
    by_id = {s["id"]: s for s in src}
    assert by_id["in-ita1961-115bac-slabs-fy2024-25"]["in_force"] is True
    assert by_id["in-ita1961-115bac-slabs-fy2025-26"]["in_force"] is False
    assert all(s["review_status"].startswith("unreviewed") for s in src)
    assert all(urlparse(s["source_url"]).hostname in corpus.OFFICIAL_HOSTS for s in src)
    assert {s["act"] for s in src} >= {"ITA1961", "ITA2025", "CGST"}
    assert a.get("/v1/research/sources", params={"tax_year": "2025"}).status_code == 422


def test_corpus_loader_rejects_unofficial_or_undated_sources(tmp_path: Path):
    good = {"id": "x", "topic": "t", "section": "1", "title": "t", "text": "t", "source_url": "https://www.gst.gov.in/x",
            "effective_from": "2020-01-01", "review_status": "unreviewed"}
    (tmp_path / "a.json").write_text(json.dumps({"act": "CGST", "entries": [good]}), encoding="utf-8")
    assert corpus.load_dir(tmp_path)[0].effective_to is None
    for bad in ({"source_url": "https://taxblog.example.com/80c"}, {"source_url": "http://www.gst.gov.in/x"},
                {"effective_from": ""}, {"review_status": ""}, {"effective_to": "2019-01-01"}):
        (tmp_path / "a.json").write_text(json.dumps({"act": "CGST", "entries": [{**good, **bad}]}), encoding="utf-8")
        with pytest.raises(corpus.CorpusError):
            corpus.load_dir(tmp_path)
