"""Runs inside the sandbox child process (`taxai.sandbox.run("taxai.docai.sandboxed:analyze", data, ...)`).

One pass over an untrusted PDF or image returns everything stages 20/30/75 need:
words with boxes, page geometry, rotation, image-quality metrics (ink, sharpness, line orientation),
embedded image resolution, numeric spans with fonts (font-consistency hints), PDF metadata and
incremental-save markers, plus PNG renders of text-less pages for OCR.

Only pymupdf + numpy are imported here; nothing from the app (no DB, no settings).
"""
import base64

MAX_PAGES = 500
METRIC_PAGES = 60          # quality metrics computed on the first N pages
MAX_SPANS_PER_PAGE = 400


def _gray(pix):
    import numpy as np
    a = np.frombuffer(pix.samples, dtype=np.uint8)
    a = a.reshape(pix.height, pix.width, pix.n)
    if pix.n >= 3:
        a = (0.299 * a[:, :, 0] + 0.587 * a[:, :, 1] + 0.114 * a[:, :, 2])
    else:
        a = a[:, :, 0]
    return a.astype(np.float32)


def _smear(b, k, axis):
    import numpy as np
    c = np.cumsum(b, axis=axis, dtype=np.int32)
    pad = [(0, 0), (0, 0)]
    pad[axis] = (k, 0)
    c = np.pad(c, pad)
    s = c[:, k:] - c[:, :-k] if axis == 1 else c[k:, :] - c[:-k, :]
    return s > 0


def image_metrics(g) -> dict:
    """ink ratio, edge sharpness (99.5th pct of neighbour differences / 255) and line orientation.

    Orientation: smearing along rows merges characters into one blob per text line, so the row
    profile has ~2 transitions per line while the column profile has many (character gaps).
    A page whose row transitions clearly exceed its column transitions has vertical text lines,
    i.e. it is rotated by 90/270 degrees.
    """
    import numpy as np
    h, w = g.shape
    if h < 4 or w < 4:
        return {"ink_ratio": 0.0, "sharpness": 0.0, "row_trans": 0, "col_trans": 0}
    b = g < 160
    ink = float(b.mean())
    dx = np.abs(np.diff(g, axis=1)).ravel()
    dy = np.abs(np.diff(g, axis=0)).ravel()
    sharp = float(np.percentile(np.concatenate([dx, dy]), 99.5)) / 255.0
    k = max(3, int(0.03 * max(h, w)))
    rows = _smear(b, k, 1).mean(axis=1) > 0.02
    cols = _smear(b, k, 0).mean(axis=0) > 0.02
    return {"ink_ratio": round(ink, 5), "sharpness": round(sharp, 4),
            "row_trans": int(np.abs(np.diff(rows.astype(np.int8))).sum()),
            "col_trans": int(np.abs(np.diff(cols.astype(np.int8))).sum())}


def _render_gray(page, dpi):
    import pymupdf as fitz
    return _gray(page.get_pixmap(dpi=dpi, colorspace=fitz.csGRAY))


def _png_b64(page, dpi) -> str:
    pix = page.get_pixmap(dpi=dpi)
    return base64.b64encode(pix.tobytes("png")).decode()


def _spans(page) -> tuple[list, float]:
    """Numeric spans with font info, and the share of text lines that are not horizontal."""
    spans, lines, rotated = [], 0, 0
    d = page.get_text("dict")
    for blk in d.get("blocks", []):
        for ln in blk.get("lines", []):
            lines += 1
            dx, dy = ln.get("dir", (1, 0))
            if abs(dy) > 0.5:
                rotated += 1
            for sp in ln.get("spans", []):
                t = sp.get("text", "").strip()
                if t and any(ch.isdigit() for ch in t) and len(spans) < MAX_SPANS_PER_PAGE:
                    spans.append({"font": sp.get("font", ""), "size": round(sp.get("size", 0), 1),
                                  "text": t, "bbox": [round(x, 2) for x in sp.get("bbox", (0, 0, 0, 0))]})
    return spans, (rotated / lines if lines else 0.0)


def _pdf(data: bytes, params: dict) -> dict:
    import pymupdf as fitz
    doc = fitz.open(stream=data, filetype="pdf")
    if doc.page_count > MAX_PAGES:
        raise ValueError(f"too many pages ({doc.page_count})")
    ocr_dpi = int(params.get("ocr_dpi", 200))
    pages = []
    for i, page in enumerate(doc, start=1):
        words = [[round(w[0], 2), round(w[1], 2), round(w[2], 2), round(w[3], 2), w[4]] for w in page.get_text("words")]
        spans, rot_ratio = _spans(page)
        item = {"page_no": i, "width": page.rect.width, "height": page.rect.height, "text": page.get_text("text"),
                "words": words, "rotation": page.rotation, "rotated_text_ratio": round(rot_ratio, 3),
                "spans": spans, "source": "pdf"}
        # Resolution of embedded raster images that cover most of the page (scans).
        area = page.rect.width * page.rect.height or 1
        dpis = []
        for img in page.get_images(full=True):
            try:
                for r in page.get_image_rects(img[0]):
                    if r.width * r.height >= 0.5 * area and r.width > 0:
                        dpis.append(img[2] / (r.width / 72.0))
            except Exception:
                continue
        item["image_dpi"] = round(min(dpis), 1) if dpis else None
        item["scanned"] = not words and bool(dpis)
        if i <= METRIC_PAGES:
            # Scans are assessed near their native resolution; vector pages only need a coarse look.
            item["metrics"] = image_metrics(_render_gray(page, 150 if item["scanned"] else 60))
        if not words:
            item["png_b64"] = _png_b64(page, ocr_dpi)
            item["png_scale"] = ocr_dpi / 72.0  # pixels per PDF point in the render
        pages.append(item)
    meta = {k: v for k, v in (doc.metadata or {}).items() if v}
    eofs = data.count(b"%%EOF")
    linearized = b"/Linearized" in data[:2048]
    return {"kind": "pdf", "page_count": doc.page_count, "pages": pages, "metadata": meta,
            "eof_count": eofs, "is_incremental": eofs > (2 if linearized else 1),
            "xref_count": doc.xref_length()}


def _image(data: bytes, params: dict) -> dict:
    import pymupdf as fitz
    pix = fitz.Pixmap(data)
    if pix.alpha:
        pix = fitz.Pixmap(pix, 0)
    if pix.colorspace and pix.colorspace.n not in (1, 3):
        pix = fitz.Pixmap(fitz.csRGB, pix)
    px_w, px_h = pix.width, pix.height
    xres = pix.xres or 0
    dpi = xres if xres and xres >= 30 else 72  # unknown resolution: 1 px = 1 pt
    g = _gray(pix)
    step = max(1, int(max(px_w, px_h) / 2000))  # cap metric cost on huge photos
    metrics = image_metrics(g[::step, ::step])
    png = pix.tobytes("png")
    scale = dpi / 72.0
    page = {"page_no": 1, "width": round(px_w / scale, 2), "height": round(px_h / scale, 2), "text": "",
            "words": [], "rotation": 0, "rotated_text_ratio": 0.0, "spans": [], "source": "image",
            "px_width": px_w, "px_height": px_h, "image_dpi": dpi if xres else None, "scanned": True,
            "metrics": metrics, "png_b64": base64.b64encode(png).decode(), "png_scale": scale}
    return {"kind": "image", "page_count": 1, "pages": [page], "metadata": {}, "eof_count": 0,
            "is_incremental": False, "xref_count": 0}


def analyze(data: bytes, params: dict) -> dict:
    if params.get("kind") == "image":
        return _image(data, params)
    return _pdf(data, params)
