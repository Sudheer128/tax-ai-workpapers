"""DOCAI-B pure-logic tests (no HTTP): parsing, F-016 language, AI-02/AI-03 extraction & evidence,
AI-01 classification, F-013 similarity, F-014 naming, AI-09 page numbering, F-017 hint wording."""
import sys
import types
from datetime import date

import pytest

from taxai.ai import gateway
from taxai.docai import anomalies, classify, naming, similarity
from taxai.docai import text as textmod
from taxai.docai.extract import citation_valid, llm_extract, locate, text_in_bbox
from taxai.docai.fields import parse_date, parse_money, spec
from taxai.docai.quality import missing_pages
from taxai.evals.gold import BUILTIN, indic_font
from test_docai_support import offline_handler, pages_of, pdf_pages

FIRM = __import__("uuid").uuid4()
STATEMENT = ["Sample Bank Ltd - Statement of Account", "Account Number: 50100123456789",
             "Statement Period: 01/04/2025 to 30/04/2025", "Opening Balance: 1,00,000.00",
             "Closing Balance: 1,23,456.00", "PAN: ABCPK1234F"]


# ---------------------------------------------------------------- money / dates

@pytest.mark.parametrize("raw,paise", [
    ("1,23,456.78", 12345678), ("₹ 1,23,456.78", 12345678), ("Rs.500", 50000), ("INR 12,000", 1200000),
    ("(1,000.00)", -100000), ("-250.5", -25050), ("१,२३,४५६.००", 12345600), ("1,23,456.00 Cr", 12345600),
    ("12.3.4", None), ("abc", None), ("", None), (None, None), ("1,23,456.789", None),
])
def test_money_parsed_with_decimal_to_paise(raw, paise):
    assert parse_money(raw) == paise


@pytest.mark.parametrize("raw,d", [("31/03/2026", date(2026, 3, 31)), ("01-04-2025", date(2025, 4, 1)),
                                   ("2025-04-01", date(2025, 4, 1)), ("31 Mar 2026", date(2026, 3, 31)),
                                   ("5-September-2025", date(2025, 9, 5)), ("31/02/2026", None), ("soon", None)])
def test_dates_day_first(raw, d):
    assert parse_date(raw) == d


# ---------------------------------------------------------------- F-016 language / script detection

@pytest.mark.parametrize("txt,lang", [
    ("Statement of Account Opening Balance", "en"),
    ("खाता विवरण यह आपके खाते का विवरण है और शेष राशि", "hi"),
    ("हा आपल्या खात्याचा उतारा आहे आणि शिल्लक रक्कम", "mr"),
    ("வங்கி கணக்கு அறிக்கை", "ta"), ("બેંક સ્ટેટમેન્ટ", "gu"), ("ব্যাংক বিবৃতি হিসাব", "bn"),
    ("বেংকৰ হিচাপ বিৱৰণ", "as"), ("ਬੈਂਕ ਸਟੇਟਮੈਂਟ", "pa"), ("బ్యాంక్ స్టేట్‌మెంట్", "te"),
    ("ಬ್ಯಾಂಕ್ ಹೇಳಿಕೆ", "kn"), ("ബാങ്ക് സ്റ്റേറ്റ്മെന്റ്", "ml"), ("بینک اسٹیٹمنٹ", "ur"),
])
def test_F016_language_detection_indian_scripts(txt, lang):
    assert textmod.detect_language(txt)[0] == lang


def test_F016_mixed_english_and_regional_is_regional():
    lang, d = textmod.detect_language("Account Statement Opening Balance Closing Balance खाता विवरण शेष राशि")
    assert lang == "hi" and d["mixed"] is True and set(d["scripts"]) == {"Latin", "Devanagari"}
    assert textmod.detect_language("12345 ...")[0] == "und"


# ---------------------------------------------------------------- AI-03 evidence locator / AI-02 no invented values

