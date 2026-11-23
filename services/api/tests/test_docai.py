"""DOCAI-B end-to-end tests through the upload pipeline and API.

F-009 classify · F-010/AI-02 extraction · F-011/AI-03/T-003 evidence · F-012/T-002 review routing ·
F-013 near-duplicates/versions · F-014 rename · F-016 language · F-017/AI-10 hints · AI-09 quality.
"""
import pytest
from PIL import ImageFilter

from helpers import invite, new_engagement, new_firm
from taxai.ai import gateway
from taxai.docai import text as textmod
from taxai.docai.fields import values_equal
from taxai.evals.gold import BUILTIN, MULTILINGUAL, indic_font
from test_docai_support import (THRESHOLD, fake_parse_stage, fake_vision, offline_handler, pdf_pages, pdf_words,
                                to_png, upload)

BANK = next(b for b in BUILTIN if b[1] == "bank_statement")
BANNED = ("fraud", "forged", "forgery", "fake", "tamper", "criminal", "illegal", "manipulat")


@pytest.fixture(autouse=True)
def no_tesseract(monkeypatch):
    """Make OCR behaviour deterministic whether or not Tesseract exists on the machine."""
    monkeypatch.setattr(textmod, "tesseract_available", lambda: False)


@pytest.fixture
def firm(app):
    a = new_firm(app)
    e = new_engagement(a)
    return a, e["engagement"]["id"]


def fields_of(a, doc_id) -> dict:
    return {f["field_key"]: f for f in a.get(f"/v1/documents/{doc_id}/fields").json()}


def value(f):
    return {"money": f["value_paise"], "date": f["value_date"]}.get(f["data_type"], f["value_text"])


# ---------------------------------------------------------------- F-009 / AI-01

def test_F009_classification_per_type_with_confidence(firm):
    a, eid = firm
    for fname, dt, _, lines, _ in BUILTIN:
        d = upload(a, eid, fname, pdf_pages([lines]))
        assert d["doc_type"] == dt and d["doc_type_confidence"] >= 0.6, (fname, d)
    ins = a.get(f"/v1/documents/{d['id']}/insight").json()
    assert [(p["page_no"], p["doc_type"]) for p in ins["page_classes"]] == [(1, BUILTIN[-1][1])]
    assert ins["classification"]["method"].startswith("rules") and ins["classification"]["scores"]


def test_AI01_no_file_without_type_or_explicit_unknown(firm):
    a, eid = firm
    d = upload(a, eid, "notes.pdf", pdf_pages([["Minutes of the partners meeting", "Discussed the office move"]]))
    assert d["doc_type"] == "unknown" and d["status"] == "needs_review"
    assert any("could not be determined" in f for f in d["quality_flags"])
    with offline_handler("classify_document", lambda **kw: gateway.AIResult(data={"doc_type": "other", "confidence": 0.85})):
        d2 = upload(a, eid, "letter.pdf", pdf_pages([["Dear Sir, kindly find enclosed our brochure"]]))
    assert d2["doc_type"] == "other"
    # a human-set type is never overridden on reprocessing
    a.patch(f"/v1/documents/{d['id']}", json={"doc_type": "ledger"})
    a.post(f"/v1/documents/{d['id']}/retry")
    assert a.get(f"/v1/documents/{d['id']}").json()["doc_type"] == "ledger"


# ---------------------------------------------------------------- F-010 / F-011 / T-003 / AI-03

def test_F010_F011_T003_field_evidence_opens_correct_page_and_region(firm):
    a, eid = firm
    data = pdf_pages([["Sample Bank Ltd - Statement of Account", "continued overleaf"], BANK[3]])
    d = upload(a, eid, "stmt.pdf", data)
    fs = fields_of(a, d["id"])
    cb = fs["closing_balance"]
    assert cb["value_paise"] == 12345600 and cb["page_no"] == 2 and cb["critical"] and cb["snippet"]
    ev = a.get(f"/v1/evidence/field/{cb['id']}").json()
    assert ev["document_id"] == d["id"] and ev["page_no"] == 2 and ev["bbox"] == cb["bbox"]
    assert ev["page_width"] == pytest.approx(595, abs=1) and ev["image_url"] == f"/v1/documents/{d['id']}/pages/2/image"
    words, _, _ = pdf_words(data, 2)
    x0, y0, x1, y1 = ev["bbox"]
    inside = [w[4] for w in words if x0 - 1 <= (w[0] + w[2]) / 2 <= x1 + 1 and y0 - 1 <= (w[1] + w[3]) / 2 <= y1 + 1]
    assert "1,23,456.00" in inside
    img = a.get(ev["image_url"])
    assert img.status_code == 200 and img.headers["content-type"] == "image/png"
    # every extracted value carries provenance or is null
    for f in fs.values():
        assert f["parser_version"] and f["extractor"]
        assert (value(f) is None) or (f["page_no"] and f["bbox"] and f["snippet"])


