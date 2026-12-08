"""Pure engine tests (no DB): F-019 / AI-07, T-004, T-012, F-021 and F-028 rule behaviour."""
import json
import random
from decimal import Decimal

import pytest

from taxai.recon import engine, rulepacks, samples
from taxai.recon.money import fmt_inr, parse_rupees

BANK_RULES = {"name": "bank_vs_books", "left_label": "bank", "right_label": "books", "direction": "opposite",
              "amount_tolerance_paise": 0, "date_window_days": 3, "mismatch_keys": ["reference"],
              "mismatch_date_window_days": 10, "missing_left_kind": "missing_in_books",
              "missing_right_kind": "missing_in_bank"}


def _rows(rows, prefix):
    out = []
    for i, r in enumerate(rows):
        r = dict(r)
        r["id"] = f"{prefix}{i}"
        r["date"] = r.pop("txn_date")
        r["period"] = (r.pop("extra", None) or {}).get("tax_period")
        r.pop("account_code", None)
        out.append(r)
    return out


def _no_floats(obj):
    if isinstance(obj, float):
        raise AssertionError(f"float found: {obj}")
    if isinstance(obj, dict):
        for v in obj.values():
            _no_floats(v)
    if isinstance(obj, list):
        for v in obj:
            _no_floats(v)


def _pack_leg(kind, leg=0, code="IN-ITA1961-FY2025-26"):
    content = next(p for p in rulepacks.read_files() if p["code"] == code)
    return rulepacks.leg_rules(content, content["kinds"][kind]["legs"][leg])


# ---------------------------------------------------------------- money

def test_money_parsing_indian_format_never_float():
    assert parse_rupees("1,23,456.78") == 12345678
    assert parse_rupees("₹ 5,90,000") == 59000000
    assert parse_rupees("(1,234.50)") == -123450
    assert parse_rupees("1,234.00 Dr") == -123400
    assert parse_rupees("Rs. 0.5") == 50
    assert parse_rupees("") is None
    with pytest.raises(ValueError):
        parse_rupees("12abc")
    assert fmt_inr(12345678) == "₹1,23,456.78"
    assert fmt_inr(-59000) == "-₹590.00"
    assert fmt_inr(1_00_00_000_00) == "₹1,00,00,000.00"


def test_F019_floats_rejected_for_money_and_rules():
    with pytest.raises(TypeError):
        engine.match([{"id": "a", "date": "2025-04-01", "amount_paise": 100.5}], [], BANK_RULES)
    with pytest.raises(ValueError):
        engine.match([], [], {**BANK_RULES, "amount_tolerance_paise": 1.5})
    # integral Decimal is accepted
    r = engine.match([{"id": "a", "date": "2025-04-01", "amount_paise": Decimal("100"), "direction": "cr"}],
                     [{"id": "b", "date": "2025-04-01", "amount_paise": 100, "direction": "dr"}], BANK_RULES)
    assert r.summary["matched_exact"] == 1


# ---------------------------------------------------------------- F-019 passes

def test_F019_exact_tolerance_mismatch_and_missing():
    res = engine.match(_rows(samples.bank_rows(), "b"), _rows(samples.ledger_rows(), "l"), BANK_RULES)
    d = res.to_dict()
    _no_floats(d)
    types = {(m.left_id, m.right_id): m.match_type for m in res.matches}
    assert types[("b0", "l0")] == "exact" and types[("b1", "l1")] == "exact"
    assert types[("b3", "l3")] == "tolerance"  # rent: one day apart, within ±3
    kinds = sorted(e.kind for e in res.exceptions)
    assert kinds == ["ambiguous_match", "ambiguous_match", "amount_mismatch", "missing_in_bank", "missing_in_books"]
    mm = next(e for e in res.exceptions if e.kind == "amount_mismatch")
    assert (mm.left_id, mm.right_id, mm.amount_paise) == ("b2", "l2", 8_100_000)
    assert "₹81,000.00" in mm.explanation and "R1004556" in mm.explanation
    s = res.summary
    assert s["left"]["count"] == 7 and s["right"]["count"] == 7
    assert s["matched"] == 3 and s["exceptions"] == 5
    # net movement from the bank's point of view; books flipped by the 'opposite' rule
    assert s["left"]["net_paise"] == 11_800_000 - 4_720_000 + 59_000_000 - 3_500_000 + 5_000_000 - 59_000
    assert s["difference_paise"] == s["left"]["net_paise"] - s["right"]["net_paise"]


