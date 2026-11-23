"""F-008 email / cloud ingestion: per-engagement unguessable inbox, signed provider webhook, MIME attachments
through ingest(source="email"), wrong-client files held (never silently assigned), duplicates flagged,
Drive and Outlook adapters, consent per source ("Duplicates and wrong-client files flagged, not silently assigned")."""
import base64
import hashlib
import hmac
import re
import time
from email.message import EmailMessage

import httpx
import pytest

from helpers import make_pdf
from test_integrations_kit import fake_server, integ_env, setup_firm, upload  # noqa: F401

SECRET = "whk_test_secret"
OWN_PAN, OTHER_PAN = "ABCPK1234F", "ZZZPX9999Q"


@pytest.fixture
def inbound(monkeypatch):
    return integ_env(monkeypatch, inbound_webhook_secret=SECRET, mailgun_signing_key="mg-key",
                     inbound_email_domain="in.taxai.test")


def _mime(to: str, attachments: list[tuple[str, bytes, str]], subject="Docs for ITR", body="PFA") -> bytes:
    m = EmailMessage()
    m["From"] = "client@example.com"
    m["To"] = to
    m["Subject"] = subject
    m["Message-ID"] = f"<{time.time_ns()}@example.com>"
    m.set_content(body)
    for name, data, mime in attachments:
        main, sub = mime.split("/")
        m.add_attachment(data, maintype=main, subtype=sub, filename=name)
    return m.as_bytes()


def _post(http, raw: bytes, ts: int | None = None, secret: str = SECRET):
    ts = ts or int(time.time())
    sig = "sha256=" + hmac.new(secret.encode(), str(ts).encode() + b"." + raw, hashlib.sha256).hexdigest()
    return http.post("/v1/inbound/email", content=raw, headers={
        "Content-Type": "message/rfc822", "X-TaxAI-Timestamp": str(ts), "X-TaxAI-Signature": sig})


def _setup(app):
    admin, cl, eng = setup_firm(app, "Ravi Kumar", OWN_PAN)
    other = admin.post("/v1/clients", json={"name": "Sunita Sharma", "pan": OTHER_PAN}).json()
    addr = admin.get(f"/v1/engagements/{eng['id']}/inbox-address").json()
    return admin, eng, other, addr


def test_F008_inbox_address_unguessable_and_stable(app, inbound):
    admin, eng, other, addr = _setup(app)
    assert re.fullmatch(r"e-[a-z2-7]{24}@in\.taxai\.test", addr["address"])
    assert admin.get(f"/v1/engagements/{eng['id']}/inbox-address").json()["address"] == addr["address"]
    eng2 = admin.post("/v1/engagements", json={"client_id": eng["client_id"], "name": "B", "financial_year": "2024-25"}).json()
    assert admin.get(f"/v1/engagements/{eng2['id']}/inbox-address").json()["address"] != addr["address"]
    consents = admin.get("/v1/integrations/consents").json()
    assert any(c["source"] == "email" and c["engagement_id"] == eng["id"] for c in consents)