def test_T003_transaction_evidence_uses_page_and_bbox(firm):
    a, eid = firm
    rows = {"fakeparse_stmt.pdf": [("2025-04-02", "NEFT SALARY ACME LTD", 5000000, "cr", 15000000),
                                   ("2025-04-05", "UPI RENT", 2500000, "dr", 12500000)]}
    with fake_parse_stage(rows):
        d = upload(a, eid, "fakeparse_stmt.pdf", pdf_pages([BANK[3]]))
    from taxai.db import tenant_session
    from taxai.models import Transaction
    import uuid
    with tenant_session(uuid.UUID(a.firm_id)) as db:
        t = db.query(Transaction).filter_by(document_id=uuid.UUID(d["id"]), row_index=1).one()
        tid = str(t.id)
    ev = a.get(f"/v1/evidence/transaction/{tid}").json()
    assert ev["page_no"] == 1 and ev["snippet"] == "UPI RENT" and ev["amount_paise"] == 2500000
    words, _, _ = pdf_words(pdf_pages([BANK[3]]))
    x0, y0, x1, y1 = ev["bbox"]
    assert {"UPI", "RENT", "25,000.00"} <= {w[4] for w in words if y0 - 1 <= w[1] and w[3] <= y1 + 1}
    assert a.get("/v1/evidence/other/" + tid).status_code == 422


def test_evidence_and_fields_are_tenant_isolated(app, firm):
    a, eid = firm
    d = upload(a, eid, "stmt.pdf", pdf_pages([BANK[3]]))
    fid = next(iter(fields_of(a, d["id"]).values()))["id"]
    b = new_firm(app, "Other Firm")
    assert b.get(f"/v1/documents/{d['id']}/fields").status_code == 404
    assert b.get(f"/v1/evidence/field/{fid}").status_code == 404
    assert b.patch(f"/v1/fields/{fid}", json={"action": "confirm"}).status_code == 404
    assert b.get(f"/v1/documents/{d['id']}/anomalies").status_code == 404
    assert b.get(f"/v1/engagements/{eid}/review-queue").status_code == 404


# ---------------------------------------------------------------- F-012 / T-002

def test_T002_critical_errors_blocked_for_human_review_across_patterns(app):
    """10+ patterns, native and scanned; a scanned page with an OCR misread must not pass automatically."""
    a = new_firm(app)
    patterns = []
    for fname, dt, _, lines, truth in BUILTIN:  # 10 native patterns
        eid = new_engagement(a, client_name=f"Client {fname}")["engagement"]["id"]
        patterns.append((upload(a, eid, fname, pdf_pages([lines])), dt, truth))
    for fname, dt, _, lines, truth in BUILTIN[:3]:  # scanned variants, read by a (fake) vision model
        src = pdf_pages([lines])
        words, w, h = pdf_words(src)
        misread = {"1,23,456.00": "1,28,456.00", "1,12,320.00": "1,12,820.00", "59,000.00": "59,600.00"}
        eid = new_engagement(a, client_name=f"Scan {fname}")["engagement"]["id"]
        with offline_handler("ocr_page", fake_vision(words, w, h, misread)):
            patterns.append((upload(a, eid, fname.replace(".pdf", ".png"), to_png(src)), dt, truth))
    assert len(patterns) >= 12
    wrong_seen = 0
    for d, dt, truth in patterns:
        fs = fields_of(a, d["id"])
        for f in fs.values():
            if f["critical"] and f["confidence"] < THRESHOLD:
                assert f["status"] != "auto", (d["original_filename"], f)  # F-012: never auto-approved
        for k, tv in truth.items():
            f = fs.get(k)
            if f and f["critical"] and not values_equal(f["data_type"], tv, value(f)):
                wrong_seen += 1
                assert f["status"] == "needs_review", (d["original_filename"], f)
        if any(f["critical"] and f["status"] == "needs_review" for f in fs.values()):
            assert a.get(f"/v1/documents/{d['id']}").json()["status"] == "needs_review"
    assert wrong_seen >= 3  # the OCR misreads were extracted ... and every one is held for review
    scanned = [p for p in patterns if p[0]["original_filename"].endswith(".png")]
    for d, _, _ in scanned:
        pages = a.get(f"/v1/documents/{d['id']}/pages").json()
        assert pages[0]["ocr"] is True
        assert any("read by OCR" in (f["review_reason"] or "") for f in fields_of(a, d["id"]).values() if f["critical"])


