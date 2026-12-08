"""F-011 source preview for files without page images: CSV / XLSX rows, text lines, JSON nodes."""
from helpers import new_engagement, new_firm
from taxai.documents.preview import parse_ref
from taxai.synthetic import generate


def _upload_pack(a, eid, wanted):
    files = [f for f in generate("demo") + generate("gst") if f.filename in wanted]
    r = a.post(f"/v1/engagements/{eid}/documents", files=[("files", (f.filename, f.data)) for f in files])
    assert r.status_code == 200 and all(x["ok"] for x in r.json()["results"]), r.text
    return {d["original_filename"]: d for d in a.get(f"/v1/engagements/{eid}/documents").json()}


def test_parse_ref_handles_nested_json_brackets():
    assert parse_ref("[row 57 col 1] 21-11-2025,Godavari") == "row 57 col 1"
    assert parse_ref("[Purchase Register!A15] 2026-03-14,PUR/0010") == "Purchase Register!A15"
    assert parse_ref("[$.data.docdata.b2b[3].inv[0]] 24PHNFG7904L2Z7") == "$.data.docdata.b2b[3].inv[0]"
    assert parse_ref("derived: from the title") is None and parse_ref(None) is None


def test_F011_tabular_and_text_evidence_open_a_highlighted_preview(app):
    a = new_firm(app)
    eid = new_engagement(a)["engagement"]["id"]
    demo = {f.filename for f in generate("demo")}
    ledger = next(n for n in demo if n.endswith(".csv"))
    as26 = next(n for n in demo if n.startswith("Form26AS") and n.endswith(".txt"))
    gst = {f.filename for f in generate("gst")}
    register = next(n for n in gst if n.startswith("Purchase_register"))
    gstr2b = next(n for n in gst if n.startswith("GSTR2B") and n.endswith(".json"))
    docs = _upload_pack(a, eid, {ledger, as26, register, gstr2b})
    txns = a.get(f"/v1/engagements/{eid}/transactions").json()

    def preview_for(name):
        t = next(t for t in txns if t["document_id"] == docs[name]["id"])
        ev = a.get(f"/v1/evidence/transaction/{t['id']}").json()
        assert ev["image_url"] is None and ev["preview_url"], ev
        p = a.get(ev["preview_url"])
        assert p.status_code == 200, p.text
        return t, ev, p.json()

    # CSV ledger: the referenced row is highlighted, the header row stays visible
    t, ev, p = preview_for(ledger)
    hl = [r for r in p["rows"] if r["highlight"]]
    assert p["kind"] == "table" and len(hl) == 1 and hl[0]["n"] == p["highlight_row"]
    assert ",".join(hl[0]["cells"]).rstrip(",") in ev["snippet"]
    assert p["rows"][0]["n"] == 1

    # XLSX register: sheet + cell from "[Sheet!A15]"
    t, ev, p = preview_for(register)
    assert p["kind"] == "table" and p["sheet"] and p["highlight_col"] == 1
    assert any(r["highlight"] and r["n"] == p["highlight_row"] for r in p["rows"])

    # 26AS text: "[line N]" -> that line highlighted, with the lines around it
    t, ev, p = preview_for(as26)
    line = next(x for x in p["lines"] if x["highlight"])
    assert p["kind"] == "text" and line["text"] in ev["snippet"] and len(p["lines"]) > 5

    # GSTR-2B JSON: the referenced node is shown
    t, ev, p = preview_for(gstr2b)
    assert p["kind"] == "json" and p["highlight"] and p["path"] == parse_ref(ev["snippet"])
    assert p["breadcrumbs"][0] == "$" and len(p["breadcrumbs"]) > 2 and p["text"].startswith("{")

    # PDFs keep page images; other firms cannot preview
    other = new_firm(app, "Other")
    assert other.get(f"/v1/documents/{docs[ledger]['id']}/source-preview").status_code == 404
