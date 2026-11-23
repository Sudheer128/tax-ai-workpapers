"""PDF binder (F-027): cover, index, every workpaper sheet, exception log, sources index and the
source document pages themselves, merged into one bookmarked PDF.

Every page carries a footer with its binder page number, the tax year and regulation (F-029), and
a DRAFT watermark until the workpaper is approved (F-039). The sources index maps every linked
workpaper cell to the binder page of its source document page, so references match the engagement.
"""
from __future__ import annotations

import io
from datetime import date

from pypdf import PdfReader, PdfWriter
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.pdfgen import canvas
from reportlab.platypus import PageBreak, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle
from xml.sax.saxutils import escape

from taxai.workpapers.engine import rupees
from taxai.workpapers.model import Model
from taxai.workpapers.xlsx import banner

PAGE = landscape(A4)
_ss = getSampleStyleSheet()
_SMALL = _ss["BodyText"].clone("small", fontSize=7, leading=8.5)
_H1 = _ss["Heading1"]
_H2 = _ss["Heading2"].clone("h2", fontSize=11, leading=13, spaceBefore=6, spaceAfter=3)
_BODY = _ss["BodyText"]


def _p(v, style=_SMALL) -> Paragraph:
    return Paragraph(escape(str(v if v is not None else "")), style)


def _cell_text(c) -> str:
    if c.kind == "money":
        return rupees(c.value)
    if c.kind == "formula":
        return rupees(c.expected)
    if c.kind == "date":
        return c.value.strftime("%d-%m-%Y") if isinstance(c.value, date) else str(c.value)
    if c.kind == "int":
        return str(c.value)
    return "" if c.value is None else str(c.value)


def _build(story: list) -> bytes:
    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=PAGE, leftMargin=12 * mm, rightMargin=12 * mm, topMargin=12 * mm,
                            bottomMargin=16 * mm, invariant=1, title="TaxAI workpaper binder")
    if not story:
        story = [Spacer(1, 1)]
    doc.build(story)
    return buf.getvalue()


def _table(rows: list[list], widths=None, header=True) -> Table:
    n = max(len(r) for r in rows)
    rows = [r + [""] * (n - len(r)) for r in rows]
    avail = PAGE[0] - 24 * mm
    t = Table([[_p(v) for v in r] for r in rows], colWidths=widths or [avail / n] * n, repeatRows=1 if header else 0)
    style = [("GRID", (0, 0), (-1, -1), 0.25, colors.grey), ("VALIGN", (0, 0), (-1, -1), "TOP")]
    if header:
        style.append(("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#E7E6E6")))
    t.setStyle(TableStyle(style))
    return t


def _sheet_story(sheet) -> list:
    story = [Paragraph(escape(sheet.name), _H1)]
    if sheet.title:
        story.append(Paragraph(escape(sheet.title), _BODY))
    group: list[list[str]] = []

    def flush():
        if group:
            story.append(_table(list(group)))
            story.append(Spacer(1, 4 * mm))
            group.clear()

    for row in sheet.rows:
        if not row:
            flush()
            continue
        if len(row) == 1 and row[0].style == "title":
            flush()
            story.append(Paragraph(escape(str(row[0].value)), _H2))
            continue
        group.append([_cell_text(c) for c in row])
    flush()
    return story


def _cover_index(meta: dict, label: dict, manifest: dict, sections: list[tuple[str, int]],
                 docs: list[tuple[dict, int, int]]) -> bytes:
    s = [Paragraph(escape(meta.get("title", "Workpaper")), _ss["Title"]),
         Paragraph(escape(f"Client: {meta.get('client')} | Engagement: {meta.get('engagement')}"), _BODY),
         Paragraph(escape(f"{meta['tax_year_label']} | Regulation: {meta['regulation']} ({meta['tax_law']})"), _BODY),
         Paragraph(escape(f"Template: {meta['template_code']} v{meta['template_version']} | Engine: {meta['engine_version']}"
                          f" | Rule packs: {', '.join(meta.get('rule_packs') or []) or 'none'}"), _BODY),
         Paragraph(escape(f"Input hash: {manifest.get('input_hash', '')}"), _BODY),
         Paragraph(escape(f"Generated: {label.get('generated_at', '')[:19]}"), _BODY),
         Spacer(1, 4 * mm),
         Paragraph("<b>" + escape(banner(label)) + "</b>", _BODY),
         PageBreak(),
         Paragraph("Index", _H1),
         Paragraph("Sections", _H2),
         _table([["Section", "Binder page"]] + [[n, str(p)] for n, p in sections])]
    s += [Paragraph("Source documents", _H2),
          _table([["Document", "Type", "Pages", "Binder pages", "SHA-256"]] +
                 [[d["name"], d.get("doc_type") or "unknown", str(n), f"{start}-{start + n - 1}" if n else "-",
                   d["sha256"][:16]] for d, start, n in docs])]
    return _build(s)