def test_F012_high_confidence_parser_value_auto_unless_inconsistent(firm):
    a, eid = firm
    lines = BANK[3]
    rows = [("2025-04-02", "NEFT SALARY ACME LTD", 5000000, "cr", 15000000),
            ("2025-04-05", "UPI RENT", 2500000, "dr", 12500000),
            ("2025-04-20", "ATM CASH", 154400, "dr", 12345600)]
    words, _, _ = pdf_words(pdf_pages([lines]))

    def fld(key, paise, txt):
        w = next(x for x in words if x[4] == txt)
        return {"field_key": key, "data_type": "money", "value_paise": paise, "value_text": txt, "confidence": 0.97,
                "critical": True, "page_no": 1, "bbox": w[:4], "snippet": txt}
    ok = {"fakeparse_ok.pdf": [fld("opening_balance", 10000000, "1,00,000.00"), fld("closing_balance", 12345600, "1,23,456.00")]}
    with fake_parse_stage({"fakeparse_ok.pdf": rows}, ok):
        d = upload(a, eid, "fakeparse_ok.pdf", pdf_pages([lines]))
    fs = fields_of(a, d["id"])
    assert fs["opening_balance"]["status"] == "auto" and fs["closing_balance"]["status"] == "auto"
    # same values, but one transaction is missing: totals do not add up -> both balances go to a person
    eid2 = new_engagement(a, client_name="Second")["engagement"]["id"]
    bad = {"fakeparse_bad.pdf": [fld("opening_balance", 10000000, "1,00,000.00"), fld("closing_balance", 12345600, "1,23,456.00")]}
    with fake_parse_stage({"fakeparse_bad.pdf": rows[:2]}, bad):
        d2 = upload(a, eid2, "fakeparse_bad.pdf", pdf_pages([lines]))
    fs2 = fields_of(a, d2["id"])
    assert fs2["closing_balance"]["status"] == "needs_review"
    assert "consistency hint" in fs2["closing_balance"]["review_reason"]
    assert a.get(f"/v1/documents/{d2['id']}").json()["status"] == "needs_review"
    # a cited box that does not contain the value is never auto-approved either
    eid3 = new_engagement(a, client_name="Third")["engagement"]["id"]
    wrong_box = {"fakeparse_box.pdf": [dict(fld("closing_balance", 12345600, "1,23,456.00"),
                                            bbox=next(x for x in words if x[4] == "Sample")[:4])]}
    with fake_parse_stage({}, wrong_box):
        d3 = upload(a, eid3, "fakeparse_box.pdf", pdf_pages([lines]))
    f3 = fields_of(a, d3["id"])["closing_balance"]
    assert f3["status"] == "needs_review" and "evidence region" in f3["review_reason"]


