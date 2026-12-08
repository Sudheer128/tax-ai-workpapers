"""Cross-document reconciliations (form16_vs_salary_slips, ais_vs_26as, tis_vs_ais, ais_interest_vs_bank,
capital_gains_vs_ais, rent_vs_hra) and readiness: a kind whose documents are not there is refused with 409 and
the list of what is missing, instead of raising one exception per row.

Engine tests use the rule pack legs on hand-made rows (planted difference found, clean data matches, same result
on shuffled input); the pipeline test uploads the synthetic `income` pack and finds exactly its `recon_labels`."""
import random
import uuid

import pytest

from helpers import new_engagement, new_firm
from taxai.db import tenant_session
from taxai.models import ExtractedField
from taxai.parsers.ais import tis_code
from taxai.recon import engine, rulepacks, samples, service
from taxai.synthetic import generate

NEW_KINDS = ("form16_vs_salary_slips", "ais_vs_26as", "tis_vs_ais", "ais_interest_vs_bank", "capital_gains_vs_ais",
             "rent_vs_hra")
FY25 = "IN-ITA1961-FY2025-26"
MONTHS = [(2025, m) for m in range(4, 13)] + [(2026, m) for m in (1, 2, 3)]
MONTH_END = {(2025, 4): 30, (2025, 6): 30, (2025, 9): 30, (2025, 11): 30, (2026, 2): 28}
SDB = "Sahyadri Demo Co-operative Bank"


def _rules(kind, leg=0, code=FY25):
    pack = next(p for p in rulepacks.read_files() if p["code"] == code)
    return rulepacks.leg_rules(pack, pack["kinds"][kind]["legs"][leg])


def _ids(rows, prefix):
    return [{**r, "id": f"{prefix}{i}"} for i, r in enumerate(rows)]


def _by_kind(res):
    out = {}
    for e in res.exceptions:
        out.setdefault(e.kind, []).append(e)
    return out


def _deterministic(left, right, rules):
    a = engine.match(left, right, rules)
    rng = random.Random(7)
    lb, rb = left[:], right[:]
    rng.shuffle(lb)
    rng.shuffle(rb)
    b = engine.match(lb, rb, rules)
    assert a.input_hash == b.input_hash and a.summary == b.summary
    assert [e.stable_key for e in a.exceptions] == [e.stable_key for e in b.exceptions]
    return a


def _end(y, m):
    return f"{y}-{m:02d}-{MONTH_END.get((y, m), 31)}"


# ---------------------------------------------------------------- form16_vs_salary_slips

def _form16():
    return _ids([{"date": None, "amount_paise": 30_000_000, "tax_paise": 2_700_000, "direction": "cr",
                  "section": "192", "tax_id": "PNEE12345E", "period": f"2025-26-Q{q}"} for q in (1, 2, 3, 4)], "f")


def _slips(skip=None, bump=None):
    return _ids([{"date": _end(y, m), "amount_paise": 10_000_000, "direction": "cr", "section": "192",
                  "tax_paise": 900_000 + (100_000 if (y, m) == bump else 0), "period": f"{y}-{m:02d}"}
                 for y, m in MONTHS if (y, m) != skip], "s")


def test_form16_vs_salary_slips_clean_quarters_match():
    res = _deterministic(_form16(), _slips(), _rules("form16_vs_salary_slips"))
    assert res.summary["matched"] == 4 and res.exceptions == []
    assert res.summary["difference_paise"] == 0


