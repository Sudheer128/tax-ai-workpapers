"""F-045 Tally compatibility: import TallyPrime XML (vouchers + ledger masters) and Day Book CSV, export an
importable voucher envelope, mapping-exceptions report for unknown ledgers ("Sample source -> verified export
with mapping exceptions"). Fixtures are synthetic, modelled on TallyPrime 4.x "Export > XML (Data Interchange)"."""
import uuid

from sqlalchemy import select

from taxai.db import tenant_session
from taxai.integrations import tally
from taxai.models import Transaction
from test_integrations_kit import setup_firm, upload

MASTERS = """<ENVELOPE>
 <HEADER><TALLYREQUEST>Import Data</TALLYREQUEST></HEADER>
 <BODY><IMPORTDATA>
  <REQUESTDESC><REPORTNAME>All Masters</REPORTNAME>
   <STATICVARIABLES><SVCURRENTCOMPANY>Synthetic Traders Pvt Ltd</SVCURRENTCOMPANY></STATICVARIABLES></REQUESTDESC>
  <REQUESTDATA>
   <TALLYMESSAGE xmlns:UDF="TallyUDF">
    <LEDGER NAME="HDFC Bank" RESERVEDNAME=""><GUID>g-led-1</GUID><PARENT>Bank Accounts</PARENT>
     <OPENINGBALANCE>-150000.00</OPENINGBALANCE>
     <LANGUAGENAME.LIST><NAME.LIST TYPE="String"><NAME>HDFC Bank</NAME></NAME.LIST></LANGUAGENAME.LIST></LEDGER>
   </TALLYMESSAGE>
   <TALLYMESSAGE xmlns:UDF="TallyUDF">
    <LEDGER NAME="Rent" RESERVEDNAME=""><GUID>g-led-2</GUID><PARENT>Indirect Expenses</PARENT></LEDGER>
   </TALLYMESSAGE>
   <TALLYMESSAGE xmlns:UDF="TallyUDF">
    <LEDGER NAME="Sales Account" RESERVEDNAME=""><GUID>g-led-3</GUID><PARENT>Sales Accounts</PARENT></LEDGER>
   </TALLYMESSAGE>
   <TALLYMESSAGE xmlns:UDF="TallyUDF">
    <LEDGER NAME="Acme Customer" RESERVEDNAME=""><GUID>g-led-4</GUID><PARENT>Sundry Debtors</PARENT></LEDGER>
   </TALLYMESSAGE>
  </REQUESTDATA>
 </IMPORTDATA></BODY>
</ENVELOPE>"""

