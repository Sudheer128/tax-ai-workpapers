"""Foundation acceptance tests: F-002, F-003, F-005, F-040, F-049 (T-001), F-050, F-051, F-053 (T-009), F-054."""
import uuid
from pathlib import Path

import pyotp
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from helpers import invite, make_pdf, new_engagement, new_firm


# ---------------------------------------------------------------- F-051 auth / MFA / RBAC

def test_signup_requires_mfa_before_access(app):
    http = TestClient(app)
    r = http.post("/v1/auth/signup", json={"firm_name": "MFA Co", "name": "A", "email": f"m{uuid.uuid4().hex[:6]}@x.com",
                                          "password": "correct-horse-1"})
    tok = r.json()["token"]
    assert http.get("/v1/clients", headers={"Authorization": f"Bearer {tok}"}).status_code == 401


def test_login_then_mfa_verify(app):
    a = new_firm(app)
    http = TestClient(app)
    r = http.post("/v1/auth/login", json={"email": a.email, "password": "correct-horse-1"})
    assert r.json()["mfa_required"] is True
    tok = r.json()["token"]
    h = {"Authorization": f"Bearer {tok}"}
    assert http.get("/v1/clients", headers=h).status_code == 401
    assert http.post("/v1/auth/mfa/verify", headers=h, json={"code": "000000"}).status_code == 400
    assert http.post("/v1/auth/mfa/verify", headers=h, json={"code": pyotp.TOTP(a.totp).now()}).status_code == 200
    assert http.get("/v1/clients", headers=h).status_code == 200


def test_bad_password_throttled(app):
    a = new_firm(app)
    http = TestClient(app)
    for _ in range(5):
        assert http.post("/v1/auth/login", json={"email": a.email, "password": "wrong-password"}).status_code == 401
    assert http.post("/v1/auth/login", json={"email": a.email, "password": "correct-horse-1"}).status_code == 429


def test_logout_revokes_session(app):
    a = new_firm(app)
    assert a.post("/v1/auth/logout").status_code == 200
    assert a.get("/v1/clients").status_code == 401


def test_least_privilege_roles(app):
    admin = new_firm(app)
    e = new_engagement(admin)
    preparer = invite(app, admin, "preparer")
    assert preparer.post("/v1/auth/invitations", json={"email": "x@y.com", "role": "preparer"}).status_code == 403
    assert preparer.patch("/v1/firm/settings", json={"four_eyes": False}).status_code == 403
    # Client sees only its own client's engagements.
    other = new_engagement(admin, client_name="Other Client")
    cl = invite(app, admin, "client", client_id=e["client"]["id"])
    ids = {x["id"] for x in cl.get("/v1/engagements").json()}
    assert ids == {e["engagement"]["id"]}
    assert cl.get(f"/v1/engagements/{other['engagement']['id']}").status_code == 404
    assert cl.post("/v1/clients", json={"name": "Nope"}).status_code == 403


# ---------------------------------------------------------------- F-049 / T-001 tenant isolation

def test_cross_tenant_access_denied(app):
    a, b = new_firm(app, "Firm A"), new_firm(app, "Firm B")
    ea = new_engagement(a)
    up = a.post(f"/v1/engagements/{ea['engagement']['id']}/documents",
                files=[("files", ("a.pdf", make_pdf(["Secret A"]), "application/pdf"))]).json()
    doc_id = up["results"][0]["document"]["id"]
    assert b.get("/v1/clients").json() == []
    assert b.get(f"/v1/engagements/{ea['engagement']['id']}").status_code == 404
    r = b.get(f"/v1/documents/{doc_id}")
    assert r.status_code == 404 and "Secret" not in r.text and "a.pdf" not in r.text
    assert b.get(f"/v1/documents/{doc_id}/file").status_code == 404
    assert b.post(f"/v1/engagements/{ea['engagement']['id']}/documents",
                  files=[("files", ("x.pdf", make_pdf(["x"]), "application/pdf"))]).status_code == 404


