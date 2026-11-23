"""F-044 Excel/CSV import and export: mapping templates, Indian number formats, non-destructive imports,
ID-preserving exports and round-trip re-import ("Round-trip preserves IDs and formulas where intended")."""
import csv
import io
import uuid
from datetime import datetime

import openpyxl
import pytest
from sqlalchemy import select

from taxai.db import tenant_session
from taxai.integrations.money import AmountError, parse_amount, parse_date
from taxai.models import ReconException, ReconRun, Transaction
from test_integrations_kit import setup_firm, upload

BANK_CSV = (
    "Date,Narration,Chq/Ref No,Withdrawal,Deposit,Balance\n"
    "01/04/2025,Opening credit NEFT,REF001,,\"1,23,456.78\",\"1,23,456.78\"\n"
    "03/04/2025,Rent April,CHQ123,\"25,000.00\",,\"98,456.78\"\n"
    "05/04/2025,=HYPERLINK(\"http://evil\"),UPI9,500.50,,\"97,956.28\"\n"
    "07/04/2025,Bad row both sides,X,10.00,20.00,\n"
    "32/04/2025,Bad date,Y,10.00,,\n"
    ",Closing Balance,,,,\"97,956.28\"\n"
)

BANK_MAPPING = {
    "name": "HDFC savings CSV",
    "config": {"source_kind": "bank", "amount_mode": "debit_credit", "number_format": "indian",
               "date_formats": ["%d/%m/%Y"],
               "columns": {"txn_date": "Date", "description": "Narration", "reference": "Chq/Ref No",
                           "debit": "Withdrawal", "credit": "Deposit", "balance": "Balance"}},
}


def _db(actor):
    return tenant_session(uuid.UUID(actor.firm_id))


def _import(actor, eng_id, mapping_id, doc_id):
    r = actor.post(f"/v1/engagements/{eng_id}/imports", json={"mapping_id": mapping_id, "document_id": doc_id})
    assert r.status_code == 201, r.text
    return r.json()


def _bank_import(app):
    admin, cl, eng = setup_firm(app)
    m = admin.post("/v1/import-mappings", json=BANK_MAPPING)
    assert m.status_code == 201, m.text
    doc = upload(admin, eng["id"], "hdfc.csv", BANK_CSV.encode(), "text/csv")
    run = _import(admin, eng["id"], m.json()["id"], doc["id"])
    return admin, eng, doc, m.json(), run


# ---------------------------------------------------------------- money / date parsing

@pytest.mark.parametrize("raw,fmt,paise,neg,drcr", [
    ("1,23,456.78", "indian", 12345678, False, None),
    ("12,34,56,789", "indian", 123456789 * 100, False, None),
    ("123,456.78", "indian", 12345678, False, None),
    ("(2,500.00)", "indian", 250000, True, None),
    ("-1,000", "indian", 100000, True, None),
    ("1,000-", "indian", 100000, True, None),
    ("1,234.50 Dr", "indian", 123450, False, "dr"),
    ("₹ 12,000 CR", "indian", 1200000, False, "cr"),
    ("Rs. 99.9", "indian", 9990, False, None),
    ("1.234,56", "european", 123456, False, None),
    (1234.56, "indian", 123456, False, None),
    (0.1, "indian", 10, False, None),
    (42, "indian", 4200, False, None),
])
def test_F044_indian_number_formats_to_paise(raw, fmt, paise, neg, drcr):
    a = parse_amount(raw, fmt)
    assert (a.paise, a.negative, a.dr_cr) == (paise, neg, drcr)
    assert isinstance(a.paise, int)


@pytest.mark.parametrize("raw", ["1.234", "12,34,5", "abc", "", "1,2,3.00"])
def test_F044_bad_amounts_are_errors_not_guesses(raw):
    with pytest.raises(AmountError):
        parse_amount(raw, "indian")


def test_F044_date_formats():
    assert parse_date("01/04/2025", ["%d/%m/%Y"]).isoformat() == "2025-04-01"
    assert parse_date("2025-04-01T00:00:00").isoformat() == "2025-04-01"
    assert parse_date(45748).isoformat() == "2025-04-01"  # Excel serial
    assert parse_date("01-Apr-25", ["%d-%b-%y"]).isoformat() == "2025-04-01"


# ---------------------------------------------------------------- import