DAYBOOK = """<?xml version="1.0" encoding="UTF-8"?>
<ENVELOPE>
 <HEADER><TALLYREQUEST>Import Data</TALLYREQUEST></HEADER>
 <BODY><IMPORTDATA>
  <REQUESTDESC><REPORTNAME>Vouchers</REPORTNAME>
   <STATICVARIABLES><SVCURRENTCOMPANY>Synthetic Traders Pvt Ltd</SVCURRENTCOMPANY></STATICVARIABLES></REQUESTDESC>
  <REQUESTDATA>
   <TALLYMESSAGE xmlns:UDF="TallyUDF">
    <VOUCHER REMOTEID="r-1" VCHKEY="vk-1" VCHTYPE="Payment" ACTION="Create" OBJVIEW="Accounting Voucher View">
     <DATE>20250405</DATE><GUID>g-v-1</GUID><NARRATION>Rent for April&#4;</NARRATION>
     <VOUCHERTYPENAME>Payment</VOUCHERTYPENAME><VOUCHERNUMBER>1</VOUCHERNUMBER>
     <PARTYLEDGERNAME>HDFC Bank</PARTYLEDGERNAME><PERSISTEDVIEW>Accounting Voucher View</PERSISTEDVIEW>
     <ALLLEDGERENTRIES.LIST><LEDGERNAME>Rent</LEDGERNAME><ISDEEMEDPOSITIVE>Yes</ISDEEMEDPOSITIVE><AMOUNT>-25000.00</AMOUNT></ALLLEDGERENTRIES.LIST>
     <ALLLEDGERENTRIES.LIST><LEDGERNAME>HDFC Bank</LEDGERNAME><ISDEEMEDPOSITIVE>No</ISDEEMEDPOSITIVE><AMOUNT>25000.00</AMOUNT></ALLLEDGERENTRIES.LIST>
    </VOUCHER>
   </TALLYMESSAGE>
   <TALLYMESSAGE xmlns:UDF="TallyUDF">
    <VOUCHER REMOTEID="r-2" VCHKEY="vk-2" VCHTYPE="Sales" ACTION="Create" OBJVIEW="Invoice Voucher View">
     <DATE>20250410</DATE><GUID>g-v-2</GUID><NARRATION>Invoice INV-7</NARRATION>
     <VOUCHERTYPENAME>Sales</VOUCHERTYPENAME><VOUCHERNUMBER>INV-7</VOUCHERNUMBER><PARTYLEDGERNAME>Acme Customer</PARTYLEDGERNAME>
     <LEDGERENTRIES.LIST><LEDGERNAME>Acme Customer</LEDGERNAME><ISDEEMEDPOSITIVE>Yes</ISDEEMEDPOSITIVE><AMOUNT>-1,18,000.00</AMOUNT></LEDGERENTRIES.LIST>
     <LEDGERENTRIES.LIST><LEDGERNAME>Sales Account</LEDGERNAME><ISDEEMEDPOSITIVE>No</ISDEEMEDPOSITIVE><AMOUNT>100000.00</AMOUNT></LEDGERENTRIES.LIST>
     <LEDGERENTRIES.LIST><LEDGERNAME>Output IGST 18%</LEDGERNAME><ISDEEMEDPOSITIVE>No</ISDEEMEDPOSITIVE><AMOUNT>18000.00</AMOUNT></LEDGERENTRIES.LIST>
    </VOUCHER>
   </TALLYMESSAGE>
   <TALLYMESSAGE xmlns:UDF="TallyUDF">
    <VOUCHER VCHTYPE="Journal" ACTION="Create"><DATE>20250412</DATE><GUID>g-v-3</GUID>
     <VOUCHERTYPENAME>Journal</VOUCHERTYPENAME><VOUCHERNUMBER>J-1</VOUCHERNUMBER>
     <ALLLEDGERENTRIES.LIST><LEDGERNAME>Rent</LEDGERNAME><AMOUNT>-100.00</AMOUNT></ALLLEDGERENTRIES.LIST>
     <ALLLEDGERENTRIES.LIST><LEDGERNAME>HDFC Bank</LEDGERNAME><AMOUNT>99.00</AMOUNT></ALLLEDGERENTRIES.LIST>
    </VOUCHER>
   </TALLYMESSAGE>
   <TALLYMESSAGE xmlns:UDF="TallyUDF">
    <VOUCHER VCHTYPE="Payment" ACTION="Create"><DATE>20250413</DATE><GUID>g-v-4</GUID><ISCANCELLED>Yes</ISCANCELLED>
     <VOUCHERTYPENAME>Payment</VOUCHERTYPENAME><VOUCHERNUMBER>2</VOUCHERNUMBER>
     <ALLLEDGERENTRIES.LIST><LEDGERNAME>Rent</LEDGERNAME><AMOUNT>-5.00</AMOUNT></ALLLEDGERENTRIES.LIST>
     <ALLLEDGERENTRIES.LIST><LEDGERNAME>HDFC Bank</LEDGERNAME><AMOUNT>5.00</AMOUNT></ALLLEDGERENTRIES.LIST>
    </VOUCHER>
   </TALLYMESSAGE>
  </REQUESTDATA>
 </IMPORTDATA></BODY>
</ENVELOPE>"""


def _tally_import(actor, eng_id, name, data: bytes):
    r = actor.post(f"/v1/engagements/{eng_id}/tally/import", files=[("file", (name, data, "application/xml"))])
    assert r.status_code == 201, r.text
    return r.json()


def _txns(actor, eng_id):
    with tenant_session(uuid.UUID(actor.firm_id)) as db:
        return db.scalars(select(Transaction).where(Transaction.engagement_id == uuid.UUID(eng_id))
                          .order_by(Transaction.row_index)).all()


def test_F045_parse_tally_xml_vouchers_and_ledgers():
    out = tally.parse_xml(DAYBOOK.encode(), {})
    assert out["company"] == "Synthetic Traders Pvt Ltd"
    v1, v2, v3, v4 = out["vouchers"]
    assert v1["date"] == "2025-04-05" and v1["narration"] == "Rent for April"  # &#4; control char dropped
    assert [(e["ledger"], e["amount_paise"], e["direction"]) for e in v1["entries"]] == [
        ("Rent", 2500000, "dr"), ("HDFC Bank", 2500000, "cr")]
    assert v2["balanced"] and v2["dr_paise"] == 11800000  # Indian grouping inside AMOUNT handled
    assert not v3["balanced"] and v4["cancelled"]
    m = tally.parse_xml(MASTERS.encode(), {})
    assert {l["name"] for l in m["ledgers"]} == {"HDFC Bank", "Rent", "Sales Account", "Acme Customer"}
    hdfc = next(l for l in m["ledgers"] if l["name"] == "HDFC Bank")
    assert hdfc["parent"] == "Bank Accounts" and hdfc["opening_balance_paise"] == 15000000 and hdfc["opening_direction"] == "dr"