def test_F019_direction_rule_opposite():
    left = [{"id": "a", "date": "2025-04-01", "amount_paise": 50_000, "direction": "cr"}]
    same_dir = [{"id": "b", "date": "2025-04-01", "amount_paise": 50_000, "direction": "cr"}]
    res = engine.match(left, same_dir, BANK_RULES)
    assert res.summary["matched"] == 0  # bank deposit cannot match a books credit to bank
    res = engine.match(left, same_dir, {**BANK_RULES, "direction": "same"})
    assert res.summary["matched"] == 1


# ---------------------------------------------------------------- T-012 near matches

def test_T012_near_matches_window_and_amounts():
    rules = {**BANK_RULES, "amount_tolerance_paise": 100, "mismatch_keys": []}
    left = [
        {"id": "L1", "date": "2025-06-05", "amount_paise": 1_00_000_00, "direction": "cr", "description": "NEFT ACME"},
        {"id": "L2", "date": "2025-06-10", "amount_paise": 5_00_000_00, "direction": "cr", "description": "RTGS BETA"},
        {"id": "L3", "date": "2025-06-01", "amount_paise": 2_000_00, "direction": "cr", "description": "UPI GAMMA"},
    ]
    right = [
        {"id": "R1", "date": "2025-06-07", "amount_paise": 1_00_000_00, "direction": "dr", "description": "Acme"},
        {"id": "R2", "date": "2025-06-08", "amount_paise": 1_00_000_50, "direction": "dr", "description": "Acme Ltd"},
        {"id": "R3", "date": "2025-06-14", "amount_paise": 5_00_000_00, "direction": "dr", "description": "Beta"},
        {"id": "R4", "date": "2025-06-02", "amount_paise": 2_000_50, "direction": "dr", "description": "Gamma"},
    ]
    res = engine.match(left, right, rules)
    by_left = {e.left_id: e for e in res.exceptions if e.left_id}
    # L1: two candidates inside ±3 days and ₹1 tolerance -> ambiguous, never auto-picked
    amb = by_left["L1"]
    assert amb.kind == "ambiguous_match" and amb.severity in ("medium", "high", "critical")
    assert [c["txn_id"] for c in amb.candidates] == ["R1", "R2"]  # ranked: exact amount first
    assert amb.candidates[1]["diff_paise"] == -50 and amb.candidates[0]["date_diff_days"] == 2
    assert "Not auto-matched" in amb.explanation
    assert not any(m.left_id == "L1" for m in res.matches)
    # L2 vs R3: same amount but 4 days apart, outside the ±3 window -> both unmatched, with a suggestion
    miss = by_left["L2"]
    assert miss.kind == "missing_in_books" and "±3 day(s)" in miss.explanation
    assert miss.candidates and miss.candidates[0]["txn_id"] == "R3"
    assert any(e.right_id == "R3" and e.kind == "missing_in_bank" for e in res.exceptions)
    # L3 vs R4: 50 paise apart, 1 day apart -> tolerance match with the difference explained
    m = next(m for m in res.matches if m.left_id == "L3")
    assert (m.right_id, m.match_type, m.diff_paise, m.date_diff_days) == ("R4", "tolerance", -50, 1)
    assert "₹0.50" in m.explanation and "1 day(s)" in m.explanation
    # R1/R2 are covered by the ambiguous exception, not double-reported as missing
    assert not any(e.right_id in ("R1", "R2") for e in res.exceptions)

    # The window is configurable: ±5 days resolves L2 <-> R3 as a tolerance match.
    res5 = engine.match(left, right, {**rules, "date_window_days": 5})
    assert any(m.left_id == "L2" and m.right_id == "R3" for m in res5.matches)


