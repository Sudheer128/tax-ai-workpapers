"""F-045 Tally compatibility.

Supported (validated against fixtures only, see docs/open-items/integrations.md):
- Import: TallyPrime 2.x-5.x / Tally.ERP 9 XML exports ("Export > XML (Data Interchange)") of Day Book /
  vouchers (VOUCHER with ALLLEDGERENTRIES.LIST or LEDGERENTRIES.LIST) and ledger masters (LEDGER), in
  UTF-8 or UTF-16 (Tally's default "Unicode" export). Tally Day Book CSV ("ASCII (Comma delimited)") via
  the F-044 mapping `builtin:tally-daybook-csv-v1`.
- Export: an XML "Import Data" envelope of accounting vouchers (Accounting Voucher View) importable by
  TallyPrime via Gateway of Tally > Import > Transactions, or posted to Tally's XML server (port 9000).

Tally sign convention: in ledger entries a negative AMOUNT is a debit (ISDEEMEDPOSITIVE=Yes), positive is credit.
"""
import re
import uuid
from collections import defaultdict
from datetime import datetime
from decimal import Decimal
from xml.etree import ElementTree as ET
from xml.sax.saxutils import escape

SUPPORTED_FORMATS = {
    "import": ["TallyPrime 2.x-5.x XML (vouchers + ledger masters)", "Tally.ERP 9 XML (vouchers + ledger masters)",
               "Tally Day Book CSV (ASCII comma delimited) via mapping builtin:tally-daybook-csv-v1"],
    "export": ["TallyPrime XML Import Data envelope: VOUCHER, Accounting Voucher View"],
    "validation": "fixture-based only; not yet validated on a live TallyPrime installation",
}

_INVALID_CHARREF = re.compile(r"&#(x?[0-9a-fA-F]+);")
_DTD = re.compile(rb"<!(DOCTYPE|ENTITY)", re.I)


class TallyError(ValueError):
    pass


def _decode(data: bytes) -> str:
    if data.startswith(b"\xff\xfe") or data.startswith(b"\xfe\xff"):
        return data.decode("utf-16")
    if len(data) > 1 and data[1:2] == b"\x00":  # UTF-16 LE without BOM
        return data.decode("utf-16-le")
    return data.decode("utf-8-sig")


def to_utf8(data: bytes) -> tuple[bytes, str]:
    """TallyPrime's default XML export is UTF-16; the upload scanner accepts UTF-8 text only.
    Returns (utf-8 bytes, original encoding). Content is unchanged apart from the encoding declaration."""
    if data.startswith((b"\xff\xfe", b"\xfe\xff")) or (len(data) > 1 and data[1:2] == b"\x00"):
        try:
            text = _decode(data)
        except UnicodeDecodeError:
            raise TallyError("file is not valid UTF-16 text")
        text = re.sub(r'(<\?xml[^>]*encoding=")[^"]*(")', r"\1UTF-8\2", text, count=1)
        return text.encode("utf-8"), "utf-16"
    return data, "utf-8"


def _clean(text: str) -> str:
    """Tally emits control-character references like &#4; which are not legal XML; drop them."""
    def fix(m):
        v = m.group(1)
        n = int(v[1:], 16) if v.lower().startswith("x") else int(v)
        return "" if (n < 32 and n not in (9, 10, 13)) else m.group(0)
    text = _INVALID_CHARREF.sub(fix, text)
    text = re.sub(r"<\?xml[^>]*\?>", "", text, count=1)
    # Undeclared UDF: namespace prefixes appear in some exports; make them plain names.
    text = re.sub(r"(</?)([A-Za-z_][\w.]*):", r"\1\2_", text)
    text = re.sub(r'\sxmlns(:\w+)?="[^"]*"', "", text)
    return text


def _t(el, tag: str) -> str | None:
    x = el.find(tag)
    if x is None or x.text is None:
        return None
    return x.text.strip() or None


def _amount(s: str | None) -> Decimal:
    if not s:
        return Decimal(0)
    s = s.strip().replace(",", "")
    # Foreign-currency amounts look like "-100.00 USD @ 83.10/USD = -8310.00": take the INR value after '='.
    if "=" in s:
        s = s.split("=")[-1].strip()
    s = re.sub(r"[^\d.\-]", "", s)
    return Decimal(s or "0")