def test_F012_review_queue_and_field_review_actions_are_audited(app, firm):
    a, eid = firm
    # Since the parsers merged, the deterministic bank parser reads these values (0.97) instead of the LLM
    # fallback (0.85). A firm threshold above that keeps every critical value in the review queue, and the
    # statement is summary-only (no transaction table) so nothing but the fields holds it for review.
    import uuid
    from taxai.db import tenant_session
    from taxai.models import Firm
    with tenant_session(uuid.UUID(a.firm_id)) as db:
        f = db.get(Firm, uuid.UUID(a.firm_id))
        f.settings = {**(f.settings or {}), "docai_critical_threshold": 0.99}
    summary_only = [ln for ln in BANK[3] if not ln[:2].isdigit() and not ln.startswith("Date")]
    d = upload(a, eid, "stmt.pdf", pdf_pages([summary_only]))
    queue = a.get(f"/v1/engagements/{eid}/review-queue").json()
    assert queue and queue[0]["critical"] and queue[0]["document"]["id"] == d["id"]
    crit = [q["critical"] for q in queue]
    assert crit == sorted(crit, reverse=True)  # critical first
    fs = fields_of(a, d["id"])
    preparer = invite(app, a, "preparer")
    cb = fs["closing_balance"]
    assert preparer.patch(f"/v1/fields/{cb['id']}", json={"action": "confirm"}).status_code == 403
    assert a.patch(f"/v1/fields/{cb['id']}", json={"action": "correct", "value_text": "1,23,457.00"}).status_code == 422
    r = a.patch(f"/v1/fields/{cb['id']}", json={"action": "correct", "value_text": "1,23,457.00", "reason": "typo in scan"})
    assert r.status_code == 200 and r.json()["value_paise"] == 12345700 and r.json()["status"] == "corrected"
    assert r.json()["bbox"] == cb["bbox"] and r.json()["page_no"] == cb["page_no"]  # evidence link unchanged
    ev = next(x for x in a.get("/v1/audit").json() if x["action"] == "field.corrected")
    assert ev["before"]["value_paise"] == 12345600 and ev["after"]["value_paise"] == 12345700
    assert ev["actor_id"] == a.user_id and ev["before"]["bbox"] == cb["bbox"]
    assert a.patch(f"/v1/fields/{fs['opening_balance']['id']}", json={"action": "confirm"}).json()["status"] == "confirmed"
    assert a.patch(f"/v1/fields/{fs['account_masked']['id']}", json={"action": "reject"}).status_code == 422
    assert a.patch(f"/v1/fields/{fs['account_masked']['id']}",
                   json={"action": "reject", "reason": "masked on statement"}).json()["status"] == "rejected"
    for f in fields_of(a, d["id"]).values():
        if f["status"] == "needs_review":
            a.patch(f"/v1/fields/{f['id']}", json={"action": "confirm"})
    assert a.get(f"/v1/documents/{d['id']}").json()["status"] == "ready"
    # reprocessing keeps the human decisions
    a.post(f"/v1/documents/{d['id']}/retry")
    after = fields_of(a, d["id"])
    assert after["closing_balance"]["status"] == "corrected" and after["closing_balance"]["value_paise"] == 12345700
    assert after["account_masked"]["status"] == "rejected"


def test_F012_threshold_is_configurable_per_firm(firm):
    a, eid = firm
    from taxai.db import tenant_session
    from taxai.models import Firm
    import uuid
    with tenant_session(uuid.UUID(a.firm_id)) as db:
        f = db.get(Firm, uuid.UUID(a.firm_id))
        f.settings = {**f.settings, "docai_critical_threshold": 0.5}
    d = upload(a, eid, "stmt.pdf", pdf_pages([BANK[3]]))
    fs = fields_of(a, d["id"])
    assert fs["closing_balance"]["status"] == "auto"  # 0.85 native-located value now clears 0.5
    assert a.get(f"/v1/documents/{d['id']}/insight").json()["routing"]["threshold"] == 0.5


# ---------------------------------------------------------------- AI-09 quality / OCR

def test_AI09_quality_flags_with_reasons(firm):
    a, eid = firm
    text = [f"01/04/2025 NEFT CREDIT SALARY ACME LTD {i * 1000 + 12345:,}.00 1,23,456.00" for i in range(30)]
    src = pdf_pages([["Statement of Account"] + text])
    cases = {
        "blank.pdf": (pdf_pages([BANK[3], []]), "blank_page", "Page 2 appears to be blank"),
        "rotated.pdf": (pdf_pages([BANK[3]], rotate={0: 90}), "rotated", "rotated by 90°"),
        "missing.pdf": (pdf_pages([["Statement of Account", "Page 1 of 3"], ["Page 3 of 3"]]), "missing_pages",
                        "page(s) 2 are missing"),
        "blurred.png": (to_png(src, transform=lambda im: im.filter(ImageFilter.GaussianBlur(3))), "blurred", "looks blurred"),
        "lowres.png": (to_png(src, transform=lambda im: im.resize((300, 420))), "low_resolution", "pixels"),
        "sideways.png": (to_png(src, transform=lambda im: im.rotate(90, expand=True)), "rotated", "rotated by 90°"),
    }
    for name, (data, code, reason) in cases.items():
        d = upload(a, eid, name, data)
        ins = a.get(f"/v1/documents/{d['id']}/insight").json()
        assert code in {q["code"] for q in ins["quality"]}, (name, ins["quality"])
        assert any(reason in f for f in d["quality_flags"]), (name, d["quality_flags"])
    sharp = upload(a, eid, "sharp.png", to_png(src))
    codes = {q["code"] for q in a.get(f"/v1/documents/{sharp['id']}/insight").json()["quality"]}
    assert not codes & {"blurred", "low_resolution", "rotated", "blank_page"}, codes