def test_T012_identical_duplicates_on_one_side_are_ambiguous():
    left = [{"id": "L", "date": "2025-07-01", "amount_paise": 2_500_000, "direction": "cr"}]
    right = [{"id": "R1", "date": "2025-07-01", "amount_paise": 2_500_000, "direction": "dr"},
             {"id": "R2", "date": "2025-07-01", "amount_paise": 2_500_000, "direction": "dr"}]
    res = engine.match(left, right, BANK_RULES)
    assert res.summary["matched"] == 0
    (e,) = res.exceptions
    assert e.kind == "ambiguous_match" and {c["txn_id"] for c in e.candidates} == {"R1", "R2"}


def test_similarity_only_ranks_never_matches():
    left = [{"id": "L", "date": "2025-07-01", "amount_paise": 1_000_000, "direction": "cr",
             "description": "NEFT CR SHARMA TRADERS INV 45"}]
    right = [{"id": "R", "date": "2025-07-20", "amount_paise": 990_000, "direction": "dr",
              "description": "Sharma Traders inv 45"}]
    res = engine.match(left, right, BANK_RULES)
    assert res.summary["matched"] == 0
    e = next(e for e in res.exceptions if e.left_id == "L")
    assert e.kind == "missing_in_books" and e.candidates[0]["txn_id"] == "R"
    assert isinstance(e.candidates[0]["similarity"], int) and e.candidates[0]["similarity"] >= 60


# ---------------------------------------------------------------- T-004 determinism

def test_T004_engine_identical_on_repeat_shuffle_and_new_ids():
    b, l = _rows(samples.bank_rows(), "b"), _rows(samples.ledger_rows(), "l")
    first = engine.match(b, l, BANK_RULES)
    keys = [e.stable_key for e in first.exceptions]
    for seed in range(5):
        bb, ll = b[:], l[:]
        random.Random(seed).shuffle(bb)
        random.Random(seed + 100).shuffle(ll)
        again = engine.match(bb, ll, BANK_RULES)
        assert json.dumps(again.to_dict(), sort_keys=True) == json.dumps(first.to_dict(), sort_keys=True)
    # A re-parse gives new row ids; content-based stable keys and totals do not change.
    renamed = engine.match([{**r, "id": "x" + r["id"]} for r in b], [{**r, "id": "y" + r["id"]} for r in l],
                           BANK_RULES)
    assert [e.stable_key for e in renamed.exceptions] == keys
    assert renamed.summary == first.summary and renamed.input_hash == first.input_hash
    assert len(set(keys)) == len(keys)


# ---------------------------------------------------------------- F-028 GSTR-2B

def test_F028_gstr2b_match_types_and_tax_period_explicit():
    rules = _pack_leg("gstr2b_vs_books")
    res = engine.match(_rows(samples.gstr2b_rows(), "g"), _rows(samples.purchase_rows(), "p"), rules)
    assert [(m.left_id, m.right_id, m.match_type) for m in res.matches] == [("g0", "p0", "exact")]  # SS/0101 = ss-101
    by = {e.kind: [] for e in res.exceptions}
    for e in res.exceptions:
        by[e.kind].append(e)
    tax = next(e for e in by["partial_match"] if e.left_id == "g1")
    assert tax.details["tax_mismatch"] and not tax.details["value_mismatch"] and tax.amount_paise == 90_000
    value = next(e for e in by["partial_match"] if e.left_id == "g3")
    assert value.details["value_mismatch"] and value.details["diff_paise"] == -500_000
    (pm,) = by["period_mismatch"]
    assert (pm.left_id, pm.right_id) == ("g2", "p2")
    assert pm.details["left_period"] == "2025-06" and pm.details["right_period"] == "2025-05"
    assert "2025-06" in pm.explanation
    (m2b,) = by["missing_in_2b"]
    assert m2b.right_id == "p4" and m2b.details["right_period"] == "2025-05"
    (mb,) = by["missing_in_books"]
    assert mb.left_id == "g4"
    groups = {g["group"]["tax_id"]: g for g in res.summary["group_totals"]}
    assert groups[samples.GSTIN_B]["tax_diff_paise"] == 900_000 + 216_000 - 990_000


