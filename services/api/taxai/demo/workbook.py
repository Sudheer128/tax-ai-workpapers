"""Sample workbooks (F-059) built with openpyxl.

- `public_sample()` is the free no-signup sample: a small synthetic bank-vs-books and 26AS-vs-books
  reconciliation with live formulas, an exception ledger, evidence columns and a clear CTA.
- `from_engagement()` is the demo fallback when the workpaper engine is not installed: it exports the
  demo engagement's own processed rows with their evidence locations.
Amounts are stored as integer paise; rupee columns are Excel formulas over them (no float money in code).
"""
import io
from datetime import date

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from sqlalchemy import select
from sqlalchemy.orm import Session

from taxai.checklist import templates

BANNER = "SYNTHETIC SAMPLE: fictitious data generated for demonstration. Not a real client. Draft, not reviewed."
HEAD = Font(bold=True, color="FFFFFF")
HEAD_FILL = PatternFill("solid", fgColor="1F4E79")
WARN_FILL = PatternFill("solid", fgColor="FFF2CC")

# (date, description, bank paise, books paise, evidence page, snippet)
_BANK_VS_BOOKS = [
    (date(2025, 4, 3), "NEFT salary credit - Acme Synthetic Pvt Ltd", 8_550_000, 8_550_000, 1, "NEFT-ACME SAL APR 85,500.00"),
    (date(2025, 4, 7), "Rent paid - landlord (synthetic)", 2_200_000, 2_200_000, 1, "IMPS RENT APR 22,000.00"),
    (date(2025, 4, 12), "Electricity bill BESCOM", 345_600, 345_000, 1, "BILLPAY BESCOM 3,456.00"),
    (date(2025, 4, 18), "Mutual fund SIP", 1_000_000, 1_000_000, 2, "ACH MF SIP 10,000.00"),
    (date(2025, 4, 25), "Interest credit", 41_250, 0, 2, "INT.PD 412.50"),
    (date(2025, 4, 28), "Cash withdrawal ATM", 0, 500_000, None, None),
]
_TDS = [
    ("Acme Synthetic Pvt Ltd", "BLRA00000A", "192", 102_600_000, 9_800_000, 9_800_000),
    ("Sample Bank Ltd", "MUMS00000B", "194A", 1_650_000, 165_000, 0),
]


def _header(ws, cols: list[str], row: int = 3) -> None:
    for i, c in enumerate(cols, 1):
        cell = ws.cell(row=row, column=i, value=c)
        cell.font, cell.fill = HEAD, HEAD_FILL
        ws.column_dimensions[cell.column_letter].width = max(14, min(48, len(c) + 6))


def _banner(ws, title: str) -> None:
    ws["A1"] = title
    ws["A1"].font = Font(bold=True, size=14)
    ws["A2"] = BANNER
    ws["A2"].fill = WARN_FILL