def _exception_log(snap: dict) -> bytes:
    rows = [["Key", "Recon", "Type", "Severity", "Status", "Amount", "Disposition", "Reason", "Resolved by", "Resolved at"]]
    for x in snap["exceptions"]:
        rows.append([x["stable_key"][:16], x.get("recon_kind") or "", x["kind"], x["severity"], x["status"],
                     rupees(x["amount_paise"]), x.get("disposition") or "", x.get("reason") or "",
                     x.get("resolved_by") or "", (x.get("resolved_at") or "")[:19]])
    story = [Paragraph("Exception log", _H1)]
    story.append(_table(rows) if len(rows) > 1 else Paragraph("No reconciliation exceptions.", _BODY))
    return _build(story)


def _sources_index(sources: list[dict], doc_start: dict[str, int]) -> bytes:
    rows = [["#", "Cell", "Value", "Document", "Doc page", "Binder page", "Snippet"]]
    for i, s in enumerate(sources, start=1):
        start = doc_start.get(s.get("document_id") or "")
        bp = str(start + (s.get("page_no") or 1) - 1) if start else "-"
        v = s["value"]
        rows.append([str(i), f"{s['sheet']}!{s['cell']}", rupees(v) if isinstance(v, int) else str(v),
                     s.get("document") or "", str(s.get("page_no") or ""), bp, (s.get("snippet") or "")[:120]])
    avail = PAGE[0] - 24 * mm
    widths = [w * avail for w in (0.04, 0.12, 0.11, 0.25, 0.07, 0.08, 0.33)]
    story = [Paragraph("Sources index", _H1),
             Paragraph("Every number taken from a document, with the binder page of its source.", _BODY)]
    story.append(_table(rows, widths) if len(rows) > 1 else Paragraph("No linked figures.", _BODY))
    return _build(story)


def _doc_pdf(d: dict, data: bytes | None) -> tuple[bytes, bytes | None]:
    """-> (pdf bytes for the binder, attachment bytes if the original cannot be shown as pages)."""
    mime = d.get("mime") or ""
    if data is not None and mime == "application/pdf":
        try:
            r = PdfReader(io.BytesIO(data))
            if r.is_encrypted:
                r.decrypt("")
            len(r.pages)
            return data, None
        except Exception:
            pass
    if data is not None and mime.startswith("image/"):
        try:
            from reportlab.lib.utils import ImageReader
            buf = io.BytesIO()
            c = canvas.Canvas(buf, pagesize=A4, invariant=1)
            img = ImageReader(io.BytesIO(data))
            iw, ih = img.getSize()
            w, h = A4
            scale = min((w - 40) / iw, (h - 60) / ih, 1.0)
            c.drawImage(img, (w - iw * scale) / 2, h - 30 - ih * scale, iw * scale, ih * scale)
            c.showPage()
            c.save()
            return buf.getvalue(), None
        except Exception:
            pass
    story = [Paragraph(escape(d["name"]), _H1),
             Paragraph(escape(f"Type: {d.get('doc_type') or 'unknown'} | Format: {mime} | SHA-256: {d['sha256']}"), _BODY),
             Paragraph("This source file cannot be shown as pages; the original is attached to this PDF "
                       "(see the attachments panel)." if data is not None else
                       "The original file is no longer available in storage.", _BODY)]
    return _build(story), data