def test_ocr_unavailable_is_flagged_not_invented(firm):
    a, eid = firm
    d = upload(a, eid, "scan.png", to_png(pdf_pages([BANK[3]])))
    assert d["status"] == "needs_review"
    assert any(f.startswith("OCR unavailable") for f in d["quality_flags"])
    fs = fields_of(a, d["id"])
    assert all(value(f) is None for f in fs.values())  # no text -> no values


def test_vision_ocr_words_are_persisted_with_boxes(firm):
    a, eid = firm
    src = pdf_pages([BANK[3]])
    words, w, h = pdf_words(src)
    with offline_handler("ocr_page", fake_vision(words, w, h)):
        d = upload(a, eid, "scan.png", to_png(src))
    page = a.get(f"/v1/documents/{d['id']}/pages/1").json()
    assert page["ocr"] is True and "Closing Balance" in page["text"]
    assert page["width"] == pytest.approx(w, rel=0.01)
    assert a.get(f"/v1/documents/{d['id']}/insight").json()["ocr"]["engine"] == "vision"
    cb = fields_of(a, d["id"])["closing_balance"]
    assert cb["value_paise"] == 12345600 and cb["status"] == "needs_review"


# ---------------------------------------------------------------- F-016

@pytest.mark.skipif(indic_font() is None, reason="no font for Indian scripts on this machine")
def test_F016_document_language_detected_and_extracted(firm):
    a, eid = firm
    for fname, dt, lang, lines, truth in MULTILINGUAL:
        d = upload(a, eid, fname, pdf_pages([lines], fontfile=indic_font()))
        assert d["language"] == lang and d["doc_type"] == dt, (fname, d)
        fs = fields_of(a, d["id"])
        assert fs["closing_balance"]["value_paise"] == __import__("taxai.docai.fields", fromlist=["x"]).parse_money(
            truth["closing_balance"])
    summ = a.get(f"/v1/engagements/{eid}/document-summary").json()
    assert {"hi", "mr", "ta", "gu"} <= set(summ["by_language"])


# ---------------------------------------------------------------- F-013

def test_F013_near_duplicate_held_until_resolved_never_double_posted(firm):
    a, eid = firm
    rows = [("2025-04-02", "NEFT SALARY ACME LTD", 5000000, "cr", 15000000),
            ("2025-04-05", "UPI RENT", 2500000, "dr", 12500000)]
    first = pdf_pages([BANK[3]])
    rescan = pdf_pages([BANK[3]], metadata={"producer": "Scanner 2", "title": "re-export"})  # different bytes
    assert first != rescan
    with fake_parse_stage({"fakeparse_a.pdf": rows, "fakeparse_b.pdf": rows}):
        d1 = upload(a, eid, "fakeparse_a.pdf", first)
        d2 = upload(a, eid, "fakeparse_b.pdf", rescan)
        assert d2["duplicate_of"] == d1["id"] and d2["status"] == "needs_review"
        assert any("Near-duplicate" in f for f in d2["quality_flags"])
        assert _superseded(a, d2["id"]) == {True} and _superseded(a, d1["id"]) == {False}
        summ = a.get(f"/v1/engagements/{eid}/document-summary").json()
        assert summ["duplicates"][0]["relation"] == "near_duplicate"
        r = a.post(f"/v1/documents/{d2['id']}/resolve-duplicate", json={"action": "keep_both"})
        assert r.status_code == 200
        d2b = a.get(f"/v1/documents/{d2['id']}").json()
        assert d2b["duplicate_of"] is None and _superseded(a, d2["id"]) == {False}
        assert not any("Near-duplicate" in f for f in d2b["quality_flags"])