def _date(s: str | None) -> str | None:
    if not s:
        return None
    s = s.strip()
    for fmt in ("%Y%m%d", "%d-%b-%Y", "%d-%b-%y", "%d/%m/%Y"):
        try:
            return datetime.strptime(s, fmt).date().isoformat()
        except ValueError:
            pass
    raise TallyError(f"unrecognised Tally date {s!r}")


def parse_xml(data: bytes, params: dict) -> dict:
    """Sandbox task "taxai.integrations.tally:parse_xml". Pure: bytes -> vouchers + ledgers (amounts as paise)."""
    text = _clean(_decode(data))
    if _DTD.search(text.encode("utf-8", "ignore")):  # no entity expansion / external entities, ever
        raise TallyError("DOCTYPE/ENTITY declarations are not allowed")
    try:
        root = ET.fromstring(text)
    except ET.ParseError as e:
        raise TallyError(f"not valid Tally XML: {e}")
    if root.tag != "ENVELOPE":
        raise TallyError("Tally XML must start with <ENVELOPE>")
    company = None
    for sv in root.iter("SVCURRENTCOMPANY"):
        company = (sv.text or "").strip() or None
    ledgers, vouchers, warnings = [], [], []
    for led in root.iter("LEDGER"):
        name = led.get("NAME") or _t(led, "NAME") or _t(led, "LANGUAGENAME.LIST/NAME.LIST/NAME")
        if not name:
            warnings.append("ledger without a name skipped")
            continue
        ob = _amount(_t(led, "OPENINGBALANCE"))
        ledgers.append({"name": name.strip(), "parent": _t(led, "PARENT"), "guid": _t(led, "GUID"),
                        "opening_balance_paise": int(abs(ob) * 100), "opening_direction": "dr" if ob < 0 else "cr"})
    for vi, v in enumerate(root.iter("VOUCHER")):
        entries = []
        for tag in ("ALLLEDGERENTRIES.LIST", "LEDGERENTRIES.LIST"):
            for le in v.findall(tag):
                name = _t(le, "LEDGERNAME")
                if not name:
                    continue
                amt = _amount(_t(le, "AMOUNT"))
                p = amt * 100
                if p != p.to_integral_value():
                    raise TallyError(f"voucher {vi}: amount {amt} has more than 2 decimals")
                entries.append({"ledger": name, "amount_paise": int(abs(p)), "direction": "dr" if amt < 0 else "cr",
                                "deemed_positive": (_t(le, "ISDEEMEDPOSITIVE") or "").lower() == "yes"})
        if not entries:  # inventory-only lines are out of scope; report them
            warnings.append(f"voucher {_t(v, 'VOUCHERNUMBER') or vi}: no ledger entries")
            continue
        dr = sum(e["amount_paise"] for e in entries if e["direction"] == "dr")
        cr = sum(e["amount_paise"] for e in entries if e["direction"] == "cr")
        vouchers.append({
            "index": vi, "guid": _t(v, "GUID"), "remote_id": v.get("REMOTEID"), "vchkey": v.get("VCHKEY"),
            "voucher_type": _t(v, "VOUCHERTYPENAME") or v.get("VCHTYPE"), "number": _t(v, "VOUCHERNUMBER"),
            "date": _date(_t(v, "DATE")), "party": _t(v, "PARTYLEDGERNAME"), "narration": _t(v, "NARRATION"),
            "reference": _t(v, "REFERENCE"), "cancelled": (_t(v, "ISCANCELLED") or "").lower() == "yes",
            "entries": entries, "balanced": dr == cr, "dr_paise": dr, "cr_paise": cr})
    return {"company": company, "ledgers": ledgers, "vouchers": vouchers, "warnings": warnings}


# ---------------------------------------------------------------- export envelope

def _amt(paise: int, direction: str) -> str:
    v = Decimal(paise) / 100
    return f"{-v:.2f}" if direction == "dr" else f"{v:.2f}"