def test_F045_rejects_entity_declarations():
    evil = '<?xml version="1.0"?><!DOCTYPE x [<!ENTITY a "aaaa">]><ENVELOPE>&a;</ENVELOPE>'
    try:
        tally.parse_xml(evil.encode(), {})
        raise AssertionError("expected TallyError")
    except tally.TallyError as e:
        assert "DOCTYPE" in str(e)


def test_F045_import_xml_utf16_with_masters_and_mapping_exceptions(app):
    admin, cl, eng = setup_firm(app)
    m = _tally_import(admin, eng["id"], "masters.xml", MASTERS.encode("utf-16"))  # Tally's default Unicode export
    assert m["summary"]["ledgers_created"] == 4 and m["summary"]["lines_created"] == 0
    assert any("transcoded from utf-16" in f for f in m["document"]["quality_flags"])
    run = _tally_import(admin, eng["id"], "daybook.xml", DAYBOOK.encode())
    s = run["summary"]
    assert s["lines_created"] == 5 and s["vouchers_unbalanced"] == 1 and s["vouchers_cancelled"] == 1
    assert run["status"] == "partial" and "unbalanced" in run["errors"][0]["error"]
    txns = _txns(admin, eng["id"])
    assert len(txns) == 5 and all(t.source_kind == "ledger" and t.document_id == uuid.UUID(run["document"]["id"]) for t in txns)
    rent = next(t for t in txns if t.account_code == "Rent")
    assert (rent.amount_paise, rent.direction, rent.reference, rent.section) == (2500000, "dr", "1", "Payment")
    assert rent.extra["tally"]["guid"] == "g-v-1" and rent.extra["tally"]["line"] == 0
    # Mapping exceptions: the IGST ledger is used by a voucher but has no ledger master.
    ex = run["mapping_exceptions"]
    assert [u["ledger"] for u in ex["unknown_ledgers"]] == ["Output IGST 18%"]
    assert ex["unknown_ledgers"][0]["cr_paise"] == 1800000
    # Re-import of the same voucher file is non-destructive (no duplicates).
    again = _tally_import(admin, eng["id"], "daybook-again.xml", DAYBOOK.encode() + b"\n")
    assert again["summary"]["lines_created"] == 0 and again["summary"]["lines_skipped_existing"] == 5


def test_F045_verified_export_with_mapping_exceptions_then_mapped(app):
    admin, cl, eng = setup_firm(app)
    _tally_import(admin, eng["id"], "masters.xml", MASTERS.encode())
    _tally_import(admin, eng["id"], "daybook.xml", DAYBOOK.encode())
    r = admin.get(f"/v1/engagements/{eng['id']}/tally/export.xml")
    assert r.status_code == 200 and r.headers["x-taxai-verified"] == "true"
    assert r.headers["x-taxai-excluded-count"] == "1"  # the Sales voucher with the unknown IGST ledger
    out = tally.parse_xml(r.content, {})
    assert len(out["vouchers"]) == 1 and out["vouchers"][0]["number"] == "1" and out["vouchers"][0]["balanced"]
    assert b"<TALLYREQUEST>Import Data</TALLYREQUEST>" in r.content and b'OBJVIEW="Accounting Voucher View"' in r.content
    assert b"<ISDEEMEDPOSITIVE>Yes</ISDEEMEDPOSITIVE>" in r.content and b"<AMOUNT>-25000.00</AMOUNT>" in r.content
    assert admin.get(f"/v1/engagements/{eng['id']}/tally/export.xml?strict=true").status_code == 409
    rep = admin.get(f"/v1/engagements/{eng['id']}/tally/export-report").json()
    assert rep["excluded"][0]["ledgers"] == ["Output IGST 18%"] and rep["excluded"][0]["reason"] == "unknown ledger"
    # Map the unknown ledger to an existing Tally ledger: exceptions clear and the full export verifies.
    _tally_import(admin, eng["id"], "igst-master.xml", MASTERS.replace("Rent", "IGST Payable").encode())
    mx = admin.put(f"/v1/engagements/{eng['id']}/tally/ledger-map",
                   json={"items": [{"account_code": "Output IGST 18%", "tally_ledger": "IGST Payable"}]}).json()
    assert mx["unknown_ledgers"] == []
    r2 = admin.get(f"/v1/engagements/{eng['id']}/tally/export.xml?strict=true")
    assert r2.status_code == 200 and r2.headers["x-taxai-excluded-count"] == "0"
    out2 = tally.parse_xml(r2.content, {})
    sales = next(v for v in out2["vouchers"] if v["number"] == "INV-7")
    assert sales["balanced"] and sales["dr_paise"] == 11800000
    assert {e["ledger"] for e in sales["entries"]} == {"Acme Customer", "Sales Account", "IGST Payable"}
    runs = admin.get(f"/v1/engagements/{eng['id']}/exports").json()
    assert [x["kind"] for x in runs].count("tally_xml") == 2