def test_F044_mapping_template_import_creates_rows_with_provenance(app):
    admin, eng, doc, mapping, run = _bank_import(app)
    s = run["summary"]
    assert run["status"] == "partial"  # two bad rows reported, not dropped silently
    assert s["created"] == 3 and s["errors"] == 2 and s["skipped_summary"] == 1
    assert {e["row"] for e in run["errors"]} == {5, 6}
    assert any("both debit and credit" in e["error"] for e in run["errors"])
    assert s["created_cr_paise"] == 12345678 and s["created_dr_paise"] == 2500000 + 50050
    with _db(admin) as db:
        txns = db.scalars(select(Transaction).where(Transaction.document_id == uuid.UUID(doc["id"]))
                          .order_by(Transaction.row_index)).all()
        assert [t.amount_paise for t in txns] == [12345678, 2500000, 50050]
        assert [t.direction for t in txns] == ["cr", "dr", "dr"]
        assert txns[0].balance_paise == 12345678 and txns[0].source_kind == "bank"
        assert txns[1].txn_date.isoformat() == "2025-04-03" and txns[1].reference == "CHQ123"
        prov = txns[1].extra["import"]
        assert prov["row"] == 3 and prov["cells"]["debit"] == "D3" and prov["cells"]["txn_date"] == "A3"
        assert prov["mapping"] == mapping["id"] and prov["mapping_version"] == "1"
        assert txns[1].extra["raw"]["Withdrawal"] == "25,000.00"
        assert all(t.parser_version == "integ-import/1.0" for t in txns)


def test_F044_mapping_versions_and_builtins_listed(app):
    admin, cl, eng = setup_firm(app)
    a = admin.post("/v1/import-mappings", json=BANK_MAPPING).json()
    b = admin.post("/v1/import-mappings", json=BANK_MAPPING).json()
    assert (a["version"], b["version"]) == (1, 2)
    ids = {m["id"] for m in admin.get("/v1/import-mappings").json()}
    assert {"builtin:taxai-transactions-v1", "builtin:bank-generic-v1", "builtin:tally-daybook-csv-v1"} <= ids
    bad = admin.post("/v1/import-mappings", json={"name": "x", "config": {"columns": {"bogus": "A"}}})
    assert bad.status_code == 422
    incomplete = admin.post("/v1/import-mappings", json={"name": "x", "config": {"amount_mode": "debit_credit",
                                                                                  "columns": {"txn_date": "Date"}}})
    assert incomplete.status_code == 422


def test_F044_import_is_non_destructive(app):
    admin, eng, doc, mapping, run = _bank_import(app)
    with _db(admin) as db:
        t = db.scalars(select(Transaction).where(Transaction.document_id == uuid.UUID(doc["id"]))).first()
        t.account_code = "Rent"  # a human edit after import
        tid = t.id
    again = _import(admin, eng["id"], mapping["id"], doc["id"])
    assert again["summary"]["created"] == 0 and again["summary"]["skipped_existing"] == 3
    with _db(admin) as db:
        assert db.get(Transaction, tid).account_code == "Rent"
        n = len(db.scalars(select(Transaction).where(Transaction.engagement_id == uuid.UUID(eng["id"]))).all())
        assert n == 3


def test_F044_xlsx_signed_and_type_column_modes(app):
    admin, cl, eng = setup_firm(app)
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Ledger"
    ws.append(["Voucher Date", "Particulars", "Amount", "Type"])
    ws.append([datetime(2025, 4, 2), "Sales", 11800.0, "Cr"])
    ws.append([datetime(2025, 4, 3), "Purchase", "-5,900.00", "Dr"])
    ws.append([datetime(2025, 4, 4), "Bank charges", "1,180.00 Dr", None])
    buf = io.BytesIO()
    wb.save(buf)
    doc = upload(admin, eng["id"], "ledger.xlsx", buf.getvalue())
    m = admin.post("/v1/import-mappings", json={"name": "signed", "config": {
        "source_kind": "ledger", "sheet": "Ledger", "amount_mode": "signed", "negative_means": "dr",
        "columns": {"txn_date": "voucher date", "account_code": "Particulars", "amount": "Amount", "direction": "Type"}}}).json()
    run = _import(admin, eng["id"], m["id"], doc["id"])
    assert run["summary"]["created"] == 3 and run["summary"]["errors"] == 0
    with _db(admin) as db:
        txns = db.scalars(select(Transaction).where(Transaction.document_id == uuid.UUID(doc["id"]))
                          .order_by(Transaction.row_index)).all()
        assert [(t.amount_paise, t.direction, t.account_code) for t in txns] == [
            (1180000, "cr", "Sales"), (590000, "dr", "Purchase"), (118000, "dr", "Bank charges")]
        assert txns[0].txn_date.isoformat() == "2025-04-02"