def test_rls_enforced_in_database(test_database):
    """Even raw SQL as the app role cannot read or write another firm's rows."""
    from taxai.db import tenant_session
    from taxai.models import Client, Firm
    fa, fb = uuid.uuid4(), uuid.uuid4()
    for f in (fa, fb):
        with tenant_session(f) as db:
            db.add(Firm(id=f, name=str(f), slug=str(f)))
    with tenant_session(fa) as db:
        db.add(Client(firm_id=fa, name="A-only"))
    with tenant_session(fb) as db:
        assert db.execute(text("select count(*) from clients where name='A-only'")).scalar() == 0
    with pytest.raises(Exception):
        with tenant_session(fb) as db:
            db.add(Client(firm_id=fa, name="planted"))
    with tenant_session(None) as db:  # no context = no rows
        assert db.execute(text("select count(*) from clients")).scalar() == 0


# ---------------------------------------------------------------- F-040 audit / F-050 encryption

def test_audit_is_append_only(test_database):
    from taxai.db import tenant_session
    with pytest.raises(Exception):
        with tenant_session(uuid.uuid4()) as db:
            db.execute(text("update audit_events set action='tampered'"))


def test_audit_records_actor_and_prior_value(app):
    a = new_firm(app)
    a.patch("/v1/firm/settings", json={"four_eyes": False})
    ev = next(x for x in a.get("/v1/audit").json() if x["action"] == "firm.settings_changed")
    assert ev["actor_id"] == a.user_id and ev["before"]["four_eyes"] is True and ev["after"]["four_eyes"] is False


def test_files_encrypted_at_rest(app):
    from pathlib import Path
    from taxai.config import get_settings
    a = new_firm(app)
    e = new_engagement(a)
    marker = "PLAINTEXT-MARKER-9137"
    a.post(f"/v1/engagements/{e['engagement']['id']}/documents",
           files=[("files", ("m.csv", f"date,desc\n2025-04-01,{marker}\n".encode(), "text/csv"))])
    blobs = [p.read_bytes() for p in Path(get_settings().storage_dir).rglob("*") if p.is_file()]
    assert blobs and all(marker.encode() not in b for b in blobs)


def _use_keys(monkeypatch, master: str, previous: str = "") -> None:
    from taxai.config import get_settings
    monkeypatch.setenv("TAXAI_MASTER_KEY", master)
    monkeypatch.setenv("TAXAI_PREVIOUS_MASTER_KEYS", previous)
    get_settings.cache_clear()


def test_F050_key_rotation_blobs_and_legacy_format(monkeypatch):
    import base64
    import os

    import pytest
    from taxai.config import get_settings
    from taxai.security import AESGCM, current_key_id, decrypt_blob, encrypt_blob, rewrap_blob
    old, new = (base64.b64encode(os.urandom(32)).decode() for _ in range(2))
    try:
        _use_keys(monkeypatch, old)
        blob = encrypt_blob(b"secret")
        assert blob[:4] == b"TXE2" and rewrap_blob(blob) is None
        # a TXE1 blob (written before rotation support) still reads
        dk, nk, nd = AESGCM.generate_key(bit_length=256), os.urandom(12), os.urandom(12)
        legacy = b"TXE1" + nk + AESGCM(base64.b64decode(old)).encrypt(nk, dk, b"dk") + nd + AESGCM(dk).encrypt(nd, b"v1", None)
        assert decrypt_blob(legacy) == b"v1"
        _use_keys(monkeypatch, new)  # old key forgotten too early: clear error, no garbage
        with pytest.raises(ValueError, match="not configured"):
            decrypt_blob(blob)
        _use_keys(monkeypatch, new, old)
        assert decrypt_blob(blob) == b"secret" and decrypt_blob(legacy) == b"v1"
        moved, moved_legacy = rewrap_blob(blob), rewrap_blob(legacy)
        assert moved[4:12].hex() == current_key_id() and moved[72:] == blob[72:]  # payload untouched
        _use_keys(monkeypatch, new)
        assert decrypt_blob(moved) == b"secret" and decrypt_blob(moved_legacy) == b"v1"
    finally:
        monkeypatch.undo()
        get_settings.cache_clear()