def _overlay(sizes: list[tuple[float, float]], meta: dict, draft: bool, labels: list[str]) -> PdfReader:
    buf = io.BytesIO()
    c = canvas.Canvas(buf, invariant=1)
    total = len(sizes)
    for i, (w, h) in enumerate(sizes):
        c.setPageSize((w, h))
        c.setFont("Helvetica", 7)
        c.setFillColor(colors.HexColor("#555555"))
        c.drawString(20, 10, f"Binder page {i + 1} of {total} | {meta.get('engagement')} | {meta['tax_year_label']} | "
                             f"{meta['regulation']} | {labels[i]}"[:220])
        if draft:
            c.saveState()
            c.setFillColor(colors.Color(0.85, 0.1, 0.1, alpha=0.18))
            c.setFont("Helvetica-Bold", min(w, h) / 6)
            c.translate(w / 2, h / 2)
            c.rotate(35)
            c.drawCentredString(0, 0, "DRAFT")
            c.restoreState()
        c.showPage()
    c.save()
    return PdfReader(io.BytesIO(buf.getvalue()))


def _count(pdf: bytes) -> int:
    return len(PdfReader(io.BytesIO(pdf)).pages)


def render(model: Model, snap: dict, label: dict, manifest: dict, sources: list[dict], load_bytes) -> tuple[bytes, dict]:
    meta = model.meta
    sections = [(sh.name, _build(_sheet_story(sh))) for sh in model.sheets]
    sections.append(("Exception log", _exception_log(snap)))
    docs = []
    for d in snap["documents"]:
        try:
            data = load_bytes(d)
        except Exception:
            data = None
        pdf, attach = _doc_pdf(d, data)
        docs.append((d, pdf, attach, _count(pdf)))
    sec_counts = [_count(p) for _, p in sections]

    k, src_n = 2, 1
    for _ in range(5):  # page numbers depend on the index/sources lengths: iterate to a fixed point
        base = k + sum(sec_counts)
        doc_start, cur = {}, base + src_n + 1
        doc_rows = []
        for d, _, _, n in docs:
            doc_start[d["id"]] = cur
            doc_rows.append((d, cur, n))
            cur += n
        sec_rows, p = [], k + 1
        for (name, _), n in zip(sections, sec_counts):
            sec_rows.append((name, p))
            p += n
        sec_rows.append(("Sources index", p))
        cover = _cover_index(meta, label, manifest, sec_rows, doc_rows)
        src_pdf = _sources_index(sources, doc_start)
        nk, nsrc = _count(cover), _count(src_pdf)
        if (nk, nsrc) == (k, src_n):
            break
        k, src_n = nk, nsrc
    else:
        raise RuntimeError("binder pagination did not converge")

    w = PdfWriter()
    labels: list[str] = []
    outline: list[tuple[str, int, list[tuple[str, int]]]] = []

    def append(pdf: bytes, lab: str) -> int:
        start = len(w.pages)
        for pg in PdfReader(io.BytesIO(pdf)).pages:
            w.add_page(pg)
            labels.append(lab)
        return start

    outline.append(("Cover and index", append(cover, "Cover / index"), []))
    for name, pdf in sections:
        outline.append((name, append(pdf, name), []))
    outline.append(("Sources index", append(src_pdf, "Sources index"), []))
    doc_children = []
    for d, pdf, attach, n in docs:
        start = len(w.pages)
        for i, pg in enumerate(PdfReader(io.BytesIO(pdf)).pages, start=1):
            w.add_page(pg)
            labels.append(f"Source: {d['name']} p.{i}")
        doc_children.append((d["name"], start))
        if attach is not None:
            w.add_attachment(d["name"], attach)
    sizes = [(float(pg.mediabox.width), float(pg.mediabox.height)) for pg in w.pages]
    ov = _overlay(sizes, meta, label.get("state") != "approved", labels)
    for i, pg in enumerate(w.pages):
        pg.merge_page(ov.pages[i])
    for title, page, _ in outline:
        w.add_outline_item(title, page)
    if doc_children:
        parent = w.add_outline_item("Source documents", doc_children[0][1])
        for title, page in doc_children:
            w.add_outline_item(title, page, parent=parent)
    w.add_metadata({"/Title": f"{meta.get('title')} - {meta.get('engagement')}", "/Producer": "TaxAI Workpapers"})
    out = io.BytesIO()
    w.write(out)
    index = {"pages": len(w.pages), "sections": [{"title": t, "page": p + 1} for t, p, _ in outline],
             "documents": [{"document_id": d["id"], "name": d["name"], "start_page": doc_start[d["id"]], "pages": n}
                           for d, _, _, n in docs]}
    return out.getvalue(), index