# ---------------------------------------------------------------- export + round trip

def _ids(admin, eng_id):
    with _db(admin) as db:
        return {str(t.id) for t in db.scalars(select(Transaction).where(Transaction.engagement_id == uuid.UUID(eng_id)))}


def test_F044_csv_export_preserves_ids_and_roundtrip_reimport(app):
    admin, eng, doc, mapping, run = _bank_import(app)
    r = admin.get(f"/v1/engagements/{eng['id']}/exports/transactions.csv")
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/csv")
    rows = list(csv.DictReader(io.StringIO(r.content.decode("utf-8-sig"))))
    assert {x["id"] for x in rows} == _ids(admin, eng["id"])
    evil = next(x for x in rows if "HYPERLINK" in x["description"])
    assert evil["description"].startswith("'=")  # formula injection neutralised
    # Re-import the exported file unchanged: every row maps back to its id, nothing duplicated.
    exp = upload(admin, eng["id"], "export.csv", r.content, "text/csv")
    back = _import(admin, eng["id"], "builtin:taxai-transactions-v1", exp["id"])
    assert back["summary"]["existing_unchanged"] == 3 and back["summary"]["created"] == 0
    assert back["summary"]["conflicts"] == 0  # unguarded description equals the stored one
    # An edited amount is reported as a conflict and never overwrites the stored row.
    rows[0]["amount_paise"] = str(int(rows[0]["amount_paise"]) + 100)
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=list(rows[0].keys()))
    w.writeheader()
    w.writerows(rows)
    edited = upload(admin, eng["id"], "export-edited.csv", buf.getvalue().encode(), "text/csv")
    res = _import(admin, eng["id"], "builtin:taxai-transactions-v1", edited["id"])
    assert res["summary"]["conflicts"] == 1 and res["summary"]["created"] == 0
    conflict = next(e for e in res["errors"] if "conflict" in e)["conflict"]
    assert conflict["id"] == rows[0]["id"] and "amount_paise" in conflict["differences"]
    with _db(admin) as db:
        assert db.get(Transaction, uuid.UUID(rows[0]["id"])).amount_paise == int(rows[0]["amount_paise"]) - 100


def test_F044_roundtrip_recreates_missing_rows_with_same_ids(app):
    admin, eng, doc, mapping, run = _bank_import(app)
    csv_bytes = admin.get(f"/v1/engagements/{eng['id']}/exports/transactions.csv").content
    ids = _ids(admin, eng["id"])
    gone = sorted(ids)[0]
    with _db(admin) as db:
        db.delete(db.get(Transaction, uuid.UUID(gone)))
    exp = upload(admin, eng["id"], "export.csv", csv_bytes, "text/csv")
    back = _import(admin, eng["id"], "builtin:taxai-transactions-v1", exp["id"])
    assert back["summary"]["created"] == 1 and back["summary"]["ids_preserved"] == 1
    assert _ids(admin, eng["id"]) == ids  # same id set as before the deletion
    with _db(admin) as db:
        t = db.get(Transaction, uuid.UUID(gone))
        assert t.document_id == uuid.UUID(exp["id"]) and t.extra["import"]["mapping"] == "builtin:taxai-transactions-v1"


def test_F044_roundtrip_into_other_engagement_keeps_origin(app):
    admin, eng, doc, mapping, run = _bank_import(app)
    csv_bytes = admin.get(f"/v1/engagements/{eng['id']}/exports/transactions.csv").content
    eng2 = admin.post("/v1/engagements", json={"client_id": eng["client_id"], "name": "Copy", "financial_year": "2025-26"}).json()
    d2 = upload(admin, eng2["id"], "export.csv", csv_bytes, "text/csv")
    back = _import(admin, eng2["id"], "builtin:taxai-transactions-v1", d2["id"])
    assert back["summary"]["created"] == 3 and back["summary"]["ids_reassigned"] == 3
    with _db(admin) as db:
        copies = db.scalars(select(Transaction).where(Transaction.engagement_id == uuid.UUID(eng2["id"]))).all()
        assert {t.extra["original_id"] for t in copies} == _ids(admin, eng["id"])


