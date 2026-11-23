"""Shared fixtures for the docai test files (synthetic documents built with PyMuPDF/Pillow)."""
import contextlib
import io

from taxai.ai import gateway

THRESHOLD = 0.9


def pdf_pages(pages: list[list[str]], fontfile: str | None = None, rotate: dict | None = None,
              metadata: dict | None = None, fonts: dict | None = None) -> bytes:
    """pages: list of line lists. fonts: {(page_idx, line_idx): fontname} to vary typography."""
    import pymupdf as fitz
    doc = fitz.open()
    for pi, lines in enumerate(pages):
        page = doc.new_page()
        y = 72
        for li, line in enumerate(lines):
            kw = {"fontfile": fontfile, "fontname": "indic"} if fontfile else {}
            if fonts and (pi, li) in fonts:
                kw = {"fontname": fonts[(pi, li)]}
            page.insert_text((72, y), line, fontsize=10, **kw)
            y += 14
        if rotate and pi in rotate:
            page.set_rotation(rotate[pi])
    if metadata:
        doc.set_metadata(metadata)
    return doc.tobytes()


def pdf_words(data: bytes, page_no: int = 1) -> tuple[list, float, float]:
    import pymupdf as fitz
    d = fitz.open(stream=data, filetype="pdf")
    p = d[page_no - 1]
    return [[w[0], w[1], w[2], w[3], w[4]] for w in p.get_text("words")], p.rect.width, p.rect.height


def pages_of(data: bytes) -> list[dict]:
    """Page dicts as the pipeline builds them (text + word boxes), without the sandbox."""
    import pymupdf as fitz
    d = fitz.open(stream=data, filetype="pdf")
    return [{"page_no": i, "width": p.rect.width, "height": p.rect.height, "text": p.get_text("text"),
             "words": [[w[0], w[1], w[2], w[3], w[4]] for w in p.get_text("words")], "ocr": False}
            for i, p in enumerate(d, start=1)]


def to_png(data: bytes, dpi: int = 200, transform=None) -> bytes:
    """Render page 1 of a PDF as a 'scan' (optionally blurred/rotated/resized by `transform(PIL.Image)`)."""
    import pymupdf as fitz
    from PIL import Image
    pix = fitz.open(stream=data, filetype="pdf")[0].get_pixmap(dpi=dpi)
    img = Image.open(io.BytesIO(pix.tobytes("png"))).convert("L")
    if transform:
        img = transform(img)
    buf = io.BytesIO()
    img.save(buf, format="PNG", dpi=(dpi, dpi))
    return buf.getvalue()


def upload(actor, eid: str, filename: str, data: bytes) -> dict:
    mime = {"pdf": "application/pdf", "png": "image/png", "csv": "text/csv"}[filename.rsplit(".", 1)[-1]]
    r = actor.post(f"/v1/engagements/{eid}/documents", files=[("files", (filename, data, mime))])
    assert r.status_code == 200, r.text
    res = r.json()["results"][0]
    assert res["ok"], res
    return actor.get(f"/v1/documents/{res['document']['id']}").json()


@contextlib.contextmanager
def offline_handler(task: str, fn):
    """Temporarily replace a deterministic offline AI handler."""
    prev = gateway._offline.get(task)
    gateway.register_offline(task, fn)
    try:
        yield
    finally:
        if prev is None:
            gateway._offline.pop(task, None)
        else:
            gateway._offline[task] = prev


def fake_vision(words_pts: list, width: float, height: float, misread: dict | None = None):
    """A stand-in vision OCR model that 'reads' known words (optionally misreading some) with
    normalised boxes, like a real model would return them."""
    misread = misread or {}

    def handler(system, messages, schema, documents):
        assert documents and documents[0]["type"] == "image"
        return gateway.AIResult(data={"words": [
            {"text": misread.get(w[4], w[4]), "bbox": [w[0] / width, w[1] / height, w[2] / width, w[3] / height]}
            for w in words_pts]}, model="fake-vision")
    return handler


@contextlib.contextmanager
def fake_parse_stage(rows_by_file: dict, fields_by_file: dict | None = None):
    """Registers a stand-in stage 60 (deterministic parser) for files named 'fakeparse_*'.
    rows: (date, description, amount_paise, direction, balance_paise); boxes come from the page words."""
    from datetime import date as _d

    from sqlalchemy import delete

    from taxai import pipeline
    from taxai.models import ExtractedField, Transaction

    fields_by_file = fields_by_file or {}

    def stage_fn(db, doc, state):
        name = doc.original_filename
        if not name.startswith("fakeparse_"):
            return
        db.execute(delete(Transaction).where(Transaction.document_id == doc.id))
        # stands in for stage 60: replace whatever the real parsers (same order, run first) wrote for this file
        db.execute(delete(ExtractedField).where(ExtractedField.document_id == doc.id,
                                                ExtractedField.extractor.in_(("fake", "parser", "computed", "derived"))))
        page = (state.get("pages") or [{}])[0]
        words = page.get("words") or []
        for i, (dt, desc, amt, direction, bal) in enumerate(rows_by_file.get(name, [])):
            # each row's description starts with a token unique on the page; its whole line is the evidence box
            w = next((x for x in words if x[4] == desc.split()[0]), None)
            line = [x for x in words if w and abs(x[1] - w[1]) < 2]
            bbox = [min(x[0] for x in line), min(x[1] for x in line), max(x[2] for x in line),
                    max(x[3] for x in line)] if line else None
            db.add(Transaction(firm_id=doc.firm_id, engagement_id=doc.engagement_id, document_id=doc.id,
                               source_kind="bank", row_index=i, txn_date=_d.fromisoformat(dt), description=desc,
                               amount_paise=amt, direction=direction, balance_paise=bal, page_no=1, bbox=bbox,
                               parser_version="fake-1", extra={"snippet": desc}))
        for f in fields_by_file.get(name, []):
            db.add(ExtractedField(firm_id=doc.firm_id, document_id=doc.id, extractor="fake", parser_version="fake-1",
                                  **f))
        db.flush()

    pipeline.stage(60, "zz_test_fake_parse")(stage_fn)
    try:
        yield
    finally:
        pipeline._stages.pop("zz_test_fake_parse", None)