def test_F045_bank_lines_exported_as_payment_receipt_vouchers(app):
    admin, cl, eng = setup_firm(app)
    _tally_import(admin, eng["id"], "masters.xml", MASTERS.encode())
    csv_bytes = ("Date,Narration,Withdrawal,Deposit\n05/04/2025,Rent,\"25,000.00\",\n06/04/2025,Customer receipt,,500\n"
                 "07/04/2025,Unknown,10,\n").encode()
    doc = upload(admin, eng["id"], "bank.csv", csv_bytes, "text/csv")
    admin.post(f"/v1/engagements/{eng['id']}/imports", json={"mapping_id": "builtin:bank-generic-v1", "document_id": doc["id"]})
    with tenant_session(uuid.UUID(admin.firm_id)) as db:
        for t in db.scalars(select(Transaction).where(Transaction.document_id == uuid.UUID(doc["id"]))):
            t.account_code = {"Rent": "Rent", "Customer receipt": "Acme Customer"}.get(t.description)
    r = admin.get(f"/v1/engagements/{eng['id']}/tally/export.xml?bank_ledger=HDFC%20Bank")
    out = tally.parse_xml(r.content, {})
    types = sorted(v["voucher_type"] for v in out["vouchers"])
    assert types == ["Payment", "Receipt"] and all(v["balanced"] for v in out["vouchers"])
    rep = admin.get(f"/v1/engagements/{eng['id']}/tally/export-report?bank_ledger=HDFC%20Bank").json()
    assert rep["excluded_count"] == 1 and rep["excluded"][0]["reason"] == "transaction has no account code"
    assert rep["mapping_exceptions"]["uncoded_transactions"]


def test_F045_tally_daybook_csv_import(app):
    admin, cl, eng = setup_firm(app)
    data = ("Date,Particulars,Vch Type,Vch No.,Debit,Credit\n"
            "5-Apr-25,Rent,Payment,1,\"25,000.00\",\n"
            "10-Apr-25,Acme Customer,Sales,INV-7,\"1,18,000.00\",\n"
            "12-Apr-25,HDFC Bank,Receipt,3,,\"50,000.00\"\n"
            ",Grand Total,,,\"1,43,000.00\",\"50,000.00\"\n").encode()
    doc = upload(admin, eng["id"], "daybook.csv", data, "text/csv")
    r = admin.post(f"/v1/engagements/{eng['id']}/imports",
                   json={"mapping_id": "builtin:tally-daybook-csv-v1", "document_id": doc["id"]}).json()
    assert r["summary"]["created"] == 3 and r["summary"]["skipped_summary"] == 1 and r["summary"]["errors"] == 0
    txns = _txns(admin, eng["id"])
    assert [(t.account_code, t.amount_paise, t.direction, t.section) for t in txns] == [
        ("Rent", 2500000, "dr", "Payment"), ("Acme Customer", 11800000, "dr", "Sales"), ("HDFC Bank", 5000000, "cr", "Receipt")]
    assert txns[0].txn_date.isoformat() == "2025-04-05"


def test_F045_supported_formats_documented(app):
    admin, cl, eng = setup_firm(app)
    f = admin.get("/v1/integrations/tally/formats").json()
    assert any("TallyPrime" in x for x in f["import"]) and "fixture" in f["validation"]


def test_F045_bad_xml_rejected(app):
    admin, cl, eng = setup_firm(app)
    r = admin.post(f"/v1/engagements/{eng['id']}/tally/import", files=[("file", ("x.xml", b"<NOTTALLY/>", "application/xml"))])
    assert r.status_code == 422 and "ENVELOPE" in r.text