def test_invoice_number_normalisation():
    assert engine.norm_reference("SS/0101", "invoice") == engine.norm_reference("ss-101", "invoice")
    assert engine.norm_reference("ML/2025/0031", "invoice") == engine.norm_reference("ML/2025/31", "invoice")
    assert engine.norm_reference("INV-12", "invoice") != engine.norm_reference("INV-21", "invoice")
    assert engine.norm_reference("UTR 00123", "basic") == "UTR00123"


# ---------------------------------------------------------------- F-021 TDS

def test_F021_tds_by_tan_section_amount_period():
    rules = _pack_leg("26as_vs_books")
    res = engine.match(_rows(samples.tds_26as_rows(), "a"), _rows(samples.tds_books_rows(), "k"), rules)
    # Q1 194J from TAN_A: two 26AS credits (₹50,000 each) aggregate to the single ₹1,00,000 books entry.
    (m,) = res.matches
    assert m.match_type == "exact" and sorted(m.left_members) == ["a0", "a1"] and m.right_members == ["k0"]
    kinds = {e.kind: e for e in res.exceptions}
    assert kinds["tds_mismatch"].details["tax_diff_paise"] == 200_000 - 400_000  # section "Sec 194C" normalised
    assert kinds["tds_mismatch"].amount_paise == 200_000
    assert kinds["missing_in_books"].left_id == "a3" and kinds["missing_in_books"].details["left_period"] == \
        "2025-26-Q3"
    assert kinds["missing_in_26as"].right_id == "k2"
    groups = {(g["group"]["tax_id"], g["group"]["section"]): g for g in res.summary["group_totals"]}
    assert groups[(samples.TAN_A, "194J")]["left_paise"] == 13_000_000


def test_ita2025_section_aliases_compare_old_and_new_numbering():
    rules = _pack_leg("26as_vs_books", code="IN-ITA2025-TY2026-27")
    left = [{"id": "a", "date": "2026-05-10", "amount_paise": 1_000_000, "tax_paise": 100_000,
             "tax_id": "BLRA12345B", "section": "393"}]
    right = [{"id": "b", "date": "2026-06-30", "amount_paise": 1_000_000, "tax_paise": 100_000,
              "tax_id": "blra12345b", "section": "194J"}]
    res = engine.match(left, right, rules)
    assert res.summary["matched_exact"] == 1


def test_rule_pack_files_are_valid_drafts():
    packs = {p["code"]: p for p in rulepacks.read_files()}
    assert {"IN-ITA1961-FY2025-26", "IN-ITA2025-TY2026-27"} <= set(packs)
    for p in packs.values():
        assert p["status"] == "draft" and "SME approval required" in p["approval"]["note"]
        assert set(p["kinds"]) == set(rulepacks.KINDS)
        _no_floats(p)


def test_form168_subsections_compare_with_the_section():
    """Form 168 prints '393(1)'; books, Form 16 and AIS say '194J' / '393'. One normalisation for every kind."""
    assert engine.norm_section("393(1)", {}) == "393" and engine.norm_section("Sec 194-I(a)", {}) == "194I"
    assert engine.norm_section("SFT-016(SB)", {}) == "SFT016SB"  # information codes keep their qualifier
    code = "IN-ITA2025-TY2026-27"
    f168 = [{"id": "a", "date": "2026-05-10", "amount_paise": 1_000_000, "tax_paise": 100_000,
             "tax_id": "BLRA12345B", "section": "393(1)"}]
    books = [{"id": "b", "date": "2026-06-30", "amount_paise": 1_000_000, "tax_paise": 100_000,
              "tax_id": "BLRA12345B", "section": "194J"}]
    assert engine.match(f168, books, _pack_leg("26as_vs_books", code=code)).summary["matched_exact"] == 1
    salary = [{**f168[0], "section": "392(1)"}]
    form16 = [{**books[0], "section": "192", "period": "2026-27-Q1"}]
    assert engine.match(salary, form16, _pack_leg("form16_vs_26as", code=code)).summary["matched_exact"] == 1