def test_form16_vs_salary_slips_missing_month_and_tds_gap():
    slips = _slips(skip=(2025, 6), bump=(2025, 10))
    quarters = _deterministic(_form16(), slips, _rules("form16_vs_salary_slips"))
    by = _by_kind(quarters)
    assert set(by) == {"salary_mismatch"} and quarters.summary["matched"] == 2
    q1 = next(e for e in by["salary_mismatch"] if e.details["left_period"] == "2025-26-Q1")
    q3 = next(e for e in by["salary_mismatch"] if e.details["left_period"] == "2025-26-Q3")
    assert q1.details["diff_paise"] == 10_000_000 and q1.details["value_mismatch"]
    assert q3.details["tax_diff_paise"] == -100_000 and not q3.details["value_mismatch"]
    assert quarters.summary["difference_paise"] == 10_000_000  # the annual difference
    # month by month against 26AS salary TDS (optional leg): the missing month and the TDS gap are named
    tds = _ids([{"date": _end(y, m), "amount_paise": 10_000_000, "tax_paise": 900_000, "direction": "cr",
                 "section": "192", "tax_id": "PNEE12345E"} for y, m in MONTHS], "t")
    months = _deterministic(tds, slips, _rules("form16_vs_salary_slips", 1))
    by = _by_kind(months)
    (miss,) = by["missing_salary_slip"]
    (gap,) = by["tds_mismatch"]
    assert miss.details["left_period"] == "2025-06" and gap.details["left_period"] == "2025-10"
    assert gap.details["tax_diff_paise"] == -100_000 and months.summary["matched"] == 10


# ---------------------------------------------------------------- ais_vs_26as

def _ais_tds(bump=0, sections=("192", "194A", "194J")):
    rows = [{"date": "2025-04-30", "amount_paise": 10_000_000, "tax_paise": 900_000, "tax_id": "PNEE12345E"},
            {"date": "2025-06-30", "amount_paise": 1_053_500 + bump, "tax_paise": 105_350, "tax_id": "PNES54321A"},
            {"date": "2025-12-10", "amount_paise": 4_038_700, "tax_paise": 403_870, "tax_id": "NAST48407L"}]
    out = [{**r, "direction": "cr", "section": f"TDS-{s}"} for r, s in zip(rows, sections)]
    out.append({"date": "2025-09-18", "amount_paise": 450_000, "direction": "cr", "section": "SFT-015"})  # not TDS
    return _ids(out, "a")


def _26as(with_late=True, sections=("192", "194A", "194J")):
    rows = [{**r, "section": s} for r, s in zip(
        [{"date": "2025-04-30", "amount_paise": 10_000_000, "tax_paise": 900_000, "tax_id": "PNEE12345E"},
         {"date": "2025-06-30", "amount_paise": 1_053_500, "tax_paise": 105_350, "tax_id": "PNES54321A"},
         {"date": "2025-12-10", "amount_paise": 4_038_700, "tax_paise": 403_870, "tax_id": "NAST48407L"}], sections)]
    return _ids([{**r, "direction": "cr"} for r in (rows if with_late else rows[:2])], "z")


def test_ais_vs_26as_clean_entries_match():
    res = _deterministic(_ais_tds(), _26as(), _rules("ais_vs_26as"))
    assert res.summary["matched"] == 3 and res.exceptions == [] and res.summary["left"]["count"] == 3


def test_ais_vs_26as_amount_mismatch_and_missing_entry():
    res = _deterministic(_ais_tds(bump=50_000), _26as(with_late=False), _rules("ais_vs_26as"))
    by = _by_kind(res)
    (mm,) = by["amount_mismatch"]
    (late,) = by["missing_in_26as"]
    assert mm.details["diff_paise"] == 50_000 and (mm.left_id, mm.right_id) == ("a1", "z1")
    assert late.left_id == "a2" and late.amount_paise == 4_038_700 and res.summary["matched"] == 1


def test_ais_vs_26as_ita2025_numbering():
    rules = _rules("ais_vs_26as", code="IN-ITA2025-TY2026-27")
    res = engine.match(_ais_tds(), _26as(sections=("392", "393(1)", "393(1)")), rules)
    assert res.summary["matched"] == 3 and res.exceptions == []


# ---------------------------------------------------------------- tis_vs_ais

def _ais_info(sb=621_913):
    return _ids([{"date": "2025-04-30", "amount_paise": 60_000_000, "direction": "cr", "section": "TDS-192"},
                 {"date": "2025-10-31", "amount_paise": 60_000_000, "direction": "cr", "section": "TDS-192"},
                 {"date": "2025-06-30", "amount_paise": sb - 300_000, "direction": "cr", "section": "SFT-016(SB)",
                  "counterparty": SDB.upper()},
                 {"date": "2025-12-31", "amount_paise": 300_000, "direction": "cr", "section": "SFT-016(SB)",
                  "counterparty": SDB.upper()}], "a")