def test_AI03_locate_quote_returns_page_and_region_containing_value():
    pages = pages_of(pdf_pages([["Cover page"], STATEMENT]))
    hit = locate("Closing Balance: 1,23,456.00", pages)
    assert hit and hit[0]["page_no"] == 2
    page, idx = hit
    assert [page["words"][i][4] for i in idx] == ["Closing", "Balance:", "1,23,456.00"]
    assert locate("Closing Balance: 9,99,999.00", pages) is None
    assert locate("closing   balance 1,23,456.00", pages)  # spacing / case insensitive, characters exact


def _handler(fields):
    return lambda system, messages, schema, documents: gateway.AIResult(data={"fields": fields})


def test_AI02_value_requires_verbatim_quote_found_in_document():
    pages = pages_of(pdf_pages([STATEMENT]))
    lying = [{"field_key": "closing_balance", "value": "9,99,999.00", "quote": "Closing Balance: 9,99,999.00", "page_no": 1},
             {"field_key": "opening_balance", "value": "2,00,000.00", "quote": "Opening Balance: 1,00,000.00", "page_no": 1},
             {"field_key": "account_masked", "value": None, "quote": None, "page_no": None}]
    with offline_handler("extract_fields", _handler(lying)):
        out = {f["field_key"]: f for f in llm_extract(FIRM, "bank_statement", pages,
                                                         ["closing_balance", "opening_balance", "account_masked"])}
    # invented quote -> null; value that disagrees with its quote -> null; nothing found -> null
    for k in ("closing_balance", "opening_balance", "account_masked"):
        assert out[k]["value_paise"] is None and out[k]["value_text"] is None and out[k]["confidence"] == 0
    assert "not found" in out["closing_balance"]["note"] and "not supported" in out["opening_balance"]["note"]


def test_AI02_AI03_located_value_is_read_from_source_words_with_citation_hit():
    pages = pages_of(pdf_pages([["Cover"], STATEMENT]))
    good = [{"field_key": "closing_balance", "value": "123456", "quote": "Closing Balance: 1,23,456.00", "page_no": 2}]
    with offline_handler("extract_fields", _handler(good)):
        f = llm_extract(FIRM, "bank_statement", pages, ["closing_balance"])[0]
    # the model said "123456"; the stored value is re-read from the document words (paise, Decimal)
    assert f["value_paise"] == 12345600 and f["value_text"] == "1,23,456.00" and f["page_no"] == 2
    assert citation_valid("money", f["value_text"], f["value_paise"], None, pages[1], f["bbox"])
    assert "1,23,456.00" in text_in_bbox(pages[1], f["bbox"]) and f["critical"] and f["confidence"] < 0.9


def test_T011_extraction_prompt_is_redacted_and_restored():
    pages = pages_of(pdf_pages([STATEMENT]))
    seen = {}

    def spy(system, messages, schema, documents):
        import re
        seen["text"] = messages[0]["content"]
        ph = re.search(r"Account Number: (\[ACCOUNT_\d+\])", seen["text"]).group(1)
        return gateway.AIResult(data={"fields": [
            {"field_key": "account_masked", "value": ph, "quote": f"Account Number: {ph}", "page_no": 1}]})
    with offline_handler("extract_fields", spy):
        f = llm_extract(FIRM, "bank_statement", pages, ["account_masked"])[0]
    assert "50100123456789" not in seen["text"] and "ABCPK1234F" not in seen["text"]
    assert f["value_text"] == "50100123456789" and f["bbox"]


def test_AI02_offline_extractor_on_all_builtin_patterns():
    for fname, dt, _, lines, truth in BUILTIN:
        pages = pages_of(pdf_pages([lines]))
        keys = [s for s in truth if spec(dt, s)]
        got = {f["field_key"]: f for f in llm_extract(FIRM, dt, pages, keys)}
        for k, v in truth.items():
            sp = spec(dt, k)
            val = {"money": got[k]["value_paise"], "date": got[k]["value_date"]}.get(sp.data_type, got[k]["value_text"])
            from taxai.docai.fields import values_equal
            assert values_equal(sp.data_type, v, val), (fname, k, got[k])