def build_envelope(company: str | None, vouchers: list[dict]) -> bytes:
    """vouchers: [{voucher_type, date (ISO), number, party, narration, reference, remote_id,
    entries: [{ledger, amount_paise, direction}]}] -> TallyPrime import XML."""
    out = ['<?xml version="1.0" encoding="UTF-8"?>', "<ENVELOPE>",
           " <HEADER><TALLYREQUEST>Import Data</TALLYREQUEST></HEADER>", " <BODY>", "  <IMPORTDATA>",
           "   <REQUESTDESC>", "    <REPORTNAME>Vouchers</REPORTNAME>"]
    if company:
        out.append(f"    <STATICVARIABLES><SVCURRENTCOMPANY>{escape(company)}</SVCURRENTCOMPANY></STATICVARIABLES>")
    out += ["   </REQUESTDESC>", "   <REQUESTDATA>"]
    for v in vouchers:
        vt = escape(v["voucher_type"])
        rid = f' REMOTEID="{escape(v["remote_id"])}"' if v.get("remote_id") else ""
        out.append('    <TALLYMESSAGE xmlns:UDF="TallyUDF">')
        out.append(f'     <VOUCHER{rid} VCHTYPE="{vt}" ACTION="Create" OBJVIEW="Accounting Voucher View">')
        out.append(f"      <DATE>{v['date'].replace('-', '')}</DATE>")
        out.append(f"      <VOUCHERTYPENAME>{vt}</VOUCHERTYPENAME>")
        if v.get("number"):
            out.append(f"      <VOUCHERNUMBER>{escape(str(v['number']))}</VOUCHERNUMBER>")
        if v.get("reference"):
            out.append(f"      <REFERENCE>{escape(v['reference'])}</REFERENCE>")
        if v.get("party"):
            out.append(f"      <PARTYLEDGERNAME>{escape(v['party'])}</PARTYLEDGERNAME>")
        if v.get("narration"):
            out.append(f"      <NARRATION>{escape(v['narration'])}</NARRATION>")
        out.append("      <PERSISTEDVIEW>Accounting Voucher View</PERSISTEDVIEW>")
        for e in v["entries"]:
            out += ["      <ALLLEDGERENTRIES.LIST>",
                    f"       <LEDGERNAME>{escape(e['ledger'])}</LEDGERNAME>",
                    f"       <ISDEEMEDPOSITIVE>{'Yes' if e['direction'] == 'dr' else 'No'}</ISDEEMEDPOSITIVE>",
                    f"       <AMOUNT>{_amt(e['amount_paise'], e['direction'])}</AMOUNT>",
                    "      </ALLLEDGERENTRIES.LIST>"]
        out += ["     </VOUCHER>", "    </TALLYMESSAGE>"]
    out += ["   </REQUESTDATA>", "  </IMPORTDATA>", " </BODY>", "</ENVELOPE>", ""]
    return "\n".join(out).encode("utf-8")


# ---------------------------------------------------------------- DB-facing service (lazy imports keep the
# sandbox child free of DB modules)