def test_tis_categories_map_to_codes():
    assert tis_code("Interest from savings bank") == "TIS-INT-SB"
    assert tis_code("Interest from deposit") == "TIS-INT-DEP"
    assert tis_code("Sale of securities and units of mutual fund") == "TIS-SEC-SALE"
    assert tis_code("Salary") == "TIS-SALARY" and tis_code("Something new") is None


def test_tis_vs_ais_clean_and_feedback_difference():
    rules = _rules("tis_vs_ais")
    tis = _ids([{"date": None, "amount_paise": 120_000_000, "direction": "cr", "section": "TIS-SALARY",
                 "description": "Salary"},
                {"date": None, "amount_paise": 621_913, "direction": "cr", "section": "TIS-INT-SB",
                 "description": "Interest from savings bank"}], "t")
    clean = _deterministic(tis, _ais_info(), rules)
    assert clean.summary["matched"] == 2 and clean.exceptions == []
    tis[1]["amount_paise"] = 571_913  # derived value changed by taxpayer feedback
    res = _deterministic(tis, _ais_info(), rules)
    (e,) = res.exceptions
    assert e.kind == "tis_ais_mismatch" and e.details["diff_paise"] == -50_000 and e.left_id == "t1"
    assert sorted(e.details["right_members"]) == ["a2", "a3"]  # AIS detail rows totalled for the category


# ---------------------------------------------------------------- ais_interest_vs_bank

def _interest_ais(bump=0):
    return _ids([{"date": "2025-06-30", "amount_paise": 120_000, "direction": "cr", "section": "SFT-016(SB)",
                  "counterparty": SDB.upper()},
                 {"date": "2025-06-30", "amount_paise": 1_200_000 + bump, "tax_paise": 120_000, "direction": "cr",
                  "section": "TDS-194A", "tax_id": "PNES54321A", "counterparty": SDB.upper()},
                 {"date": "2025-09-18", "amount_paise": 450_000, "direction": "cr", "section": "SFT-015"}], "a")


def _interest_bank(bank=SDB):
    """A savings statement's credits; the service sets each row's counterparty to the statement's bank name."""
    rows = [{"date": "2025-06-30", "amount_paise": 120_000, "direction": "cr",
             "description": "SB INT PAID 01-06-2025 TO 30-06-2025"},
            {"date": "2025-06-30", "amount_paise": 1_080_000, "direction": "cr",
             "description": "FD INT CR FD123456 NET OF TDS"},
            {"date": "2025-09-18", "amount_paise": 450_000, "direction": "cr",
             "description": "ACH CR DIVIDEND NILGIRI SOFTWORKS"},
            {"date": "2025-09-30", "amount_paise": 8_000_000, "direction": "cr",
             "description": "NEFT CR-KSYNN1-NILGIRI INTERNATIONAL-SALARY SEP25"},
            {"date": "2025-06-05", "amount_paise": 2_500_000, "direction": "dr", "description": "IMPS/P2A/RENT"}]
    return _ids([{**r, "counterparty": bank} for r in rows], "b")


def test_ais_interest_vs_bank_net_of_tds_annual_totals():
    rules = _rules("ais_interest_vs_bank")
    clean = _deterministic(_interest_ais(), _interest_bank(), rules)
    assert clean.summary["matched"] == 1 and clean.exceptions == []
    assert clean.summary["right"]["count"] == 1 and clean.summary["left"]["total_paise"] == 120_000 + 1_080_000
    res = _deterministic(_interest_ais(bump=50_000), _interest_bank(), rules)
    (e,) = res.exceptions
    assert e.kind == "interest_mismatch" and e.details["diff_paise"] == 50_000
    assert sorted(e.details["right_members"]) == ["b0", "b1"]  # only the interest credits, not dividend / salary
    # a statement of another bank: nothing is forced together; both totals are reported, each suggesting the other
    other = _deterministic(_interest_ais(), _interest_bank("Kaveri Synthetic Bank Ltd"), rules)
    assert {e.kind for e in other.exceptions} == {"missing_in_bank", "missing_in_ais"}
    assert all(e.candidates for e in other.exceptions)