def test_F008_email_attachments_ingested_wrong_client_held_duplicates_flagged(app, inbound):
    admin, eng, other, addr = _setup(app)
    good = make_pdf(["Form 16 Part B", f"PAN of employee: {OWN_PAN}", "Gross salary 12,00,000"])
    wrong = make_pdf(["Form 16 Part B", f"PAN of employee: {OTHER_PAN}"])
    by_name = make_pdf(["Bank statement", "Account holder: Sunita Sharma"])
    already = make_pdf(["Rent receipt", f"Tenant PAN {OWN_PAN}"])
    upload(admin, eng["id"], "rent.pdf", already, "application/pdf")
    eicar = b"X5O!P%@AP[4\\PZX54(P^)7CC)7}$EICAR-STANDARD-ANTIVIRUS-TEST-FILE!$H+H*"
    raw = _mime(f"Ravi <{addr['address']}>", [
        ("form16.pdf", good, "application/pdf"), ("form16-sunita.pdf", wrong, "application/pdf"),
        ("stmt.pdf", by_name, "application/pdf"), ("rent-copy.pdf", already, "application/pdf"),
        ("virus.txt", eicar, "text/plain")])
    r = _post(admin.http, raw)
    assert r.status_code == 200, r.text
    items = {i["filename"]: i for i in r.json()["items"]}
    assert items["form16.pdf"]["status"] == "ingested" and items["form16.pdf"]["detection"]["verdict"] == "match"
    held = items["form16-sunita.pdf"]
    assert held["status"] == "held_wrong_client" and held["document_id"] is None
    assert held["detection"]["suggested_client_id"] == other["id"] and OTHER_PAN in held["detection"]["pans_found"]
    assert items["stmt.pdf"]["status"] == "held_wrong_client" and items["stmt.pdf"]["detection"]["basis"] == "name"
    assert items["rent-copy.pdf"]["status"] == "duplicate"
    assert items["virus.txt"]["status"] == "rejected" and "malware" in items["virus.txt"]["reason"]
    docs = admin.get(f"/v1/engagements/{eng['id']}/documents").json()
    names = {d["original_filename"]: d for d in docs}
    assert names["form16.pdf"]["source"] == "email"
    assert "form16-sunita.pdf" not in names and "stmt.pdf" not in names  # never silently assigned
    assert names["rent-copy.pdf"]["status"] == "duplicate"
    assert {h["filename"] for h in admin.get("/v1/inbound/held").json()} == {"form16-sunita.pdf", "stmt.pdf"}


def test_F008_email_level_identity_used_when_document_has_none(app, inbound):
    admin, eng, other, addr = _setup(app)
    csv_bytes = b"Date,Amount\n01/04/2025,100\n"
    raw = _mime(addr["address"], [("ledger.csv", csv_bytes, "text/csv")], subject=f"Ledger for PAN {OTHER_PAN}")
    item = _post(admin.http, raw).json()["items"][0]
    assert item["status"] == "held_wrong_client" and item["detection"]["evidence"] == "email"
    raw = _mime(addr["address"], [("ledger2.csv", b"Date,Amount\n02/04/2025,5\n", "text/csv")], subject="Ledger")
    item = _post(admin.http, raw).json()["items"][0]
    assert item["status"] == "ingested" and item["detection"]["verdict"] == "unknown"


def test_F008_held_item_assign_and_discard(app, inbound):
    admin, eng, other, addr = _setup(app)
    other_eng = admin.post("/v1/engagements", json={"client_id": other["id"], "name": "Sunita ITR", "financial_year": "2025-26"}).json()
    raw = _mime(addr["address"], [("a.pdf", make_pdf([f"PAN {OTHER_PAN}"]), "application/pdf"),
                                  ("b.pdf", make_pdf([f"PAN {OTHER_PAN} copy"]), "application/pdf")])
    items = _post(admin.http, raw).json()["items"]
    a, b = items
    assert admin.post(f"/v1/inbound/items/{a['id']}/assign", json={"engagement_id": other_eng["id"]}).status_code == 422
    r = admin.post(f"/v1/inbound/items/{a['id']}/assign", json={"engagement_id": other_eng["id"], "reason": "belongs to Sunita"})
    assert r.status_code == 200 and r.json()["status"] == "assigned"
    docs = admin.get(f"/v1/engagements/{other_eng['id']}/documents").json()
    assert [d["original_filename"] for d in docs] == ["a.pdf"] and docs[0]["source"] == "email"
    assert admin.post(f"/v1/inbound/items/{a['id']}/assign", json={"engagement_id": other_eng["id"], "reason": "again"}).status_code == 409
    r = admin.post(f"/v1/inbound/items/{b['id']}/discard", json={"reason": "not needed"})
    assert r.json()["status"] == "discarded"
    assert admin.get("/v1/inbound/held").json() == []
    audit = admin.get("/v1/audit?entity_type=inbound_item").json()
    assert {"inbound.held", "inbound.assigned", "inbound.discarded"} <= {x["action"] for x in audit}