def test_F013_revised_version_supersedes_old_transactions(firm):
    a, eid = firm
    old_rows = [("2025-04-02", "NEFT SALARY ACME LTD", 5000000, "cr", 15000000)]
    new_rows = old_rows + [("2025-04-28", "IMPS REFUND", 100000, "cr", 15100000)]
    old = pdf_pages([BANK[3][:6] + ["02/04/2025 NEFT SALARY ACME LTD 50,000.00 1,50,000.00", "Closing Balance: 1,50,000.00"]])
    new = pdf_pages([BANK[3][:6] + ["02/04/2025 NEFT SALARY ACME LTD 50,000.00 1,50,000.00",
                                    "28/04/2025 IMPS REFUND 1,000.00 1,51,000.00", "Revised statement issued 30/04/2025",
                                    "Closing Balance: 1,51,000.00"]])
    with fake_parse_stage({"fakeparse_old.pdf": old_rows, "fakeparse_new.pdf": new_rows}):
        d1 = upload(a, eid, "fakeparse_old.pdf", old)
        d2 = upload(a, eid, "fakeparse_new.pdf", new)
        ins = a.get(f"/v1/documents/{d2['id']}/insight").json()
        assert d2["duplicate_of"] == d1["id"], ins["similar"]
        assert ins["similar"][0]["relation"] == "version_candidate" and ins["similar"][0]["period"] == "2025-04"
        assert any("Possible revised version" in f for f in d2["quality_flags"])
        assert _superseded(a, d2["id"]) == {True}  # held, not posted beside the old one
        a.post(f"/v1/documents/{d2['id']}/resolve-duplicate", json={"action": "supersede"})
        d2b = a.get(f"/v1/documents/{d2['id']}").json()
        assert d2b["version_of"] == d1["id"] and d2b["duplicate_of"] is None
        assert _superseded(a, d1["id"]) == {True} and _superseded(a, d2["id"]) == {False}
        summ = a.get(f"/v1/engagements/{eid}/document-summary").json()
        assert summ["versions"] == [{"document_id": d2["id"], "name": d2b["generated_name"], "version_of": d1["id"]}]


def _superseded(a, doc_id) -> set:
    import uuid
    from taxai.db import tenant_session
    from taxai.models import Transaction
    with tenant_session(uuid.UUID(a.firm_id)) as db:
        return {t.superseded for t in db.query(Transaction).filter_by(document_id=uuid.UUID(doc_id))}


def test_F013_different_period_statements_are_not_duplicates(firm):
    a, eid = firm
    d1 = upload(a, eid, "apr.pdf", pdf_pages([BANK[3]]))
    may = [l.replace("01/04/2025 to 30/04/2025", "01/05/2025 to 31/05/2025").replace("/04/2025", "/05/2025") for l in BANK[3]]
    d2 = upload(a, eid, "may.pdf", pdf_pages([may]))
    assert d1["duplicate_of"] is None and d2["duplicate_of"] is None


# ---------------------------------------------------------------- F-014

def test_F014_generated_name_original_preserved_and_editable(firm):
    a, eid = firm
    d1 = upload(a, eid, "IMG_2041 scan.pdf", pdf_pages([BANK[3]]))
    assert d1["original_filename"] == "IMG_2041 scan.pdf"
    assert d1["generated_name"] == "FY2025-26_Ravi-Kumar_bank-statement_2025-04_01.pdf"
    # a second account's statement for the same month: same name pattern, next sequence, not a "version"
    other = [l.replace("50100123456789", "50100999988887") for l in BANK[3]]
    d2 = upload(a, eid, "another.pdf", pdf_pages([other]))
    assert d2["duplicate_of"] is None
    assert d2["generated_name"] == "FY2025-26_Ravi-Kumar_bank-statement_2025-04_02.pdf"
    r = a.patch(f"/v1/documents/{d1['id']}", json={"generated_name": "Ravi April statement.pdf"})
    assert r.json()["generated_name"] == "Ravi April statement.pdf"
    a.post(f"/v1/documents/{d1['id']}/retry")
    d1b = a.get(f"/v1/documents/{d1['id']}").json()
    assert d1b["generated_name"] == "Ravi April statement.pdf" and d1b["original_filename"] == "IMG_2041 scan.pdf"
    idx = a.get(f"/v1/engagements/{eid}/document-summary").json()["index"]
    assert {i["document_id"] for i in idx} >= {d1["id"]}


