"""Parser registry (DOCAI-A public interface).

    detect(filename, mime, data, pages) -> [(doc_type, score), ...]   best first, scores in 0..1
    parse(doc_type, filename, mime, data, pages, context=None) -> ParseResult

`pages` is the `pdf_extract` page list (or OCR pages with the same shape); pass None to let the parser run
`taxai.sandbox.run("pdf_extract", ...)` itself. Workbooks are opened only inside the sandbox.
A parser never raises on bad input: problems come back as `ParseResult.warnings` (`parse_error: ...`).
After the typed parser, `taxai.parsers.generic` adds other labelled values as non-critical `other.<label>` fields.
"""
import logging

from taxai.parsers.ais import AISParser, TISParser
from taxai.parsers.bank import BankStatementParser
from taxai.parsers.base import PARSER_VERSION, ParseResult
from taxai.parsers.common import Parser
from taxai.parsers.form16 import Form16Parser
from taxai.parsers.form26as import Form26ASParser
from taxai.parsers.generic import other_fields
from taxai.parsers.gst import GSTR2BParser, InvoiceParser, RegisterParser
from taxai.parsers.ledger import LedgerParser
from taxai.parsers.misc import CapitalGainsParser, RentReceiptParser, SalarySlipParser
from taxai.parsers.source import Source

log = logging.getLogger("taxai.parsers")

PARSERS: dict[str, type[Parser]] = {
    "bank_statement": BankStatementParser,
    "ledger": LedgerParser,
    "form16": Form16Parser,
    "form26as": Form26ASParser,
    "ais": AISParser,
    "tis": TISParser,
    "gstr2b": GSTR2BParser,
    "purchase_register": RegisterParser,
    "sales_register": RegisterParser,
    "invoice": InvoiceParser,
    "salary_slip": SalarySlipParser,
    "rent_receipt": RentReceiptParser,
    "capital_gains": CapitalGainsParser,
}
# Words in the filename nudge detection a little (never decisive on their own).
FILENAME_HINTS = {"bank_statement": ("statement", "bank", "stmt"), "ledger": ("ledger", "books", "daybook"),
                  "form16": ("form16", "form_16", "form-16"), "form26as": ("26as", "form168"), "ais": ("ais",),
                  "tis": ("tis",), "gstr2b": ("gstr2b", "2b"), "purchase_register": ("purchase",),
                  "sales_register": ("sales",), "invoice": ("invoice", "bill"), "salary_slip": ("salary", "payslip"),
                  "rent_receipt": ("rent",), "capital_gains": ("capital", "gains", "cg_")}
MIN_SCORE = 0.3


def supported_types() -> list[str]:
    return list(PARSERS)


def expected_fields(doc_type: str) -> dict[str, bool]:
    """field_key -> critical, for the LLM-fallback stage (62) to know what is still missing."""
    p = PARSERS.get(doc_type)
    return dict(p.expected) if p else {}


def detect(filename: str, mime: str | None, data: bytes, pages: list[dict] | None = None) -> list[tuple[str, float]]:
    src = Source(filename, mime, data, pages)
    name = (filename or "").lower()
    out = []
    for dt, cls in PARSERS.items():
        if dt == "sales_register":
            continue
        try:
            s = cls().detect(src)
        except Exception:  # detection is best-effort
            log.exception("detect failed for %s", dt)
            s = 0.0
        if s > 0 and any(h in name for h in FILENAME_HINTS.get(dt, ())):
            s = min(0.99, s + 0.05)
        if dt == "purchase_register" and s > 0 and "sales register" in src.text[:5000].lower():
            dt = "sales_register"
        if s > 0:
            out.append((dt, round(s, 3)))
    out.sort(key=lambda x: -x[1])
    return out


def best(filename: str, mime: str | None, data: bytes, pages: list[dict] | None = None) -> tuple[str | None, float]:
    d = detect(filename, mime, data, pages)
    if d and d[0][1] >= MIN_SCORE:
        return d[0]
    return None, (d[0][1] if d else 0.0)


def parse(doc_type: str, filename: str, mime: str | None, data: bytes, pages: list[dict] | None = None,
          context: dict | None = None) -> ParseResult:
    cls = PARSERS.get(doc_type)
    if cls is None:
        r = ParseResult(doc_type=doc_type, parser="none")
        r.warn("unsupported_type", f"no parser for document type '{doc_type}'")
        return r
    src = Source(filename, mime, data, pages)
    try:
        res = cls().parse(src)
    except Exception as e:  # malformed input must not crash the pipeline
        log.exception("parser %s failed", cls.__name__)
        res = ParseResult(doc_type=doc_type, parser=cls.__name__)
        res.warn("parse_error", f"{type(e).__name__}: {e}"[:300])
    try:  # labelled values the typed parser has no field for, as non-critical `other.*` fields
        res.fields += other_fields(src, res)
    except Exception:  # best-effort: never costs the typed result
        log.exception("generic field capture failed for %s", doc_type)
    res.parser_version = PARSER_VERSION
    if res.doc_type is None:
        res.doc_type = doc_type
    return res