# ---------------------------------------------------------------- AI-01 classification

def test_AI01_rules_classify_each_builtin_type():
    for fname, dt, _, lines, _ in BUILTIN:
        r = classify.classify("\n".join(lines), fname, use_ai=False)
        assert r["doc_type"] == dt and r["confidence"] >= classify.ACCEPT, (fname, r)


def test_AI01_low_confidence_is_explicit_unknown_never_silent_guess():
    r = classify.classify("Minutes of the meeting held on Monday", "notes.pdf", firm_id=FIRM)
    assert r["doc_type"] == "unknown" and r["ai"] is not None  # AI asked, abstained -> explicit unknown
    with offline_handler("classify_document", lambda **kw: gateway.AIResult(data={"doc_type": "other", "confidence": 0.8})):
        r = classify.classify("Minutes of the meeting held on Monday", "notes.pdf", firm_id=FIRM)
    assert r["doc_type"] == "other" and "ai" in r["method"]
    with offline_handler("classify_document", lambda **kw: gateway.AIResult(data={"doc_type": "invoice", "confidence": 0.4})):
        assert classify.classify("Minutes", "notes.pdf", firm_id=FIRM)["doc_type"] == "unknown"


def test_AI01_ambiguous_document_gets_lower_confidence():
    both = "Tax Invoice Invoice No 1 Salary Slip Net Pay"
    best, conf = classify.confidence_of(classify.rule_scores(both))
    assert conf < classify.confidence_of(classify.rule_scores("Tax Invoice Invoice No 1 HSN"))[1]


def test_AI01_parser_detect_scores_are_combined(monkeypatch):
    fake = types.ModuleType("taxai.parsers.registry")
    fake.detect = lambda filename, mime, data, pages: [("gstr2b", 0.9), ("nonsense", 1.0)]
    monkeypatch.setitem(sys.modules, "taxai.parsers.registry", fake)
    r = classify.classify("ITC table", "x.json", use_ai=False)
    assert r["doc_type"] == "gstr2b" and r["parser_scores"] == {"gstr2b": 0.9} and r["method"] == "rules+parsers"


def test_AI01_page_classes_kept_for_mixed_bundle():
    pcs = classify.page_classes([{"page_no": 1, "text": "FORM NO. 16 Certificate under section 203"},
                                 {"page_no": 2, "text": "SALARY SLIP Net Pay 90,000.00"}, {"page_no": 3, "text": ""}])
    assert [p["doc_type"] for p in pcs] == ["form16", "salary_slip", "unknown"]


# ---------------------------------------------------------------- F-013 similarity / F-014 naming / AI-09 numbering

def test_F013_minhash_separates_near_duplicates_from_other_documents():
    a = " ".join(STATEMENT * 3) + " UPI RENT 25,000.00 NEFT SALARY 50,000.00 ATM CASH 1,544.00"
    b = a.replace("ATM CASH 1,544.00", "ATM CASH 1,545.00")
    c = " ".join(BUILTIN[1][3])
    assert similarity.jaccard_estimate(similarity.minhash(a), similarity.minhash(a)) == 1.0
    assert similarity.jaccard_estimate(similarity.minhash(a), similarity.minhash(b)) >= 0.7
    assert similarity.jaccard_estimate(similarity.minhash(a), similarity.minhash(c)) < 0.2


def test_F013_identifiers_keep_different_accounts_apart():
    a = similarity.identifiers("Account Number: 50100123456789 PAN ABCPK1234F")
    b = similarity.identifiers("Account Number: 50100999988887 PAN XYZPK9999Q")
    assert len(a) == 2 and "50100123456789" not in "".join(a)  # stored as salted hashes only
    assert not similarity.same_party(a, b) and similarity.same_party(a, a) and similarity.same_party(a, [])