# ---------------------------------------------------------------- F-017 / AI-10

def test_F017_tamper_hints_informational_never_fraud(firm):
    import pymupdf as fitz
    a, eid = firm
    doc = fitz.open(stream=pdf_pages([BANK[3]]), filetype="pdf")
    doc.set_metadata({"producer": "iLovePDF", "creationDate": "D:20250501000000", "modDate": "D:20250610000000"})
    edited = _incremental(doc.tobytes())
    rows = [("2025-04-02", "NEFT SALARY ACME LTD", 5000000, "cr", 15000000),
            ("2025-04-05", "UPI RENT", 2500000, "dr", 12000000),       # should be 1,25,000.00
            ("2025-04-20", "ATM CASH", 154400, "dr", 12345600)]
    with fake_parse_stage({"fakeparse_t.pdf": rows}):
        d = upload(a, eid, "fakeparse_t.pdf", edited)
    out = a.get(f"/v1/documents/{d['id']}/anomalies").json()
    codes = {h["code"] for h in out["hints"]}
    assert {"running_balance", "incremental_save", "editing_tool", "modified_after_creation"} <= codes, codes
    assert out["informational"] is True and "not findings" in out["disclaimer"]
    for h in out["hints"]:
        assert h["severity"] == "info"
        low = h["message"].lower()
        assert not any(b in low for b in BANNED), h["message"]
    rb = next(h for h in out["hints"] if h["code"] == "running_balance")
    assert rb["page_no"] == 1 and rb["bbox"] and "₹1,25,000.00" in rb["message"]


def _incremental(base: bytes) -> bytes:
    """Append an incremental update (a later edit) to a PDF."""
    import os
    import tempfile
    import pymupdf as fitz
    fd, path = tempfile.mkstemp(suffix=".pdf")
    os.close(fd)
    with open(path, "wb") as fh:
        fh.write(base)
    d = fitz.open(path)
    d[0].insert_text((300, 500), "1,99,000.00", fontsize=10, fontname="cour")
    d.saveIncr()
    d.close()
    with open(path, "rb") as fh:
        data = fh.read()
    os.remove(path)
    return data


def test_F017_font_inconsistency_and_period_outlier(firm):
    a, eid = firm
    lines = ["SALARY SLIP", "Pay Period: April 2025"] + [f"Allowance {i}: {1000 + i:,}.00" for i in range(10)] + \
            ["Gross Earnings: 1,04,166.00", "Total Deductions: 14,166.00", "Net Pay: 90,000.00"]
    for i, m in enumerate(["January", "February", "March"]):
        upload(a, eid, f"slip{i}.pdf", pdf_pages([[l.replace("April", m) for l in lines]]))
    odd = [l.replace("90,000.00", "9,00,000.00").replace("1,04,166.00", "9,14,166.00") for l in lines]
    d = upload(a, eid, "slip_odd.pdf", pdf_pages([odd], fonts={(0, len(odd) - 1): "cour"}))
    hints = a.get(f"/v1/documents/{d['id']}/anomalies").json()["hints"]
    codes = {h["code"] for h in hints}
    assert "font_inconsistency" in codes and "period_outlier" in codes, codes
    fi = next(h for h in hints if h["code"] == "font_inconsistency")
    assert fi["details"]["odd_font"] != fi["details"]["majority_font"] and fi["bbox"]


def test_document_summary_counts(firm):
    a, eid = firm
    upload(a, eid, "stmt.pdf", pdf_pages([BANK[3]]))
    upload(a, eid, "form16.pdf", pdf_pages([BUILTIN[1][3]]))
    s = a.get(f"/v1/engagements/{eid}/document-summary").json()
    assert s["total"] == 2 and s["by_type"] == {"bank_statement": 1, "form16": 1}
    assert s["critical_fields_needing_review"] >= 1 and s["by_status"].get("needs_review") == 2
    assert [i["doc_type"] for i in s["index"]] == ["bank_statement", "form16"]