def test_F044_reimport_in_other_firm_never_touches_original_rows(app):
    admin, eng, doc, mapping, run = _bank_import(app)
    csv_bytes = admin.get(f"/v1/engagements/{eng['id']}/exports/transactions.csv").content
    other, _, eng_b = setup_firm(app)
    d = upload(other, eng_b["id"], "export.csv", csv_bytes, "text/csv")
    back = _import(other, eng_b["id"], "builtin:taxai-transactions-v1", d["id"])
    # ids are global keys owned by firm A (invisible under RLS): new ids, origin recorded, A untouched.
    assert back["summary"]["created"] == 3 and back["summary"]["ids_reassigned"] == 3
    ids_a = _ids(admin, eng["id"])
    with _db(other) as db:
        rows = db.scalars(select(Transaction).where(Transaction.engagement_id == uuid.UUID(eng_b["id"]))).all()
        assert {str(t.id) for t in rows}.isdisjoint(ids_a) and {t.extra["original_id"] for t in rows} == ids_a
    assert _ids(admin, eng["id"]) == ids_a


def test_F044_xlsx_export_has_ids_and_intended_formulas_and_reimports(app):
    admin, eng, doc, mapping, run = _bank_import(app)
    r = admin.get(f"/v1/engagements/{eng['id']}/exports/transactions.xlsx")
    assert r.status_code == 200
    wb = openpyxl.load_workbook(io.BytesIO(r.content))
    ws = wb["Transactions"]
    header = [c.value for c in ws[1]]
    assert header[0] == "id" and header[-1] == "signed_rupees"
    ids = {ws.cell(row=i, column=1).value for i in range(2, ws.max_row + 1)}
    assert ids == _ids(admin, eng["id"])
    assert all(str(ws.cell(row=i, column=len(header)).value).startswith("=IF(") for i in range(2, ws.max_row + 1))
    desc_col = header.index("description") + 1
    assert all(ws.cell(row=i, column=desc_col).data_type == "s" for i in range(2, ws.max_row + 1))
    summary = wb["Summary"]
    assert "SUMIF(" in summary["B5"].value and "SUMIF(" in summary["B6"].value and summary["B7"].value == "=B6-B5"
    exp = upload(admin, eng["id"], "export.xlsx", r.content)
    back = _import(admin, eng["id"], "builtin:taxai-transactions-v1", exp["id"])
    assert back["summary"]["existing_unchanged"] == 3 and back["summary"]["created"] == 0


def test_F044_exceptions_export_preserves_ids(app):
    admin, eng, doc, mapping, run = _bank_import(app)
    fid, eid = uuid.UUID(admin.firm_id), uuid.UUID(eng["id"])
    with tenant_session(fid) as db:
        rr = ReconRun(firm_id=fid, engagement_id=eid, kind="bank_vs_books", rule_pack="IN-TEST", engine_version="t",
                      input_hash="0" * 64)
        db.add(rr)
        db.flush()
        ex = ReconException(firm_id=fid, run_id=rr.id, engagement_id=eid, stable_key="k1", kind="missing_in_books",
                            amount_paise=2500000, reason="+cmd|' /C calc'!A0")
        db.add(ex)
        db.flush()
        ex_id = str(ex.id)
    r = admin.get(f"/v1/engagements/{eng['id']}/exports/exceptions.csv")
    rows = list(csv.DictReader(io.StringIO(r.content.decode("utf-8-sig"))))
    assert [x["id"] for x in rows] == [ex_id] and rows[0]["amount_paise"] == "2500000" and rows[0]["amount"] == "25000.00"
    assert rows[0]["reason"].startswith("'+")
    wb = openpyxl.load_workbook(io.BytesIO(admin.get(f"/v1/engagements/{eng['id']}/exports/exceptions.xlsx").content))
    assert wb["Exceptions"]["A2"].value == ex_id


def test_F044_import_requires_write_and_same_engagement(app):
    from helpers import invite
    admin, eng, doc, mapping, run = _bank_import(app)
    other = admin.post("/v1/engagements", json={"client_id": eng["client_id"], "name": "Other", "financial_year": "2025-26"}).json()
    r = admin.post(f"/v1/engagements/{other['id']}/imports", json={"mapping_id": mapping["id"], "document_id": doc["id"]})
    assert r.status_code == 404
    reviewer_client = invite(app, admin, "client", client_id=eng["client_id"])
    r = reviewer_client.post(f"/v1/engagements/{eng['id']}/imports", json={"mapping_id": mapping["id"], "document_id": doc["id"]})
    assert r.status_code == 403
    assert reviewer_client.get(f"/v1/engagements/{eng['id']}/exports/transactions.csv").status_code == 403