def test_F050_rekey_command_rewraps_files_and_db_columns(app, monkeypatch):
    import base64
    import os

    from taxai import rekey
    from taxai.config import get_settings
    a = new_firm(app)  # has an encrypted MFA secret
    eid = new_engagement(a)["engagement"]["id"]
    doc = a.post(f"/v1/engagements/{eid}/documents",
                 files=[("files", ("k.csv", b"date,desc,amount\n2025-04-01,KEYROT,10\n", "text/csv"))]).json()["results"][0]
    original = get_settings().master_key
    new = base64.b64encode(os.urandom(32)).decode()
    try:
        _use_keys(monkeypatch, new, original)
        assert rekey.main([]) == 0
        _use_keys(monkeypatch, new)  # old key removed: everything must still decrypt
        assert b"KEYROT" in a.get(f"/v1/documents/{doc['document']['id']}/file").content
        assert a.post("/v1/auth/mfa/verify", json={"code": pyotp.TOTP(a.totp).now()}).status_code == 200  # MFA secret column
    finally:
        _use_keys(monkeypatch, original, new)  # rotate back so later tests keep working
        rekey.main([])
        monkeypatch.undo()
        get_settings.cache_clear()


def test_mfa_secret_encrypted(test_database):
    from taxai.db import new_session
    from taxai.security import decrypt_str, encrypt_str
    assert decrypt_str(encrypt_str("JBSWY3DPEHPK3PXP")) == "JBSWY3DPEHPK3PXP"
    db = new_session()
    secrets = [r[0] for r in db.execute(text("select mfa_secret_enc from users where mfa_secret_enc is not null"))]
    db.close()
    assert all(len(s) > 60 for s in secrets)


# ---------------------------------------------------------------- F-003 / F-005 / F-053 upload safety

def test_upload_needs_client_data_consent_first(app):
    a = new_firm(app)
    cl = a.post("/v1/clients", json={"name": "No consent yet"}).json()
    eid = a.post("/v1/engagements", json={"client_id": cl["id"], "name": "x", "financial_year": "2025-26"}).json()["id"]
    csv = [("files", ("b.csv", b"date,description,amount\n2025-04-01,x,1\n", "text/csv"))]
    r = a.post(f"/v1/engagements/{eid}/documents", files=csv)
    assert r.status_code == 428 and r.json()["detail"]["code"] == "client_consent_required"
    assert a.post(f"/v1/engagements/{eid}/uploads", json={"filename": "b.csv", "size_bytes": 10}).status_code == 428
    st = a.get(f"/v1/clients/{cl['id']}/data-consent").json()
    assert st["required"] and not st["accepted"] and "authorised" in st["statement"]
    assert a.post(f"/v1/clients/{cl['id']}/data-consent", json={"accept": True, "statement_version": "old"}).status_code == 422
    preparer = invite(app, a, "preparer")
    ok = preparer.post(f"/v1/clients/{cl['id']}/data-consent", json={"accept": True, "statement_version": st["statement_version"]})
    assert ok.json()["accepted"] and ok.json()["accepted_by"] == preparer.user_id
    assert a.post(f"/v1/engagements/{eid}/documents", files=csv).json()["results"][0]["ok"]
    actions = [e["action"] for e in a.get("/v1/audit").json()]
    assert "client.data_consent_given" in actions
    # withdrawal blocks further uploads; a firm admin can switch the gate off
    a.post(f"/v1/clients/{cl['id']}/data-consent", json={"accept": False})
    assert a.post(f"/v1/engagements/{eid}/documents", files=csv).status_code == 428
    a.patch("/v1/firm/settings", json={"require_client_consent": False})
    assert a.post(f"/v1/engagements/{eid}/documents", files=csv).status_code == 200