# ---------------------------------------------------------------- capital_gains_vs_ais

def test_capital_gains_vs_ais_sale_value_totals():
    rules = _rules("capital_gains_vs_ais")
    lots = [("2025-05-12", 12_345_600), ("2025-08-02", 4_500_000), ("2026-01-20", 9_990_050)]
    cg = _ids([{"date": d, "amount_paise": a, "direction": "cr", "reference": f"INE00{i}"}
               for i, (d, a) in enumerate(lots)], "c")
    ais = _ids([{"date": d, "amount_paise": a, "direction": "cr", "section": "SFT-017"} for d, a in lots]
               + [{"date": "2025-06-30", "amount_paise": 120_000, "direction": "cr", "section": "SFT-016(SB)"}], "a")
    clean = _deterministic(cg, ais, rules)
    assert clean.summary["matched"] == 1 and clean.exceptions == [] and clean.summary["right"]["count"] == 1
    ais[1]["amount_paise"] += 250_000
    (e,) = _deterministic(cg, ais, rules).exceptions
    assert e.kind == "sale_value_mismatch" and e.details["diff_paise"] == -250_000
    assert e.details["left_period"] == "2025-26" and sorted(e.details["left_members"]) == ["c0", "c1", "c2"]


# ---------------------------------------------------------------- rent_vs_hra

def test_rent_vs_hra_is_informational():
    rules = _rules("rent_vs_hra")
    rent = _ids([{"date": "2026-03-31", "amount_paise": 60_000_000, "direction": "dr", "reference": "RR/1"}], "r")
    hra = _ids([{"date": _end(y, m), "amount_paise": 5_000_000, "direction": "cr", "period": f"{y}-{m:02d}"}
                for y, m in MONTHS], "h")
    clean = _deterministic(rent, hra, rules)
    assert clean.summary["matched"] == 1 and clean.exceptions == []
    rent[0]["amount_paise"] = 108_000_000  # ₹4,80,000 more rent than HRA: high by amount, but only a note
    (e,) = _deterministic(rent, hra, rules).exceptions
    assert e.kind == "rent_hra_difference" and e.severity == "low" and e.details["informational"] is True
    assert e.details["diff_paise"] == 48_000_000


def test_every_pack_has_the_new_kinds():
    for p in rulepacks.read_files():
        assert set(NEW_KINDS) <= set(p["kinds"]) and p["status"] == "draft"
        for k in ("ais_vs_books", "26as_vs_books"):
            assert all(leg["right_scope"] == "income_ledgers" for leg in p["kinds"][k]["legs"])


# ---------------------------------------------------------------- readiness and 409

def _seed(actor, eid, source_kind, rows, ledger_name=None, bank_name=None, **kw):
    with tenant_session(uuid.UUID(actor.firm_id)) as db:
        d, txns = samples.seed_transactions(db, uuid.UUID(actor.firm_id), uuid.UUID(eid), source_kind, rows, **kw)
        for key, val in (("ledger_name", ledger_name), ("bank_name", bank_name)):
            if val:
                db.add(ExtractedField(firm_id=d.firm_id, document_id=d.id, field_key=key, data_type="text",
                                      value_text=val, confidence=0.99, extractor="parser",
                                      parser_version="synthetic-1"))
        return str(d.id)


def _available(actor, eid):
    r = actor.get(f"/v1/engagements/{eid}/reconciliations/available")
    assert r.status_code == 200, r.text
    return {x["kind"]: x for x in r.json()}


def test_bank_ledger_detection():
    for name in ("Kaveri Synthetic Bank Ltd - Current A/c", "HDFC Bank", "SBI SB A/c 1234", "Cash in hand",
                 "Cash", "Axis Bank Limited", "ICICI OD A/c"):
        assert service.BANK_LEDGER_RE.search(name), name
    for name in ("Interest Received", "Professional Fees", "Sales", "Interest from bank deposits", "Rent Received"):
        assert not service.BANK_LEDGER_RE.search(name), name