def _save(wb: Workbook) -> bytes:
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def public_sample(web_origin: str) -> bytes:
    wb = Workbook()
    ws = wb.active
    ws.title = "Start here"
    _banner(ws, "TaxAI Workpapers: free sample reconciliation workpaper")
    lines = [
        "",
        "What this sample shows:",
        "  1. Bank vs Books: every line matched or flagged, differences computed by formula.",
        "  2. 26AS vs Books (TDS): credits in Form 26AS compared with TDS booked.",
        "  3. Exceptions: the ledger a reviewer clears, each with a reason and evidence pointer.",
        "  4. Checklist: documents to collect for a salaried individual, FY 2025-26.",
        "",
        "In the product every number links to the page and highlighted box it came from.",
        "",
        "Try it on the synthetic demo pack (no signup, 3 steps: upload, analyze, download):",
        f"  {web_origin}/demo",
        "Create a free account to run it on your own engagements:",
        f"  {web_origin}/signup",
    ]
    for i, t in enumerate(lines, 3):
        ws.cell(row=i, column=1, value=t)
    ws.cell(row=13, column=1).font = Font(bold=True, color="1F4E79", underline="single")
    ws.cell(row=13, column=1).hyperlink = f"{web_origin}/demo"
    ws.cell(row=15, column=1).hyperlink = f"{web_origin}/signup"
    ws.column_dimensions["A"].width = 100

    b = wb.create_sheet("Bank vs Books")
    _banner(b, "Bank statement vs books (synthetic, April 2025)")
    _header(b, ["Date", "Description", "Bank (paise)", "Books (paise)", "Bank (Rs)", "Books (Rs)", "Difference (Rs)",
                "Status", "Evidence: document", "Evidence: page", "Evidence: snippet"])
    r = 4
    for d, desc, bank, books, page, snip in _BANK_VS_BOOKS:
        b.cell(row=r, column=1, value=d).number_format = "dd-mmm-yyyy"
        b.cell(row=r, column=2, value=desc)
        b.cell(row=r, column=3, value=bank)
        b.cell(row=r, column=4, value=books)
        b.cell(row=r, column=5, value=f"=C{r}/100").number_format = "#,##0.00"
        b.cell(row=r, column=6, value=f"=D{r}/100").number_format = "#,##0.00"
        b.cell(row=r, column=7, value=f"=E{r}-F{r}").number_format = "#,##0.00"
        b.cell(row=r, column=8, value=f'=IF(G{r}=0,"Matched",IF(D{r}=0,"Missing in books",IF(C{r}=0,"Missing in bank","Amount mismatch")))')
        b.cell(row=r, column=9, value="bank_statement_apr2025_SYNTHETIC.pdf" if page else None)
        b.cell(row=r, column=10, value=page)
        b.cell(row=r, column=11, value=snip)
        r += 1
    b.cell(row=r, column=2, value="Totals").font = Font(bold=True)
    for col in "CDEFG":
        b[f"{col}{r}"] = f"=SUM({col}4:{col}{r - 1})"
        b[f"{col}{r}"].font = Font(bold=True)
    b.freeze_panes = "A4"

    t = wb.create_sheet("26AS vs Books")
    _banner(t, "Form 26AS TDS credits vs TDS booked (synthetic, FY 2025-26)")
    _header(t, ["Deductor", "TAN", "Section", "Amount paid (paise)", "TDS per 26AS (paise)", "TDS in books (paise)",
                "Difference (Rs)", "Status"])
    r = 4
    for name, tan, sec, paid, tds26, tdsb in _TDS:
        for i, v in enumerate([name, tan, sec, paid, tds26, tdsb], 1):
            t.cell(row=r, column=i, value=v)
        t.cell(row=r, column=7, value=f"=(E{r}-F{r})/100").number_format = "#,##0.00"
        t.cell(row=r, column=8, value=f'=IF(G{r}=0,"Matched","TDS not booked / mismatch")')
        r += 1

    x = wb.create_sheet("Exceptions")
    _banner(x, "Exception ledger (reviewer clears each with a reason)")
    _header(x, ["#", "Reconciliation", "Kind", "Amount (Rs)", "AI draft explanation (verify before use)",
                "Next evidence to request", "Status", "Reviewer reason"])
    rows = [
        (1, "Bank vs Books", "Amount mismatch", "='Bank vs Books'!G6", "Bill paid Rs 3,456.00 but booked Rs 3,450.00; likely rounding or a convenience fee.", "BESCOM bill copy", "Open", None),
        (2, "Bank vs Books", "Missing in books", "='Bank vs Books'!G8", "Savings interest credited by the bank is not recorded in books.", "Interest certificate", "Open", None),
        (3, "Bank vs Books", "Missing in bank", "='Bank vs Books'!G9", "Cash withdrawal booked but no matching bank debit in April.", "May bank statement", "Open", None),
        (4, "26AS vs Books", "TDS not booked", "='26AS vs Books'!G5", "TDS u/s 194A on interest appears in 26AS but not in books.", "Bank TDS certificate (Form 16A)", "Open", None),
    ]
    for i, row in enumerate(rows, 4):
        for j, v in enumerate(row, 1):
            x.cell(row=i, column=j, value=v)

    k = wb.create_sheet("Checklist")
    spec = templates.describe("income_tax_salaried", "2025-26")
    _banner(k, f"Document checklist: salaried individual, FY 2025-26 ({spec['template_code']} v{spec['template_version']})")
    _header(k, ["Document", "Required", "Status"])
    for i, it in enumerate(spec["items"], 4):
        k.cell(row=i, column=1, value=it["label"])
        k.cell(row=i, column=2, value="Yes" if it["required"] else "If applicable")
        k.cell(row=i, column=3, value="Received" if it["code"] in ("bank_statement", "form26as") else "Missing")
    return _save(wb)


def from_engagement(db: Session, engagement_id) -> bytes:
    from taxai.models import ChecklistItem, Document, Engagement, ReconException, Transaction
    e = db.get(Engagement, engagement_id)
    wb = Workbook()
    ws = wb.active
    ws.title = "Summary"
    _banner(ws, f"Demo workpaper: {e.name}")
    ws["A3"] = "Draft generated from the synthetic demo pack. Every row lists the document and page it came from."
    docs = {d.id: d for d in db.scalars(select(Document).where(Document.engagement_id == e.id))}
    d = wb.create_sheet("Documents")
    _header(d, ["File", "Type", "Pages", "Status"], row=1)
    for i, doc in enumerate(docs.values(), 2):
        for j, v in enumerate([doc.generated_name or doc.original_filename, doc.doc_type, doc.page_count, doc.status], 1):
            d.cell(row=i, column=j, value=v)
    t = wb.create_sheet("Transactions")
    _header(t, ["Source", "Date", "Description", "Amount (paise)", "Dr/Cr", "Amount (Rs)", "Document", "Page", "Box"], row=1)
    r = 2
    for tx in db.scalars(select(Transaction).where(Transaction.engagement_id == e.id, Transaction.superseded.is_(False))
                         .order_by(Transaction.source_kind, Transaction.row_index)):
        doc = docs.get(tx.document_id)
        for j, v in enumerate([tx.source_kind, tx.txn_date, tx.description, tx.amount_paise, tx.direction, f"=D{r}/100",
                               doc.original_filename if doc else None, tx.page_no, str(tx.bbox) if tx.bbox else None], 1):
            t.cell(row=r, column=j, value=v)
        r += 1
    x = wb.create_sheet("Exceptions")
    _header(x, ["Kind", "Severity", "Amount (paise)", "Status"], row=1)
    for i, ex in enumerate(db.scalars(select(ReconException).where(ReconException.engagement_id == e.id)), 2):
        for j, v in enumerate([ex.kind, ex.severity, ex.amount_paise, ex.status], 1):
            x.cell(row=i, column=j, value=v)
    k = wb.create_sheet("Checklist")
    _header(k, ["Document", "Required", "Status"], row=1)
    for i, it in enumerate(db.scalars(select(ChecklistItem).where(ChecklistItem.engagement_id == e.id)), 2):
        for j, v in enumerate([it.label, "Yes" if it.required else "If applicable", it.status], 1):
            k.cell(row=i, column=j, value=v)
    for sh in wb.worksheets:
        for col in sh.columns:
            sh.column_dimensions[col[0].column_letter].width = 22
        sh.sheet_view.zoomScale = 100
        for row in sh.iter_rows(min_row=1, max_row=1):
            for c in row:
                c.alignment = Alignment(wrap_text=True)
    return _save(wb)