def test_F003_resumable_upload_survives_a_dropped_connection(app):
    from taxai.config import get_settings
    a = new_firm(app)
    eid = new_engagement(a)["engagement"]["id"]
    rows = "".join(f"2025-04-{d:02d},RESUME-{d},{d}00\n" for d in range(1, 29))
    data = ("date,description,amount\n" + rows * 40).encode()
    s = a.post(f"/v1/engagements/{eid}/uploads", json={"filename": "big.csv", "size_bytes": len(data)})
    assert s.status_code == 201, s.text
    up = s.json()
    third = len(data) // 3
    put = lambda off, chunk: a.put(f"/v1/uploads/{up['id']}/chunk", params={"offset": off}, content=chunk)  # noqa: E731
    assert put(0, data[:third]).json()["received"] == third
    # connection drops; the client asks where to resume, and a stale retry of chunk 1 is refused
    assert a.get(f"/v1/uploads/{up['id']}").json()["received"] == third
    assert put(0, data[:third]).status_code == 409
    assert a.post(f"/v1/uploads/{up['id']}/complete").status_code == 409  # not all bytes yet
    assert put(third, data[third:]).json()["received"] == len(data)
    # chunks at rest are encrypted, like every stored object
    blobs = [p.read_bytes() for p in Path(get_settings().storage_dir).rglob("*") if up["id"] in p.as_posix() and p.is_file()]
    assert blobs and all(b"RESUME-" not in b for b in blobs)
    done = a.post(f"/v1/uploads/{up['id']}/complete").json()
    assert done["ok"] and done["document"]["size_bytes"] == len(data)
    assert a.get(f"/v1/documents/{done['document']['id']}/file").content == data
    assert not [p for p in Path(get_settings().storage_dir).rglob("*") if up["id"] in p.as_posix() and p.is_file()]
    assert a.post(f"/v1/uploads/{up['id']}/complete").json()["document"]["id"] == done["document"]["id"]  # idempotent
    # same safety checks as a normal upload; other firms cannot see the session
    eicar = b"X5O!P%@AP[4\\PZX54(P^)7CC)7}$EICAR-STANDARD-ANTIVIRUS-TEST-FILE!$H+H*"
    bad =a.post(f"/v1/engagements/{eid}/uploads", json={"filename": "v.pdf", "size_bytes": len(eicar)}).json()
    put2 = a.put(f"/v1/uploads/{bad['id']}/chunk", params={"offset": 0}, content=eicar)
    assert put2.status_code == 200
    r = a.post(f"/v1/uploads/{bad['id']}/complete").json()
    assert r["ok"] is False and "malware" in r["error"]
    assert new_firm(app, "Other").get(f"/v1/uploads/{up['id']}").status_code == 404
    too_big = get_settings().max_upload_mb * 1024 * 1024 + 1
    assert a.post(f"/v1/engagements/{eid}/uploads", json={"filename": "x.pdf", "size_bytes": too_big}).status_code == 413


def test_upload_mixed_batch_keeps_good_files(app):
    a = new_firm(app)
    eid = new_engagement(a)["engagement"]["id"]
    eicar = b"X5O!P%@AP[4\\PZX54(P^)7CC)7}$EICAR-STANDARD-ANTIVIRUS-TEST-FILE!$H+H*"
    js_pdf = b"%PDF-1.4\n1 0 obj << /OpenAction << /S /JavaScript /JS (app.alert(1)) >> >> endobj\n%%EOF"
    r = a.post(f"/v1/engagements/{eid}/documents", files=[
        ("files", ("good.pdf", make_pdf(["Bank statement"]), "application/pdf")),
        ("files", ("virus.txt", eicar, "text/plain")),
        ("files", ("evil.pdf", js_pdf, "application/pdf")),
        ("files", ("fake.pdf", b"MZ\x90\x00 not a pdf", "application/pdf")),
        ("files", ("tool.exe", b"MZ", "application/octet-stream")),
        ("files", ("ledger.csv", b"date,amount\n2025-04-01,100\n", "text/csv")),
    ]).json()["results"]
    ok = {x["filename"]: x["ok"] for x in r}
    assert ok == {"good.pdf": True, "virus.txt": False, "evil.pdf": False, "fake.pdf": False, "tool.exe": False, "ledger.csv": True}
    docs = a.get(f"/v1/engagements/{eid}/documents").json()
    assert {d["original_filename"] for d in docs} == {"good.pdf", "ledger.csv"}
    assert all(d["status"] in ("ready", "needs_review") for d in docs)


def test_exact_duplicate_held_for_resolution(app):
    a = new_firm(app)
    eid = new_engagement(a)["engagement"]["id"]
    pdf = make_pdf(["Same file"])
    a.post(f"/v1/engagements/{eid}/documents", files=[("files", ("one.pdf", pdf, "application/pdf"))])
    r = a.post(f"/v1/engagements/{eid}/documents", files=[("files", ("two.pdf", pdf, "application/pdf"))]).json()
    d = r["results"][0]["document"]
    assert d["status"] == "duplicate" and d["duplicate_of"]
    assert a.post(f"/v1/documents/{d['id']}/resolve-duplicate", json={"action": "discard"}).json()["status"] == "rejected"


