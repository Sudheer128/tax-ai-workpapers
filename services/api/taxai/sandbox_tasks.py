"""Functions executed inside the sandbox child process. Input: params JSON line + raw bytes."""
import io
import json
import sys

MAX_PAGES = 500


def pdf_extract(data: bytes, params: dict) -> dict:
    """Native PDF text with word boxes (for provenance) and optional page renders for OCR/vision."""
    import base64
    import pymupdf as fitz

    doc = fitz.open(stream=data, filetype="pdf")
    if doc.page_count > MAX_PAGES:
        raise ValueError(f"too many pages ({doc.page_count})")
    render = set(params.get("render_pages") or [])
    pages = []
    for i, page in enumerate(doc, start=1):
        words = [[round(w[0], 2), round(w[1], 2), round(w[2], 2), round(w[3], 2), w[4]] for w in page.get_text("words")]
        item = {"page_no": i, "width": page.rect.width, "height": page.rect.height,
                "text": page.get_text("text"), "words": words}
        if i in render or (params.get("render_textless") and not words):
            pix = page.get_pixmap(dpi=params.get("dpi", 200))
            item["png_b64"] = base64.b64encode(pix.tobytes("png")).decode()
        pages.append(item)
    meta = {k: v for k, v in (doc.metadata or {}).items() if v}
    return {"page_count": doc.page_count, "pages": pages, "metadata": meta,
            "xref_count": doc.xref_length(), "is_incremental": data.count(b"%%EOF") > 1}


def xlsx_read(data: bytes, params: dict) -> dict:
    import openpyxl
    wb = openpyxl.load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    sheets = []
    for ws in wb.worksheets:
        rows = []
        for r in ws.iter_rows(values_only=True):
            rows.append([None if v is None else (v.isoformat() if hasattr(v, "isoformat") else v) for v in r])
            if len(rows) > 200000:
                raise ValueError("sheet too large")
        sheets.append({"name": ws.title, "rows": rows})
    return {"sheets": sheets}


def image_info(data: bytes, params: dict) -> dict:
    import base64
    import pymupdf as fitz
    pix = fitz.Pixmap(data)
    out = {"width": pix.width, "height": pix.height}
    if params.get("as_pdf_page"):
        out["png_b64"] = base64.b64encode(pix.tobytes("png")).decode()
    return out


TASKS = {"pdf_extract": pdf_extract, "xlsx_read": xlsx_read, "image_info": image_info}


def main(task: str) -> None:
    raw = sys.stdin.buffer.read()
    nl = raw.index(b"\n")
    params, data = json.loads(raw[:nl]), raw[nl + 1:]
    fn = TASKS.get(task)
    if fn is None:
        import importlib
        mod, name = task.rsplit(":", 1)  # feature tasks as "taxai.module.path:function"
        if not mod.startswith("taxai."):
            raise SystemExit("unknown task")
        fn = getattr(importlib.import_module(mod), name)
    sys.stdout.write(json.dumps(fn(data, params), default=str))
