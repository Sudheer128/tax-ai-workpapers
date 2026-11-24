"""Canonical clean-ups for parsed rows (pipeline stage 65). Pure, idempotent functions.

- tax ids: upper-case, no spaces; format checked (PAN / TAN / GSTIN incl. GSTIN check digit)
- references: upper-case, single spaces; `extra.ref_key` = alphanumerics only, leading zeros stripped per
  number group, for matching invoice / cheque numbers written differently ("INV/25-26/0042" ~ "INV-25-26-42")
- counterparties: whitespace / case normalised, legal-form suffixes standardised; for bank rows the
  counterparty and UTR / RRN are derived from NEFT / RTGS / IMPS / UPI narrations when the statement
  has no separate column
"""
import re

PAN = re.compile(r"^[A-Z]{5}\d{4}[A-Z]$")
TAN = re.compile(r"^[A-Z]{4}\d{5}[A-Z]$")
GSTIN = re.compile(r"^\d{2}[A-Z]{5}\d{4}[A-Z][1-9A-Z]Z[0-9A-Z]$")
_ALNUM = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ"

SUFFIXES = [
    (r"\bprivate\s+limited\b|\bpvt\.?\s*ltd\.?|\bp\.?\s*ltd\.?", "Pvt Ltd"),
    (r"\blimited\b|\bltd\.?(?=\s|$)", "Ltd"),
    (r"\bl\.?\s*l\.?\s*p\.?(?=\s|$)", "LLP"),
    (r"\b&\s*co\.?(?=\s|$)|\band\s+co\.?(?=\s|$)|\bco\.(?=\s|$)", "& Co"),
]
KEEP_UPPER = {"LLP", "HUF", "GST", "HDFC", "ICICI", "SBI", "IDFC", "UPI", "NEFT", "RTGS", "IMPS", "ATM", "FD", "SB"}


def gstin_ok(g: str) -> bool:
    if not GSTIN.match(g):
        return False
    total = 0
    for i, ch in enumerate(g[:14]):
        p = _ALNUM.index(ch) * (1 if i % 2 == 0 else 2)
        total += p // 36 + p % 36
    return _ALNUM[(36 - total % 36) % 36] == g[14]


def tax_id(v: str | None) -> tuple[str | None, str | None]:
    """-> (normalised id, kind) where kind is pan | tan | gstin | None (unrecognised)."""
    if not v:
        return None, None
    s = re.sub(r"[\s\-]", "", v).upper()
    if GSTIN.match(s):
        return s, ("gstin" if gstin_ok(s) else None)
    if PAN.match(s):
        return s, "pan"
    if TAN.match(s):
        return s, "tan"
    return s, None


def reference(v: str | None) -> str | None:
    if v is None:
        return None
    s = " ".join(str(v).split()).upper()
    return s or None


def ref_key(v: str | None) -> str | None:
    """Matching key: alphanumeric groups, leading zeros dropped from numeric groups, joined without separators."""
    if not v:
        return None
    groups = re.findall(r"[A-Za-z]+|\d+", str(v).upper())
    out = "".join(g.lstrip("0") or "0" if g.isdigit() else g for g in groups)
    return out or None


def counterparty(v: str | None) -> str | None:
    if v is None:
        return None
    s = " ".join(str(v).replace(" ", " ").split()).strip(" .,-/")
    if not s:
        return None
    if s.isupper() or s.islower():
        s = " ".join(w if w in KEEP_UPPER else w.capitalize() for w in s.split())
    for rx, rep in SUFFIXES:
        s = re.sub(rx, rep, s, flags=re.I)
    s = re.sub(r"\s+", " ", s).strip()
    return s


_NARR = [
    # NEFT CR-KSYNN502929559103-TAPTI TRADING CO & SONS-SALARY APR25
    re.compile(r"^(?:NEFT|RTGS)\s*(?:CR|DR)?[-/](?P<ref>[A-Z0-9]{10,22})[-/](?P<cp>[^-/]+?)(?:[-/].*)?$", re.I),
    # NEFT CR/SDCBR.../NAME/INV 101 ; RTGS DR/KSYNR.../NAME/PURCHASE
    re.compile(r"^(?:NEFT|RTGS)\s+(?:CR|DR)/(?P<ref>[A-Z0-9]{10,22})/(?P<cp>[^/]+)", re.I),
    # IMPS/P2A/rrn/NAME/remark
    re.compile(r"^IMPS/[A-Z0-9]+/(?P<ref>\d{8,16})/(?P<cp>[^/]+)", re.I),
    # UPI/rrn/NAME/vpa/remark
    re.compile(r"^UPI/(?P<ref>\d{8,16})/(?P<cp>[^/]+)", re.I),
    # CHQ PAID-100700-NAME
    re.compile(r"^CHQ\s+(?:PAID|DEP)[-/ ](?P<ref>\d{4,10})[-/ ](?P<cp>.+)$", re.I),
    # ACH CR DIVIDEND NAME
    re.compile(r"^ACH\s+(?:CR|DR)\s+(?:DIVIDEND\s+)?(?P<cp>.+)$", re.I),
]


def parse_narration(narr: str) -> tuple[str | None, str | None]:
    """Bank narration -> (counterparty, reference) when it follows a common Indian bank pattern."""
    s = " ".join((narr or "").split())
    for rx in _NARR:
        m = rx.match(s)
        if m:
            d = m.groupdict()
            return (d.get("cp") or "").strip() or None, d.get("ref")
    return None, None


def normalize_txn_values(source_kind: str, description: str, counterparty_: str | None, reference_: str | None,
                         tax_id_: str | None, extra: dict) -> dict:
    """Return the canonical values (counterparty, reference, tax_id, extra) for one transaction row."""
    extra = dict(extra or {})
    cp, ref = counterparty_, reference_
    if source_kind == "bank":
        ncp, nref = parse_narration(description)
        if not cp and ncp:
            cp = ncp
        if not ref and nref:
            ref = nref
            extra["reference_from_narration"] = True
    elif source_kind == "ledger" and not cp and description:
        # A ledger row's Particulars name the other side of the entry (the party / contra ledger); recon's
        # bank_vs_books mismatch pass pairs bank and books rows by counterparty when no cheque/UTR is shared.
        cp = description
    if cp and "raw_counterparty" not in extra:
        extra["raw_counterparty"] = cp
    tid, kind = tax_id(tax_id_)
    if tax_id_:
        extra["tax_id_kind"] = kind
        if kind is None:
            extra["tax_id_invalid"] = True
        else:
            extra.pop("tax_id_invalid", None)
    nref = reference(ref)
    extra["ref_key"] = ref_key(nref)
    return {"counterparty": counterparty(cp)[:300] if cp else None, "reference": nref[:120] if nref else None,
            "tax_id": tid[:20] if tid else None, "extra": extra}