def test_F008_webhook_signature_replay_and_routing(app, inbound):
    admin, eng, other, addr = _setup(app)
    raw = _mime(addr["address"], [("x.csv", b"a,b\n1,2\n", "text/csv")])
    assert _post(admin.http, raw, secret="wrong").status_code == 401
    assert _post(admin.http, raw, ts=int(time.time()) - 3600).status_code == 401
    assert admin.http.post("/v1/inbound/email", content=raw).status_code == 401
    first = _post(admin.http, raw)
    assert first.status_code == 200 and len(first.json()["items"]) == 1
    replay = _post(admin.http, raw).json()
    assert replay["duplicate_delivery"] is True and replay["items"] == []
    unknown = _mime("e-aaaaaaaaaaaaaaaaaaaaaaaa@in.taxai.test", [("y.csv", b"a\n1\n", "text/csv")])
    assert _post(admin.http, unknown).status_code == 404
    # Rotating the address disables the old one.
    admin.post(f"/v1/engagements/{eng['id']}/inbox-address/rotate")
    again = _mime(addr["address"], [("z.csv", b"a\n2\n", "text/csv")])
    assert _post(admin.http, again).status_code == 410


def test_F008_not_configured_and_consent_revocation(app, monkeypatch):
    integ_env(monkeypatch, inbound_webhook_secret=None, inbound_email_domain="in.taxai.test")
    admin, eng, other, addr = _setup(app)
    raw = _mime(addr["address"], [("x.csv", b"a\n1\n", "text/csv")])
    assert _post(admin.http, raw).status_code == 503
    integ_env(monkeypatch, inbound_webhook_secret=SECRET)
    cs = next(c for c in admin.get("/v1/integrations/consents").json() if c["source"] == "email")
    assert admin.delete(f"/v1/integrations/consents/{cs['id']}").json()["active"] is False
    assert _post(admin.http, raw).status_code == 410


def test_F008_mailgun_format(app, inbound):
    admin, eng, other, addr = _setup(app)
    raw = _mime(addr["address"], [("mg.csv", b"a\n1\n", "text/csv")])
    ts, tok = str(int(time.time())), "random-token-123"
    sig = hmac.new(b"mg-key", (ts + tok).encode(), hashlib.sha256).hexdigest()
    form = {"timestamp": ts, "token": tok, "signature": sig, "recipient": addr["address"]}
    r = admin.http.post("/v1/inbound/email?provider=mailgun", data=form,
                        files={"body-mime": ("message.mime", raw, "message/rfc822")})
    assert r.status_code == 200, r.text
    assert r.json()["items"][0]["status"] == "ingested"
    bad = admin.http.post("/v1/inbound/email?provider=mailgun", data={**form, "signature": "00"},
                          files={"body-mime": ("message.mime", raw, "message/rfc822")})
    assert bad.status_code == 401


DRIVE = "https://www.googleapis.com/drive/v3"
GRAPH = "https://graph.microsoft.com/v1.0"