def import_tally(c, engagement, doc) -> dict:
    from sqlalchemy import select

    from taxai import audit
    from taxai.integrations.common import TALLY_PARSER_VERSION
    from taxai.integrations.models import ImportRun, TallyLedger
    from taxai.models import Transaction
    from taxai.sandbox import SandboxError, run as sandbox_run
    from taxai.storage import store
    from fastapi import HTTPException

    try:
        parsed = sandbox_run("taxai.integrations.tally:parse_xml", store().get(doc.storage_key))
    except SandboxError as e:
        msg = str(e)
        raise HTTPException(422, "could not parse Tally XML: " + (msg.split("TallyError:")[-1].strip()[:300]))
    run = ImportRun(firm_id=c.firm_id, engagement_id=engagement.id, document_id=doc.id, kind="tally_xml",
                    mapping_ref="tally-xml", mapping_version="1", created_by=c.user_id)
    c.db.add(run)
    c.db.flush()
    known = {l.name: l for l in c.db.scalars(select(TallyLedger).where(TallyLedger.engagement_id == engagement.id))}
    new_ledgers = 0
    for l in parsed["ledgers"]:
        if l["name"] in known:
            continue  # non-destructive: existing masters are not overwritten
        tl = TallyLedger(firm_id=c.firm_id, engagement_id=engagement.id, document_id=doc.id, **l)
        c.db.add(tl)
        known[l["name"]] = tl
        new_ledgers += 1
    existing_keys = {(t.extra or {}).get("tally", {}).get("line_key") for t in c.db.scalars(
        select(Transaction).where(Transaction.engagement_id == engagement.id,
                                  Transaction.parser_version == TALLY_PARSER_VERSION))}
    created = skipped = unbalanced = cancelled = 0
    totals = {"dr_paise": 0, "cr_paise": 0}
    errors = []
    row = 0
    for v in parsed["vouchers"]:
        if v["cancelled"]:
            cancelled += 1
            continue
        if not v["balanced"]:
            unbalanced += 1
            errors.append({"voucher": v["number"], "error": f"unbalanced: dr {v['dr_paise']} != cr {v['cr_paise']}"})
            continue
        vkey = v["guid"] or v["remote_id"] or f"{doc.sha256[:16]}:{v['index']}"
        for li, e in enumerate(v["entries"]):
            row += 1
            line_key = f"{vkey}:{li}"
            totals[f"{e['direction']}_paise"] += e["amount_paise"]
            if line_key in existing_keys:
                skipped += 1
                continue
            c.db.add(Transaction(
                firm_id=c.firm_id, engagement_id=engagement.id, entity_id=doc.entity_id, document_id=doc.id,
                source_kind="ledger", row_index=row,
                txn_date=datetime.fromisoformat(v["date"]).date() if v["date"] else None,
                description=v["narration"] or "", amount_paise=e["amount_paise"], direction=e["direction"],
                counterparty=v["party"], reference=v["number"], section=v["voucher_type"], account_code=e["ledger"],
                parser_version=TALLY_PARSER_VERSION,
                extra={"tally": {"voucher_key": vkey, "line_key": line_key, "line": li, "guid": v["guid"],
                                 "vchkey": v["vchkey"], "voucher_type": v["voucher_type"],
                                 "voucher_number": v["number"], "voucher_index": v["index"],
                                 "company": parsed["company"]},
                       "import": {"run_id": str(run.id), "mapping": "tally-xml", "voucher_index": v["index"],
                                  "entry_index": li}}))
            created += 1
    c.db.flush()
    run.summary = {"company": parsed["company"], "vouchers": len(parsed["vouchers"]), "ledgers_in_file": len(parsed["ledgers"]),
                   "ledgers_created": new_ledgers, "lines_created": created, "lines_skipped_existing": skipped,
                   "vouchers_unbalanced": unbalanced, "vouchers_cancelled": cancelled, **totals,
                   "warnings": parsed["warnings"]}
    run.errors = errors
    run.status = "partial" if errors else "done"
    audit.record(c.db, c.firm_id, c.user_id, "import.tally", "import_run", run.id,
                 after={"document_id": str(doc.id), "lines_created": created, "unbalanced": unbalanced})
    return run


def mapping_exceptions(db, engagement_id: uuid.UUID) -> dict:
    """Ledgers used by imported vouchers (or needed for export) that have no Tally ledger master or mapping."""
    from sqlalchemy import select

    from taxai.integrations.common import TALLY_PARSER_VERSION, engagement_txns
    from taxai.integrations.models import LedgerMap, TallyLedger

    masters = {l.name for l in db.scalars(select(TallyLedger).where(TallyLedger.engagement_id == engagement_id))}
    maps = {m.account_code: m.tally_ledger for m in db.scalars(select(LedgerMap).where(LedgerMap.engagement_id == engagement_id))}
    unknown: dict[str, dict] = {}
    uncoded = []
    for t in engagement_txns(db, engagement_id):
        if t.account_code is None:
            if t.parser_version != TALLY_PARSER_VERSION:
                uncoded.append(str(t.id))
            continue
        target = maps.get(t.account_code, t.account_code)
        if target not in masters:
            u = unknown.setdefault(t.account_code, {"ledger": t.account_code, "mapped_to": maps.get(t.account_code),
                                                     "lines": 0, "dr_paise": 0, "cr_paise": 0, "transaction_ids": []})
            u["lines"] += 1
            u[f"{t.direction}_paise"] += t.amount_paise
            if len(u["transaction_ids"]) < 50:
                u["transaction_ids"].append(str(t.id))
    return {"known_ledgers": len(masters), "unknown_ledgers": sorted(unknown.values(), key=lambda x: x["ledger"]),
            "uncoded_transactions": uncoded,
            "action": "import the ledger masters from Tally or map each account to an existing Tally ledger "
                      "(PUT /engagements/{id}/tally/ledger-map)"}


