"""Parser output types. Mirror the ExtractedField / Transaction model columns (F-018)."""
from dataclasses import asdict, dataclass, field
from datetime import date

PARSER_VERSION = "dpa-1.0.0"  # bumped whenever any parser's mapping changes (stored on every output row)

# Review routing: a critical field below this confidence goes to human review (F-012, AI-02).
REVIEW_THRESHOLD = 0.9
CONF_EXACT = 0.99   # value read from a structured source (CSV/XLSX/JSON) and cross-checked
CONF_TEXT = 0.97    # value read from a native PDF text layer at a labelled position
CONF_WEAK = 0.6     # value found but failed a cross-check (totals, running balance, period)


@dataclass
class FieldOut:
    field_key: str
    data_type: str  # money | date | text | id | number
    value_text: str | None = None
    value_paise: int | None = None
    value_date: date | None = None
    confidence: float = CONF_TEXT
    critical: bool = False
    page_no: int | None = None
    bbox: list[float] | None = None
    snippet: str | None = None
    extractor: str = "rules"

    @property
    def value(self):
        if self.data_type == "money":
            return self.value_paise
        if self.data_type == "date":
            return self.value_date
        return self.value_text

    def as_dict(self) -> dict:
        d = asdict(self)
        d["value_date"] = self.value_date.isoformat() if self.value_date else None
        return d


@dataclass
class TxnOut:
    source_kind: str
    row_index: int
    amount_paise: int  # always >= 0; direction carries the sign
    direction: str  # dr | cr
    txn_date: date | None = None
    description: str = ""
    balance_paise: int | None = None
    counterparty: str | None = None
    reference: str | None = None
    tax_id: str | None = None
    section: str | None = None
    tax_paise: int | None = None
    account_code: str | None = None
    extra: dict = field(default_factory=dict)
    page_no: int | None = None
    bbox: list[float] | None = None
    snippet: str | None = None

    def as_dict(self) -> dict:
        d = asdict(self)
        d["txn_date"] = self.txn_date.isoformat() if self.txn_date else None
        return d


@dataclass
class ParseResult:
    fields: list[FieldOut] = field(default_factory=list)
    transactions: list[TxnOut] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)  # "code: human readable detail"
    doc_type: str | None = None
    parser: str = ""
    parser_version: str = PARSER_VERSION

    def field(self, key: str) -> FieldOut | None:
        return next((f for f in self.fields if f.field_key == key), None)

    def value(self, key: str):
        f = self.field(key)
        return f.value if f else None

    def warn(self, code: str, detail: str) -> None:
        msg = f"{code}: {detail}"
        if msg not in self.warnings:
            self.warnings.append(msg)

    def warning_codes(self) -> set[str]:
        return {w.split(":", 1)[0] for w in self.warnings}

    def downgrade(self, key: str, conf: float = CONF_WEAK) -> None:
        f = self.field(key)
        if f:
            f.confidence = min(f.confidence, conf)


def union_bbox(boxes) -> list[float] | None:
    boxes = [b for b in boxes if b]
    if not boxes:
        return None
    return [round(min(b[0] for b in boxes), 2), round(min(b[1] for b in boxes), 2),
            round(max(b[2] for b in boxes), 2), round(max(b[3] for b in boxes), 2)]