def test_F008_drive_import_requires_consent_and_flags_wrong_client(app, fake_server):  # noqa: F811
    admin, eng, other, addr = _setup(app)
    pdf_ok, pdf_wrong = make_pdf([f"AIS for PAN {OWN_PAN}"]), make_pdf([f"AIS for PAN {OTHER_PAN}"])
    seen_auth = []

    def files(r: httpx.Request):
        seen_auth.append(r.headers["authorization"])
        fid = r.url.path.split("/files/")[1].split("/")[0]
        if r.url.path.endswith("/export"):
            import io
            import openpyxl
            wb = openpyxl.Workbook()
            wb.active.append(["Interest", 1200])
            buf = io.BytesIO()
            wb.save(buf)
            return httpx.Response(200, content=buf.getvalue())
        meta = {"f1": {"id": "f1", "name": "ais.pdf", "mimeType": "application/pdf", "size": "100"},
                "f2": {"id": "f2", "name": "ais-other.pdf", "mimeType": "application/pdf", "size": "100"},
                "f3": {"id": "f3", "name": "Interest sheet", "mimeType": "application/vnd.google-apps.spreadsheet"}}
        if fid not in meta:
            return httpx.Response(404, json={"error": {"code": 404}})
        if r.url.params.get("alt") == "media":
            return httpx.Response(200, content={"f1": pdf_ok, "f2": pdf_wrong}[fid])
        return httpx.Response(200, json=meta[fid])

    fake_server.add("GET", f"{DRIVE}/files/", files)
    body = {"engagement_id": eng["id"], "file_ids": ["f1", "f2", "f3", "missing"], "access_token": "ya29.user-token"}
    assert admin.post("/v1/integrations/drive/import", json=body).status_code == 412
    assert admin.post("/v1/integrations/consents", json={"source": "drive", "scope": "Google Drive picker, drive.file"}).status_code == 201
    r = admin.post("/v1/integrations/drive/import", json=body)
    assert r.status_code == 200, r.text
    res = {x["external_ref"]: x for x in r.json()["results"]}
    assert res["drive:f1"]["item"]["status"] == "ingested"
    assert res["drive:f2"]["item"]["status"] == "held_wrong_client"
    assert res["drive:f3"]["item"]["status"] == "ingested" and res["drive:f3"]["item"]["filename"] == "Interest sheet.xlsx"
    assert res["drive:missing"]["ok"] is False and "404" in res["drive:missing"]["error"]
    assert set(seen_auth) == {"Bearer ya29.user-token"}
    docs = {d["original_filename"]: d for d in admin.get(f"/v1/engagements/{eng['id']}/documents").json()}
    assert docs["ais.pdf"]["source"] == "drive" and "ais-other.pdf" not in docs


def test_F008_outlook_import_via_graph(app, fake_server):  # noqa: F811
    admin, eng, other, addr = _setup(app)
    admin.post("/v1/integrations/consents", json={"source": "outlook", "scope": "Microsoft Graph Mail.Read (delegated)"})
    small, big = make_pdf([f"Form 26AS PAN {OWN_PAN}"]), make_pdf(["Large statement", f"PAN {OWN_PAN}"])
    fake_server.add("GET", f"{GRAPH}/me/messages/m1", lambda r: httpx.Response(200, json={
        "id": "m1", "subject": "26AS", "bodyPreview": "Please find attached"}))
    fake_server.add("GET", f"{GRAPH}/me/messages/m1/attachments/a2/$value", lambda r: httpx.Response(200, content=big))
    fake_server.add("GET", f"{GRAPH}/me/messages/m1/attachments", lambda r: httpx.Response(200, json={"value": [
        {"@odata.type": "#microsoft.graph.fileAttachment", "id": "a1", "name": "26as.pdf",
         "contentType": "application/pdf", "contentBytes": base64.b64encode(small).decode()},
        {"@odata.type": "#microsoft.graph.fileAttachment", "id": "a2", "name": "big.pdf", "contentType": "application/pdf"},
        {"@odata.type": "#microsoft.graph.itemAttachment", "id": "a3", "name": "forwarded mail"}]}))
    r = admin.post("/v1/integrations/outlook/import", json={"engagement_id": eng["id"], "message_id": "m1",
                                                            "access_token": "eyJ.graph-token"})
    assert r.status_code == 200, r.text
    items = [x["item"] for x in r.json()["results"]]
    assert [(i["filename"], i["status"], i["source"]) for i in items] == [
        ("26as.pdf", "ingested", "outlook"), ("big.pdf", "ingested", "outlook")]
    fake_server.add("GET", f"{GRAPH}/me/messages/gone", lambda r: httpx.Response(401, json={}))
    r = admin.post("/v1/integrations/outlook/import", json={"engagement_id": eng["id"], "message_id": "gone",
                                                            "access_token": "eyJ.graph-token"})
    assert r.status_code == 502 and "reconnect" in r.text