def export_vouchers(db, engagement, bank_ledger: str | None) -> tuple[bytes, dict]:
    """Build an importable envelope from this engagement's transactions. Anything that cannot be mapped to a
    known Tally ledger is excluded and listed in the report (never silently dropped)."""
    from sqlalchemy import select

    from taxai.integrations.common import TALLY_PARSER_VERSION, engagement_txns
    from taxai.integrations.models import LedgerMap, TallyLedger

    masters = {l.name for l in db.scalars(select(TallyLedger).where(TallyLedger.engagement_id == engagement.id))}
    maps = {m.account_code: m.tally_ledger for m in db.scalars(select(LedgerMap).where(LedgerMap.engagement_id == engagement.id))}
    resolve = lambda code: maps.get(code, code) if code is not None else None  # noqa: E731
    company = None
    groups: dict[str, list] = defaultdict(list)
    singles = []
    for t in engagement_txns(db, engagement.id):
        tx = (t.extra or {}).get("tally")
        if t.parser_version == TALLY_PARSER_VERSION and tx:
            company = company or tx.get("company")
            groups[tx["voucher_key"]].append(t)
        elif t.source_kind in ("bank", "ledger"):
            singles.append(t)
    vouchers, excluded = [], []
    for key, lines in groups.items():
        lines.sort(key=lambda t: t.extra["tally"]["line"])
        bad = [t.account_code for t in lines if resolve(t.account_code) not in masters]
        if bad:
            excluded.append({"voucher": lines[0].reference, "reason": "unknown ledger", "ledgers": sorted(set(bad)),
                             "transaction_ids": [str(t.id) for t in lines]})
            continue
        f = lines[0]
        vouchers.append({"voucher_type": f.extra["tally"]["voucher_type"] or "Journal", "date": f.txn_date.isoformat(),
                         "number": f.reference, "party": f.counterparty, "narration": f.description,
                         "remote_id": f.extra["tally"].get("guid"),
                         "entries": [{"ledger": resolve(t.account_code), "amount_paise": t.amount_paise,
                                      "direction": t.direction} for t in lines], "txn_ids": [str(t.id) for t in lines]})
    for t in singles:
        # A single bank/ledger line becomes a 2-line voucher against the bank ledger.
        if t.source_kind == "bank":
            if not bank_ledger or bank_ledger not in masters:
                excluded.append({"transaction_ids": [str(t.id)], "reason": "bank ledger not given or not a known Tally ledger",
                                 "ledgers": [bank_ledger] if bank_ledger else []})
                continue
            contra = resolve(t.account_code)
            if t.account_code is None:
                excluded.append({"transaction_ids": [str(t.id)], "reason": "transaction has no account code", "ledgers": []})
                continue
            if contra not in masters:
                excluded.append({"transaction_ids": [str(t.id)], "reason": "unknown ledger", "ledgers": [t.account_code]})
                continue
            if t.txn_date is None:
                excluded.append({"transaction_ids": [str(t.id)], "reason": "no date", "ledgers": []})
                continue
            # Bank statement debit = withdrawal = Payment (Dr expense / Cr bank); credit = Receipt.
            pay = t.direction == "dr"
            vouchers.append({"voucher_type": "Payment" if pay else "Receipt", "date": t.txn_date.isoformat(),
                             "number": t.reference, "party": None, "narration": t.description, "remote_id": None,
                             "entries": [{"ledger": contra, "amount_paise": t.amount_paise, "direction": "dr" if pay else "cr"},
                                         {"ledger": bank_ledger, "amount_paise": t.amount_paise, "direction": "cr" if pay else "dr"}],
                             "txn_ids": [str(t.id)]})
        else:
            excluded.append({"transaction_ids": [str(t.id)], "reason": "single ledger line without its voucher", "ledgers": []})
    xml = build_envelope(company, vouchers)
    # Verify the export by re-parsing it with our own importer: balanced, same totals, same voucher count.
    check = parse_xml(xml, {})
    exp_dr = sum(e["amount_paise"] for v in vouchers for e in v["entries"] if e["direction"] == "dr")
    exp_cr = sum(e["amount_paise"] for v in vouchers for e in v["entries"] if e["direction"] == "cr")
    verified = (len(check["vouchers"]) == len(vouchers) and all(v["balanced"] for v in check["vouchers"])
                and sum(v["dr_paise"] for v in check["vouchers"]) == exp_dr
                and sum(v["cr_paise"] for v in check["vouchers"]) == exp_cr)
    report = {"vouchers_exported": len(vouchers), "excluded": excluded, "excluded_count": len(excluded),
              "dr_paise": exp_dr, "cr_paise": exp_cr, "verified": verified,
              "verification": "re-parsed with the TaxAI Tally importer: voucher count, balance and totals match"
              if verified else "verification failed", "format": SUPPORTED_FORMATS["export"][0],
              "mapping_exceptions": mapping_exceptions(db, engagement.id)}
    return xml, report