def test_readiness_vs_books_needs_an_income_ledger_and_409(app):
    a = new_firm(app)
    eid = new_engagement(a)["engagement"]["id"]
    av = _available(a, eid)
    assert list(av) == list(rulepacks.KINDS) and not any(x["ready"] for x in av.values())
    assert av["bank_vs_books"]["missing"] == ["bank statement", "books (ledger)"]
    assert av["rent_vs_hra"]["missing"] == ["rent receipts", "salary slips"]

    _seed(a, eid, "bank", samples.bank_rows(), doc_type="bank_statement", bank_name="Kaveri Synthetic Bank Ltd")
    _seed(a, eid, "ledger", samples.ledger_rows(), ledger_name="Kaveri Synthetic Bank Ltd - Current A/c",
          filename="tally-bank-book.xlsx")
    _seed(a, eid, "ais", [{"txn_date": "2025-09-30", "description": "Interest", "amount_paise": 124_500,
                           "section": "SFT-016(SB)", "direction": "cr"}], doc_type="ais")
    _seed(a, eid, "26as", samples.tds_26as_rows(), doc_type="form26as")
    av = _available(a, eid)
    assert av["bank_vs_books"]["ready"] and av["bank_vs_books"]["missing"] == []
    assert av["ais_vs_26as"]["ready"] is False  # AIS holds no TDS entries -> named, not silently empty
    assert av["ais_vs_26as"]["missing"] == ["AIS (TDS) (no qualifying rows in the AIS)"]
    for k in ("ais_vs_books", "26as_vs_books"):
        assert not av[k]["ready"] and av[k]["missing"] == [service.INCOME_LEDGER], av[k]
        assert av[k]["sources_found"]["ledger"] == len(samples.ledger_rows())
        assert av[k]["sources_found"]["bank_ledgers"] == 1 and av[k]["sources_found"]["income_ledgers"] == 0
    r = a.post(f"/v1/engagements/{eid}/reconciliations", json={"kind": "26as_vs_books"})
    assert r.status_code == 409 and r.json()["detail"]["missing"] == [service.INCOME_LEDGER]
    assert "cannot run yet" in r.json()["detail"]["message"]
    assert a.get(f"/v1/engagements/{eid}/exceptions").json() == []  # nothing created
    assert a.get(f"/v1/engagements/{eid}/reconciliations").json() == []

    # an income ledger arrives: the kind becomes ready and compares only against it (not the bank ledger)
    _seed(a, eid, "ledger", samples.tds_books_rows(), ledger_name="Professional Fees Received",
          filename="fees-ledger.xlsx")
    av = _available(a, eid)
    assert av["26as_vs_books"]["ready"] and av["26as_vs_books"]["sources_found"]["income_ledgers"] == 1
    r = a.post(f"/v1/engagements/{eid}/reconciliations", json={"kind": "26as_vs_books"})
    assert r.status_code == 201, r.text
    books = {x["right_txn"]["document_name"] for x in a.get(f"/v1/engagements/{eid}/exceptions").json()
             if x["right_txn"]}
    books |= {m["right_txn"]["document_name"] for m in a.get(f"/v1/reconciliations/{r.json()['id']}/matches").json()}
    assert books == {"fees-ledger.xlsx"}


def test_unnamed_ledger_counts_as_books(app):
    """A ledger whose name could not be read is never dropped: it keeps the "vs books" kinds runnable."""
    a = new_firm(app)
    eid = new_engagement(a)["engagement"]["id"]
    _seed(a, eid, "26as", samples.tds_26as_rows(), doc_type="form26as")
    _seed(a, eid, "ledger", samples.tds_books_rows())
    assert _available(a, eid)["26as_vs_books"]["ready"]


# ---------------------------------------------------------------- the income pack through the real pipeline