def test_macro_workbook_rejected(app):
    import io, zipfile
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("[Content_Types].xml", "<Types/>")
        z.writestr("xl/vbaProject.bin", b"macro")
    a = new_firm(app)
    eid = new_engagement(a)["engagement"]["id"]
    r = a.post(f"/v1/engagements/{eid}/documents", files=[("files", ("m.xlsx", buf.getvalue(), "application/octet-stream"))])
    assert r.json()["results"][0]["ok"] is False


# ---------------------------------------------------------------- F-054 idempotent jobs

def test_job_idempotency_and_failure_recorded(test_database):
    from taxai import jobs
    from taxai.db import tenant_session
    from taxai.models import Firm, JobRun
    calls = []

    @jobs.handler("t_count")
    def _count(db, firm_id, payload):
        calls.append(payload["n"])

    @jobs.handler("t_fail")
    def _fail(db, firm_id, payload):
        raise ValueError("boom")

    fid = uuid.uuid4()
    with tenant_session(fid) as db:
        db.add(Firm(id=fid, name="j", slug=f"j-{fid.hex[:6]}"))
    with tenant_session(fid) as db:
        jobs.enqueue(db, fid, "t_count", "k1", {"n": 1})
    with tenant_session(fid) as db:
        jobs.enqueue(db, fid, "t_count", "k1", {"n": 1})  # same key: must not run again
        jobs.enqueue(db, fid, "t_fail", "k2", {})
    assert calls == [1]
    with tenant_session(fid) as db:
        jr = db.query(JobRun).filter_by(idempotency_key="t_fail:k2").one()
        assert jr.status == "failed" and "boom" in jr.error


def test_engagement_tax_law_by_year(app):
    a = new_firm(app)
    assert new_engagement(a, fy="2025-26")["engagement"]["tax_law"] == "ITA1961"
    assert new_engagement(a, fy="2026-27", client_name="New Act")["engagement"]["tax_law"] == "ITA2025"
    cl = a.post("/v1/clients", json={"name": "Bad FY"}).json()
    assert a.post("/v1/engagements", json={"client_id": cl["id"], "name": "x", "financial_year": "2025-27"}).status_code == 422


def test_engagement_type_must_be_known(app):
    a = new_firm(app)
    cl = a.post("/v1/clients", json={"name": "Types"}).json()
    new = lambda t: a.post("/v1/engagements", json={"client_id": cl["id"], "name": t, "financial_year": "2025-26",  # noqa: E731
                                                     "engagement_type": t})
    assert new("itr_individual").status_code == 422  # would otherwise get an empty checklist
    ok = new(" GST ")
    assert ok.status_code == 201 and ok.json()["engagement_type"] == "gst"
    assert a.get(f"/v1/engagements/{ok.json()['id']}/checklist").json()


def test_mfa_disabled_switch_is_dev_only(app, monkeypatch):
    from taxai.config import get_settings
    a = new_firm(app)  # has MFA enrolled
    http = TestClient(app)
    try:
        monkeypatch.setenv("TAXAI_MFA_DISABLED", "true")
        get_settings.cache_clear()
        r = http.post("/v1/auth/login", json={"email": a.email, "password": "correct-horse-1"}).json()
        assert r["mfa_required"] is False and r["mfa_enroll_required"] is False and r["mfa_passed"] is True
        assert http.get("/v1/clients", headers={"Authorization": f"Bearer {r['token']}"}).status_code == 200
        s = http.post("/v1/auth/signup", json={"firm_name": "No MFA Co", "name": "B", "email": f"n{uuid.uuid4().hex[:6]}@x.com",
                                               "password": "correct-horse-1"}).json()
        assert s["mfa_enroll_required"] is False
        assert http.get("/v1/clients", headers={"Authorization": f"Bearer {s['token']}"}).status_code == 200

        monkeypatch.setenv("TAXAI_ENV", "prod")  # never honoured in production
        get_settings.cache_clear()
        r = http.post("/v1/auth/login", json={"email": a.email, "password": "correct-horse-1"}).json()
        assert r["mfa_required"] is True and r["mfa_passed"] is False
    finally:
        monkeypatch.undo()
        get_settings.cache_clear()
