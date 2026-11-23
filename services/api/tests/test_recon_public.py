"""F-061 public bank reconciliation checker: no auth, nothing stored, sample result + pathway to product."""
import os
import uuid

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text

from taxai.recon import public_tool

URL = "/v1/public/tools/bank-reconciliation"


@pytest.fixture(autouse=True)
def fresh_rate_bucket(monkeypatch):
    monkeypatch.setattr(public_tool, "RATE_KEY_PREFIX", f"taxai:rl:test:{uuid.uuid4().hex}")


def _counts():
    eng = create_engine(os.environ["TAXAI_OWNER_DATABASE_URL"])
    with eng.connect() as c:
        out = {t: c.execute(text(f"select count(*) from {t}")).scalar()
               for t in ("audit_events", "recon_runs", "exceptions", "transactions", "documents", "analytics_events")}
    eng.dispose()
    return out


def test_F061_sample_result_and_pathway_to_product(client):
    before = _counts()
    r = client.post(URL, params={"sample": "true"})  # no auth header at all
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["sample"] is True and body["stored"] is False and "not stored" in body["disclaimer"]
    s = body["summary"]
    assert s["bank_rows"] == 10 and s["ledger_rows"] == 9 and s["matched"] == 5
    assert s["discrepancies_by_kind"]["amount_mismatch"]["amount_paise"] == 8_100_000
    assert s["discrepancies_by_kind"]["ambiguous_match"]["count"] == 2
    mm = next(d for d in body["discrepancies"] if d["kind"] == "amount_mismatch")
    assert mm["amount"] == "₹81,000.00" and mm["bank_row"]["line"] == 6 and mm["ledger_row"]["line"] == 5
    amb = next(d for d in body["discrepancies"] if d["kind"] == "ambiguous_match")
    assert len(amb["candidates"]) == 2 and "Not auto-matched" in amb["explanation"]
    assert body["cta"]["signup_url"].startswith("/signup") and "utm_source=bank-rec-tool" in body["cta"]["signup_url"]
    assert body["cta"]["demo_url"]
    assert _counts() == before  # nothing persisted


def test_F061_uploaded_csvs_autodetect_formats(client):
    bank = ("Statement of account\nAccount: XXXX1234\n\n"
            "Date;Narration;Chq/Ref No;Amount;Dr/Cr\n"
            "02-Jun-2025;UPI-ZOMATO;UPI001;450.00;Dr\n"
            "05-Jun-2025;NEFT-ACME SOFTWARE;N55;\"1,50,000.00\";Cr\n"
            "09-Jun-2025;SALARY JUNE;SAL6;\"85,000.00\";Dr\n"
            "bad-date;junk row;;10;Dr\n").encode()
    ledger = ("Voucher Date,Particulars,Voucher No,Amount\n"
              "2025-06-02,Staff welfare,UPI001,-450.00\n"
              "2025-06-06,Acme Software Pvt Ltd,N55,150000\n"
              "2025-06-30,Rent,R7,-25000\n").encode()
    before = _counts()
    r = client.post(URL, files={"bank": ("bank.csv", bank, "text/csv"), "ledger": ("books.csv", ledger, "text/csv")})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["sample"] is False
    assert body["detected"]["bank"]["columns"]["type"] == "Dr/Cr" and body["detected"]["bank"]["header_line"] == 4
    assert body["detected"]["ledger"]["columns"]["amount"] == "Amount"
    assert any("bad-date" in w for w in body["warnings"])
    s = body["summary"]
    assert s["matched"] == 2 and s["discrepancies"] == 2
    assert s["discrepancies_by_kind"] == {"missing_in_ledger": {"count": 1, "amount_paise": 8_500_000},
                                          "missing_in_bank": {"count": 1, "amount_paise": 2_500_000}}
    assert s["bank_net_paise"] == -45_000 + 15_000_000 - 8_500_000
    assert _counts() == before


def test_F061_limits_and_validation(client, monkeypatch):
    assert client.post(URL).status_code == 422  # neither files nor sample
    big = b"Date,Description,Amount\n" + b"01/04/2025,x,1\n" * 30000
    ok = b"Date,Description,Amount\n01/04/2025,x,1\n"
    assert client.post(URL, files={"bank": ("b.csv", big, "text/csv"), "ledger": ("l.csv", ok, "text/csv")}).status_code == 413
    monkeypatch.setattr(public_tool, "MAX_ROWS", 5)
    many = b"Date,Description,Amount\n" + b"01/04/2025,x,1\n" * 6
    assert client.post(URL, files={"bank": ("b.csv", many, "text/csv"), "ledger": ("l.csv", ok, "text/csv")}).status_code == 413
    nohdr = b"foo,bar\n1,2\n"
    r = client.post(URL, files={"bank": ("b.csv", nohdr, "text/csv"), "ledger": ("l.csv", ok, "text/csv")})
    assert r.status_code == 422 and "header" in r.json()["detail"]


def test_F061_rate_limited_per_ip(client, monkeypatch):
    monkeypatch.setattr(public_tool, "RATE_LIMIT_PER_MINUTE", 2)
    assert client.post(URL, params={"sample": "true"}).status_code == 200
    assert client.post(URL, params={"sample": "true"}).status_code == 200
    r = client.post(URL, params={"sample": "true"})
    assert r.status_code == 429 and r.headers["retry-after"] == "60"


def test_F061_rate_limit_skipped_when_redis_unavailable(client, monkeypatch):
    import redis
    monkeypatch.setattr(public_tool, "RATE_LIMIT_PER_MINUTE", 0)
    monkeypatch.setattr(public_tool, "_redis_client",
                        redis.Redis(host="127.0.0.1", port=1, socket_connect_timeout=0.2, socket_timeout=0.2))
    assert client.post(URL, params={"sample": "true"}).status_code == 200