def test_period_detection():
    assert textmod.detect_period("Statement Period: 01/04/2025 to 30/04/2025")["key"] == "2025-04"
    assert textmod.detect_period("From 01-04-2025 to 31-03-2026")["key"] == "FY2025-26"
    assert textmod.detect_period("Assessment Year 2026-27")["key"] == "FY2025-26"
    assert textmod.detect_period("Pay Period: April 2025")["key"] == "2025-04"
    assert textmod.detect_period("nothing here") is None


def test_F014_name_format_and_sequence():
    p = naming.prefix("2025-26", "Ravi Kumar & Sons", "bank_statement", "2025-04")
    assert p == "FY2025-26_Ravi-Kumar-Sons_bank-statement_2025-04"
    n = naming.build(p, 1, "My Scan.PDF")
    assert n == "FY2025-26_Ravi-Kumar-Sons_bank-statement_2025-04_01.pdf" and naming.seq_of(n, p) == 1
    assert naming.seq_of("renamed.pdf", p) is None


def test_AI09_missing_pages_from_page_x_of_y():
    pages = [{"page_no": 1, "text": "Page 1 of 3"}, {"page_no": 2, "text": "Page 3 of 3"}]
    (iss,) = missing_pages(pages, 2)
    assert iss["code"] == "missing_pages" and "page(s) 2 are missing" in iss["reason"] and iss["needs_review"]
    assert missing_pages([{"page_no": 1, "text": "Page 1 of 1"}], 1) == []


# ---------------------------------------------------------------- F-017 hints: informational wording

def test_F017_hints_never_assert_fraud():
    with pytest.raises(ValueError):
        anomalies.hint("x", "This statement is fraudulent")
    with pytest.raises(ValueError):
        anomalies.hint("x", "Document was tampered with")
    rows = [{"row_index": i, "txn_date": date(2025, 4, d), "amount_paise": a, "direction": dr, "balance_paise": b,
             "page_no": 1, "bbox": None}
            for i, (d, a, dr, b) in enumerate([(1, 0, "cr", 10000000), (5, 500000, "cr", 10500000),
                                              (3, 100000, "dr", 10500000)])]
    hints = (anomalies.running_balance(rows) + anomalies.date_order(rows) +
             anomalies.arithmetic("bank_statement", {"opening_balance": {"value_paise": 10000000},
                                                     "closing_balance": {"value_paise": 99999900}}, rows) +
             anomalies.pdf_structure({"kind": "pdf", "is_incremental": True, "eof_count": 2,
                                      "metadata": {"producer": "iLovePDF", "creationDate": "D:20250101",
                                                   "modDate": "D:20250301"}}) +
             anomalies.period_outliers("salary_slip", {"net_pay": {"value_paise": 900000000}},
                                       {"net_pay": [("a", 9000000), ("b", 9100000), ("c", 8900000), ("d", 9050000)]}))
    codes = {h["code"] for h in hints}
    assert {"running_balance", "date_order", "totals", "incremental_save", "editing_tool",
            "modified_after_creation", "period_outlier"} <= codes
    for h in hints:
        assert h["severity"] == "info"
        assert any(w in h["message"].lower() for w in ("verify", "confirm", "compare"))
        assert not anomalies._BANNED.search(h["message"])
    assert "₹1,00,000.00" in anomalies.rupees(10000000)


@pytest.mark.skipif(indic_font() is None, reason="no font for Indian scripts on this machine")
def test_F016_indic_pdf_text_layer_round_trip():
    data = pdf_pages([["खाता विवरण", "प्रारंभिक शेष: 50,000.00"]], fontfile=indic_font())
    pages = pages_of(data)
    assert textmod.detect_language(pages[0]["text"])[0] == "hi"
    assert locate("प्रारंभिक शेष: 50,000.00", pages)