@pytest.fixture(scope="module")
def income(app):
    a = new_firm(app)
    eid = new_engagement(a)["engagement"]["id"]
    files = generate("income")
    r = a.post(f"/v1/engagements/{eid}/documents", files=[("files", (f.filename, f.data, f.mime)) for f in files])
    assert r.status_code == 200 and all(x["ok"] for x in r.json()["results"]), r.text
    labels = [lab for f in files for lab in f.truth.get("recon_labels", [])]
    return a, eid, labels


def test_income_pack_readiness(income):
    a, eid, _ = income
    av = _available(a, eid)
    for k in (*NEW_KINDS, "form16_vs_26as"):
        assert av[k]["ready"], av[k]
    assert av["bank_vs_books"]["missing"] == ["books (ledger)"]
    assert av["ais_vs_books"]["missing"] == [service.INCOME_LEDGER]
    assert av["form16_vs_salary_slips"]["sources_found"] == {"form16": 4, "salary_slip": 11, "26as": 21}


def test_income_pack_planted_differences_found(income):
    a, eid, labels = income
    for kind in NEW_KINDS:
        r = a.post(f"/v1/engagements/{eid}/reconciliations", json={"kind": kind})
        assert r.status_code == 201, (kind, r.text)
        run = r.json()
        excs = [x for x in a.get(f"/v1/engagements/{eid}/exceptions", params={"recon_kind": kind}).json()]
        want = [lab for lab in labels if lab["recon_kind"] == kind]
        assert want, kind
        if kind == "form16_vs_salary_slips":
            legs = run["summary"]["legs"]
            assert set(legs) == {"form16_vs_salary_slips", "26as_salary_vs_salary_slips"}
            miss, gap = want
            month = [x for x in excs if x["leg"] == "26as_salary_vs_salary_slips"]
            assert sorted((x["kind"], x["details"]["left_period"]) for x in month) == \
                sorted([("missing_salary_slip", miss["period"]), ("tds_mismatch", gap["period"])])
            assert next(x for x in month if x["kind"] == "tds_mismatch")["details"]["tax_diff_paise"] == \
                gap["tax_diff_paise"]
            quarters = [x for x in excs if x["leg"] == "form16_vs_salary_slips"]
            assert [x["kind"] for x in quarters] == ["salary_mismatch"] * 2
            assert legs["form16_vs_salary_slips"]["difference_paise"] == miss["amount_paise"]  # annual
            continue
        assert sorted(x["kind"] for x in excs) == sorted(lab["kind"] for lab in want), (kind, excs)
        for lab in want:
            x = next(x for x in excs if x["kind"] == lab["kind"])
            if "diff_paise" in lab and lab["kind"] != "rent_hra_difference":
                assert x["details"]["diff_paise"] == lab["diff_paise"], (kind, x["details"])
            # evidence: every exception points at stored rows with their document
            side = x["left_txn"] or x["right_txn"]
            assert side["document_id"] and (side["page_no"] or side["extra"].get("source_ref") or side["snippet"])
        if kind == "rent_vs_hra":
            (x,) = excs
            lab = want[0]
            assert x["severity"] == "low" and x["details"]["informational"] is True
            assert x["amount_paise"] == abs(lab["diff_paise"])


def test_income_pack_rerun_is_deterministic(income):
    a, eid, _ = income
    first = a.post(f"/v1/engagements/{eid}/reconciliations", json={"kind": "ais_vs_26as"}).json()
    e1 = sorted((x["id"], x["stable_key"]) for x in
                a.get(f"/v1/engagements/{eid}/exceptions", params={"recon_kind": "ais_vs_26as"}).json())
    again = a.post(f"/v1/engagements/{eid}/reconciliations", json={"kind": "ais_vs_26as"}).json()
    e2 = sorted((x["id"], x["stable_key"]) for x in
                a.get(f"/v1/engagements/{eid}/exceptions", params={"recon_kind": "ais_vs_26as"}).json())
    assert first["input_hash"] == again["input_hash"] and first["summary"]["totals"] == again["summary"]["totals"]
    assert e1 == e2 and len(e1) == 2
