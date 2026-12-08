"""F-047 tax-software exports with a versioned mapping and a reject report.

Sources (verified data only):
- Extracted fields with status `confirmed` or `corrected` (a person verified them, F-012).
- Transactions from documents whose status is `ready` (no open review items), not superseded.
Everything else that could have been exported (unverified, invalid, conflicting, unmapped) is listed in the
reject report. Nothing unverified is exported silently. Amounts are summed deterministically in paise and
converted to whole rupees (half-up) only at the ITR JSON boundary.

ITR JSON mapping status: DRAFT - validate against the current Income Tax Department schema before use.
This export does not file anything and does not replace the department's utility or a filing engine.
"""
import hashlib
import io
import json
import re
import uuid
from dataclasses import dataclass, field

from sqlalchemy import select

from taxai import audit
from taxai.deps import Ctx
from taxai.docai.fields import is_other
from taxai.integrations.imports import guard, to_csv
from taxai.integrations.models import ExportRun
from taxai.integrations.money import paise_to_rupees, paise_to_str
from taxai.models import Document, Engagement, ExtractedField, Transaction

ITR_MAPPING_CODE = "IN-ITR1-JSON"
ITR_MAPPING_VERSION = "2026.0-draft"
ITR_MAPPING_STATUS = "draft – validate against the current Income Tax Department schema"
GENERIC_MAPPING_CODE = "IN-GENERIC-TAX"
GENERIC_MAPPING_VERSION = "1.0"

PAN_RE = re.compile(r"^[A-Z]{5}[0-9]{4}[A-Z]$")
TAN_RE = re.compile(r"^[A-Z]{4}[0-9]{5}[A-Z]$")
VERIFIED = {"confirmed", "corrected"}


@dataclass(frozen=True)
class FieldMap:
    code: str          # stable item code in the generic export
    label: str
    itr_path: str      # dotted path under ITR.ITR1 (official field names where known)
    kind: str          # money | pan | tan | text
    agg: str = "sum"   # sum (money across documents) | single (must agree)
    per_doc: bool = False  # goes into a per-document schedule (TDS on salary)


# field_key (DOCAI-A canonical keys; aliases accepted) -> mapping
FIELD_MAP: dict[str, FieldMap] = {
    "employee_pan": FieldMap("ID.PAN", "Assessee PAN", "PersonalInfo.PAN", "pan", "single"),
    "pan": FieldMap("ID.PAN", "Assessee PAN", "PersonalInfo.PAN", "pan", "single"),
    "employee_name": FieldMap("ID.NAME", "Assessee name", "PersonalInfo.AssesseeName.SurNameOrOrgName", "text", "single"),
    "gross_salary": FieldMap("SAL.GROSS", "Gross salary", "ITR1_IncomeDeductions.GrossSalary", "money"),
    "salary_17_1": FieldMap("SAL.17_1", "Salary u/s 17(1)", "ITR1_IncomeDeductions.Salary", "money"),
    "perquisites_17_2": FieldMap("SAL.17_2", "Perquisites u/s 17(2)", "ITR1_IncomeDeductions.PerquisitesValue", "money"),
    "profits_17_3": FieldMap("SAL.17_3", "Profits in lieu of salary u/s 17(3)", "ITR1_IncomeDeductions.ProfitsInSalary", "money"),
    "standard_deduction": FieldMap("SAL.STD_DED", "Standard deduction u/s 16(ia)", "ITR1_IncomeDeductions.DeductionUs16ia", "money"),
    "entertainment_allowance": FieldMap("SAL.ENT_ALW", "Entertainment allowance u/s 16(ii)", "ITR1_IncomeDeductions.EntertainmentAlw16ii", "money"),
    "professional_tax": FieldMap("SAL.PROF_TAX", "Professional tax u/s 16(iii)", "ITR1_IncomeDeductions.ProfessionalTaxUs16iii", "money"),
    # canonical Form 16 key is `income_chargeable_salaries` (DOCAI-A); the singular is kept as an alias
    "income_chargeable_salaries": FieldMap("SAL.CHARGEABLE", "Income chargeable under Salaries", "ITR1_IncomeDeductions.IncomeFromSal", "money"),
    "income_chargeable_salary": FieldMap("SAL.CHARGEABLE", "Income chargeable under Salaries", "ITR1_IncomeDeductions.IncomeFromSal", "money"),
    "house_property_income": FieldMap("HP.TOTAL", "Income from house property", "ITR1_IncomeDeductions.TotalIncomeOfHP", "money"),
    "income_other_sources": FieldMap("OS.TOTAL", "Income from other sources", "ITR1_IncomeDeductions.IncomeOthSrc", "money"),
    "deduction_80c": FieldMap("VIA.80C", "Deduction u/s 80C", "ITR1_IncomeDeductions.UsrDeductUndChapVIA.Section80C", "money"),
    "deduction_80ccd1b": FieldMap("VIA.80CCD1B", "Deduction u/s 80CCD(1B)", "ITR1_IncomeDeductions.UsrDeductUndChapVIA.Section80CCD1B", "money"),
    "deduction_80d": FieldMap("VIA.80D", "Deduction u/s 80D", "ITR1_IncomeDeductions.UsrDeductUndChapVIA.Section80D", "money"),
    "deduction_80g": FieldMap("VIA.80G", "Deduction u/s 80G", "ITR1_IncomeDeductions.UsrDeductUndChapVIA.Section80G", "money"),
    "deduction_80tta": FieldMap("VIA.80TTA", "Deduction u/s 80TTA", "ITR1_IncomeDeductions.UsrDeductUndChapVIA.Section80TTA", "money"),
    "deduction_80ttb": FieldMap("VIA.80TTB", "Deduction u/s 80TTB", "ITR1_IncomeDeductions.UsrDeductUndChapVIA.Section80TTB", "money"),
    "advance_tax": FieldMap("TAX.ADVANCE", "Advance tax paid", "TaxPaid.TaxesPaid.AdvanceTax", "money"),
    "self_assessment_tax": FieldMap("TAX.SAT", "Self-assessment tax paid", "TaxPaid.TaxesPaid.SelfAssessmentTax", "money"),
    # Per-employer schedule (one entry per Form 16)
    "employer_tan": FieldMap("TDS192.TAN", "Employer TAN", "TDSonSalaries.TDSonSalary[].EmployerOrDeductorOrCollectDetl.TAN", "tan", "single", True),
    "employer_name": FieldMap("TDS192.NAME", "Employer name", "TDSonSalaries.TDSonSalary[].EmployerOrDeductorOrCollectDetl.EmployerOrDeductorOrCollecterName", "text", "single", True),
    # canonical Form 16 key is `tds_total` (DOCAI-A); `tds_salary` kept as an alias. `total_tds` is NOT mapped:
    # it is the Form 26AS / AIS all-sections total; 26AS/AIS TDS is exported from transactions (below).
    "tds_total": FieldMap("TDS192.TDS", "Tax deducted on salary", "TDSonSalaries.TDSonSalary[].TotalTDSSal", "money", "sum", True),
    "tds_salary": FieldMap("TDS192.TDS", "Tax deducted on salary", "TDSonSalaries.TDSonSalary[].TotalTDSSal", "money", "sum", True),
}
VIA_KEYS = ["Section80C", "Section80CCD1B", "Section80D", "Section80G", "Section80TTA", "Section80TTB"]


@dataclass
class Collected:
    items: list[dict] = field(default_factory=list)   # exported values with provenance
    rejects: list[dict] = field(default_factory=list)
    salary_tds: list[dict] = field(default_factory=list)
    other_tds: list[dict] = field(default_factory=list)


def _live_documents(db, engagement_id: uuid.UUID) -> dict[uuid.UUID, Document]:
    docs = list(db.scalars(select(Document).where(Document.engagement_id == engagement_id)))
    superseded = {d.version_of for d in docs if d.version_of}
    return {d.id: d for d in docs if d.status not in ("rejected", "duplicate", "failed") and d.id not in superseded}


def _reject(col: Collected, reason: str, **ref) -> None:
    col.rejects.append({"reason": reason, **{k: (str(v) if isinstance(v, uuid.UUID) else v) for k, v in ref.items()}})


def _valid(fm: FieldMap, f: ExtractedField) -> str | None:
    if fm.kind == "money":
        if f.value_paise is None:
            return "money field has no value_paise"
        if f.value_paise < 0:
            return "negative amount"
    else:
        v = (f.value_text or "").strip().upper() if fm.kind in ("pan", "tan") else (f.value_text or "").strip()
        if not v:
            return "empty value"
        if fm.kind == "pan" and not PAN_RE.match(v):
            return f"invalid PAN format {v!r}"
        if fm.kind == "tan" and not TAN_RE.match(v):
            return f"invalid TAN format {v!r}"
    return None


def collect(db, engagement: Engagement) -> Collected:
    col = Collected()
    docs = _live_documents(db, engagement.id)
    fields = list(db.scalars(select(ExtractedField).where(ExtractedField.document_id.in_(list(docs) or [uuid.uuid4()]))
                             .order_by(ExtractedField.document_id, ExtractedField.field_key)))
    singles: dict[str, list] = {}
    sums: dict[str, list] = {}
    per_doc: dict[uuid.UUID, dict] = {}
    doc_income: dict[uuid.UUID, int] = {}
    for f in fields:
        if is_other(f.field_key):
            continue  # generic `other.*` captures are never exported, nor listed as unmapped rejects
        d = docs[f.document_id]
        ref = {"field_id": f.id, "field_key": f.field_key, "document_id": d.id, "document_name": d.original_filename,
               "page_no": f.page_no, "status": f.status}
        fm = FIELD_MAP.get(f.field_key)
        if fm is None:
            _reject(col, "unmapped: no field in this mapping version", **ref)
            continue
        if f.status not in VERIFIED:
            _reject(col, f"unverified: field status is '{f.status}' (confirm or correct it in review first)", **ref)
            continue
        err = _valid(fm, f)
        if err:
            _reject(col, f"invalid: {err}", **ref)
            continue
        val = f.value_paise if fm.kind == "money" else (f.value_text or "").strip()
        if fm.kind in ("pan", "tan"):
            val = val.upper()
        entry = {**{k: str(v) if isinstance(v, uuid.UUID) else v for k, v in ref.items()}, "value": val, "fm": fm}
        if f.field_key == "income_chargeable_salary":
            doc_income[d.id] = doc_income.get(d.id, 0) + val
        if fm.per_doc:
            per_doc.setdefault(d.id, {"document_id": str(d.id), "document_name": d.original_filename})[fm.code] = entry
        elif fm.agg == "single":
            singles.setdefault(fm.code, []).append(entry)
        else:
            sums.setdefault(fm.code, []).append(entry)
    for code, entries in singles.items():
        values = {e["value"] for e in entries}
        if len(values) > 1:
            for e in entries:
                _reject(col, f"conflict: {code} has different verified values {sorted(values)}",
                        **{k: e[k] for k in ("field_id", "field_key", "document_id", "document_name", "page_no")})
            continue
        e = entries[0]
        col.items.append(_item(e["fm"], e["value"], entries))
    for code, entries in sums.items():
        col.items.append(_item(entries[0]["fm"], sum(e["value"] for e in entries), entries))
    for doc_id, g in per_doc.items():
        tan, tds = g.get("TDS192.TAN"), g.get("TDS192.TDS")
        if not tan or not tds:
            for e in [x for x in g.values() if isinstance(x, dict) and "fm" in x]:
                _reject(col, "incomplete: TDS on salary needs a verified employer TAN and TDS amount from the same Form 16",
                        **{k: e[k] for k in ("field_id", "field_key", "document_id", "document_name", "page_no")})
            continue
        name = g.get("TDS192.NAME")
        entry = {"tan": tan["value"], "name": name["value"] if name else None, "tds_paise": tds["value"],
                 "document_id": str(doc_id), "sources": [tan["field_id"], tds["field_id"]] + ([name["field_id"]] if name else [])}
        if doc_id in doc_income:
            entry["income_paise"] = doc_income[doc_id]
        else:
            _reject(col, "incomplete: IncChrgSal left out of TDSonSalary (no verified income_chargeable_salary on this Form 16)",
                    document_id=doc_id, document_name=g["document_name"])
        col.salary_tds.append(entry)
    # TDS other than salary from 26AS / AIS rows (verified = their document has no open review items)
    has_form16_tds = bool(col.salary_tds)
    txns = db.scalars(select(Transaction).where(Transaction.engagement_id == engagement.id,
                                                Transaction.source_kind.in_(["26as", "ais"]),
                                                Transaction.superseded.is_(False)).order_by(Transaction.row_index))
    for t in txns:
        d = docs.get(t.document_id)
        ref = {"transaction_id": t.id, "document_id": t.document_id, "document_name": d.original_filename if d else None,
               "page_no": t.page_no, "source_kind": t.source_kind}
        if d is None:
            _reject(col, "source document is superseded, duplicate or rejected", **ref)
            continue
        if d.status != "ready":
            _reject(col, f"unverified: source document status is '{d.status}'", **ref)
            continue
        if not t.tax_paise:
            continue  # no tax deducted: nothing to claim
        if not t.tax_id or not TAN_RE.match(t.tax_id.upper()):
            _reject(col, f"invalid: deductor TAN {t.tax_id!r}", **ref)
            continue
        if (t.section or "").startswith("192"):
            if has_form16_tds:
                _reject(col, "duplicate source: salary TDS is taken from the verified Form 16", **ref)
                continue
            col.salary_tds.append({"tan": t.tax_id.upper(), "name": t.counterparty, "tds_paise": t.tax_paise,
                                   "income_paise": t.amount_paise, "document_id": str(t.document_id),
                                   "sources": [str(t.id)]})
            continue
        col.other_tds.append({"tan": t.tax_id.upper(), "name": t.counterparty, "section": t.section,
                              "amount_paise": t.amount_paise, "tds_paise": t.tax_paise, "transaction_id": str(t.id),
                              "document_id": str(t.document_id), "page_no": t.page_no})
    return col


def _item(fm: FieldMap, value, entries: list[dict]) -> dict:
    return {"code": fm.code, "label": fm.label, "itr_path": fm.itr_path, "kind": fm.kind, "value": value,
            "sources": [{k: e[k] for k in ("field_id", "document_id", "document_name", "page_no")} for e in entries]}


def _set(d: dict, path: str, value) -> None:
    parts = path.split(".")
    for p in parts[:-1]:
        d = d.setdefault(p, {})
    d[parts[-1]] = value


def assessment_year(fy: str) -> str:
    return str(int(fy[:4]) + 1)  # FY 2025-26 -> AY 2026-27 -> "2026"


def build_itr1(engagement: Engagement, col: Collected, software_id: str | None, today: str) -> dict:
    itr: dict = {
        "CreationInfo": {"SWVersionNo": "1.0", "SWCreatedBy": software_id or "UNREGISTERED",
                         "JSONCreatedBy": software_id or "UNREGISTERED", "JSONCreationDate": today,
                         "IntermediaryCity": "", "Digest": "-"},
        "Form_ITR1": {"FormName": "ITR-1", "Description": "For Indls having Income from Salary, Pension, family "
                      "pension and Interest", "AssessmentYear": assessment_year(engagement.financial_year),
                      "SchemaVer": "Ver1.0", "FormVer": "Ver1.0"},
    }
    for it in col.items:
        v = paise_to_rupees(it["value"]) if it["kind"] == "money" else it["value"]
        _set(itr, it["itr_path"], v)
    via = itr.get("ITR1_IncomeDeductions", {}).get("UsrDeductUndChapVIA")
    if via is not None:
        via["TotalChapVIADeductions"] = sum(via.get(k, 0) for k in VIA_KEYS)
    sal = [{"EmployerOrDeductorOrCollectDetl": {"TAN": s["tan"], "EmployerOrDeductorOrCollecterName": s["name"] or ""},
            **({"IncChrgSal": paise_to_rupees(s["income_paise"])} if "income_paise" in s else {}),
            "TotalTDSSal": paise_to_rupees(s["tds_paise"])}
           for s in col.salary_tds]
    oth = [{"EmployerOrDeductorOrCollectDetl": {"TAN": o["tan"], "EmployerOrDeductorOrCollecterName": o["name"] or ""},
            "AmtForTaxDeduct": paise_to_rupees(o["amount_paise"]), "DeductedYr": engagement.financial_year[:4],
            "TotTDSOnAmtPaid": paise_to_rupees(o["tds_paise"]), "ClaimOutOfTotTDSOnAmtPaid": paise_to_rupees(o["tds_paise"])}
           for o in col.other_tds]
    if sal:
        itr["TDSonSalaries"] = {"TDSonSalary": sal, "TotalTDSonSalaries": sum(s["TotalTDSSal"] for s in sal)}
    if oth:
        itr["TDSonOthThanSals"] = {"TDSonOthThanSal": oth, "TotalTDSonOthThanSals": sum(o["ClaimOutOfTotTDSOnAmtPaid"] for o in oth)}
    tds_total = sum(s["TotalTDSSal"] for s in sal) + sum(o["ClaimOutOfTotTDSOnAmtPaid"] for o in oth)
    paid = itr.setdefault("TaxPaid", {}).setdefault("TaxesPaid", {})
    paid["TDS"] = tds_total
    paid.setdefault("TCS", 0)
    paid.setdefault("AdvanceTax", 0)
    paid.setdefault("SelfAssessmentTax", 0)
    paid["TotalTaxesPaid"] = paid["TDS"] + paid["TCS"] + paid["AdvanceTax"] + paid["SelfAssessmentTax"]
    return {"ITR": {"ITR1": itr}}


def _record(c: Ctx, engagement: Engagement, kind: str, code: str, version: str, exported: int, rejects: list,
            output: bytes, summary: dict) -> ExportRun:
    run = ExportRun(firm_id=c.firm_id, engagement_id=engagement.id, kind=kind, mapping_code=code, mapping_version=version,
                    exported_count=exported, rejected_count=len(rejects), rejects=rejects, summary=summary,
                    output_sha256=hashlib.sha256(output).hexdigest(), created_by=c.user_id)
    c.db.add(run)
    c.db.flush()
    audit.record(c.db, c.firm_id, c.user_id, f"export.{kind}", "export_run", run.id,
                 after={"mapping": f"{code}@{version}", "exported": exported, "rejected": len(rejects)})
    return run


def run_out(r: ExportRun) -> dict:
    return {"id": str(r.id), "engagement_id": str(r.engagement_id), "kind": r.kind, "mapping_code": r.mapping_code,
            "mapping_version": r.mapping_version, "exported_count": r.exported_count, "rejected_count": r.rejected_count,
            "rejects": r.rejects, "summary": r.summary, "output_sha256": r.output_sha256,
            "created_at": r.created_at.isoformat()}


def export_itr_json(c: Ctx, engagement: Engagement, form: str, software_id: str | None) -> dict:
    from taxai.integrations.common import now
    mapping = {"code": ITR_MAPPING_CODE, "version": ITR_MAPPING_VERSION, "status": ITR_MAPPING_STATUS, "form": form}
    if form.upper() != "ITR1":
        col = Collected(rejects=[{"reason": f"form {form} has no mapping yet; only ITR1 is mapped in this version"}])
        itr = None
    elif engagement.tax_law != "ITA1961":
        col = Collected(rejects=[{"reason": f"tax law {engagement.tax_law}: no ITR JSON mapping for Income-tax Act 2025 "
                                            "tax years yet (forms and schema are being renumbered); nothing exported"}])
        itr = None
    else:
        col = collect(c.db, engagement)
        itr = build_itr1(engagement, col, software_id, now().date().isoformat())
        if not software_id:
            col.rejects.append({"reason": "warning: CreationInfo.SWCreatedBy needs a software id registered with the "
                                          "Income Tax Department (TAXAI_ITD_SOFTWARE_ID); the JSON is for review/import "
                                          "into a registered utility until then"})
    out = {"mapping": mapping, "draft": True, "itr": itr,
           "exported_items": [{k: v for k, v in i.items()} for i in col.items],
           "schedules": {"tds_on_salary": col.salary_tds, "tds_other_than_salary": col.other_tds},
           "reject_report": col.rejects,
           "disclaimer": "Export only. Validate with the department's offline utility/schema; nothing is filed."}
    data = json.dumps(out, sort_keys=True, default=str).encode()
    n = len(col.items) + len(col.salary_tds) + len(col.other_tds)
    run = _record(c, engagement, "itr_json", ITR_MAPPING_CODE, ITR_MAPPING_VERSION, n, col.rejects, data,
                  {"form": form, "assessment_year": assessment_year(engagement.financial_year)})
    out["export_run_id"] = str(run.id)
    return out


GENERIC_COLUMNS = ["record", "item_code", "label", "itr_path", "value_rupees", "value_paise", "value_text", "tan",
                   "section", "source_document_id", "source_document_name", "page_no", "source_ref"]


def generic_rows(col: Collected) -> list[list]:
    rows = []
    for it in col.items:
        money = it["kind"] == "money"
        s = it["sources"][0] if it["sources"] else {}
        rows.append(["item", it["code"], it["label"], it["itr_path"], paise_to_str(it["value"]) if money else "",
                     it["value"] if money else "", "" if money else guard(it["value"]), "", "", s.get("document_id", ""),
                     guard(s.get("document_name") or ""), s.get("page_no") or "",
                     ";".join(x["field_id"] for x in it["sources"])])
    for t in col.salary_tds:
        rows.append(["tds_salary", "TDS192", "TDS on salary", "TDSonSalaries.TDSonSalary[]", paise_to_str(t["tds_paise"]),
                     t["tds_paise"], guard(t["name"] or ""), t["tan"], "192", t["document_id"], "", "", ";".join(t["sources"])])
    for t in col.other_tds:
        rows.append(["tds_other", "TDS_OTH", "TDS other than salary", "TDSonOthThanSals.TDSonOthThanSal[]",
                     paise_to_str(t["tds_paise"]), t["tds_paise"], guard(t["name"] or ""), t["tan"], t["section"] or "",
                     t["document_id"], "", t["page_no"] or "", t["transaction_id"]])
    return rows


REJECT_COLUMNS = ["reason", "field_key", "field_id", "transaction_id", "document_id", "document_name", "page_no", "status"]


def export_generic(c: Ctx, engagement: Engagement, fmt: str) -> tuple[bytes, str, ExportRun]:
    col = collect(c.db, engagement)
    rows = generic_rows(col)
    rej = [[guard(str(r.get(k, "") if r.get(k) is not None else "")) for k in REJECT_COLUMNS] for r in col.rejects]
    if fmt == "csv":
        data, mime = to_csv(GENERIC_COLUMNS, rows), "text/csv; charset=utf-8"
    else:
        import openpyxl
        wb = openpyxl.Workbook()
        ws = wb.active
        ws.title = "Export"
        for sheet, header, body in ((ws, GENERIC_COLUMNS, rows), (wb.create_sheet("Rejects"), REJECT_COLUMNS, rej)):
            sheet.append(header)
            for i, r in enumerate(body, start=2):
                for j, v in enumerate(r, start=1):
                    cell = sheet.cell(row=i, column=j, value=v)
                    if isinstance(v, str):
                        cell.data_type = "s"
        about = wb.create_sheet("About")
        about.append(["Mapping", f"{GENERIC_MAPPING_CODE} v{GENERIC_MAPPING_VERSION}"])
        about.append(["Engagement", engagement.name, engagement.financial_year])
        about.append(["Note", "Verified data only. See the Rejects sheet for everything not exported."])
        buf = io.BytesIO()
        wb.save(buf)
        data, mime = buf.getvalue(), "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    run = _record(c, engagement, f"tax_software_{fmt}", GENERIC_MAPPING_CODE, GENERIC_MAPPING_VERSION, len(rows),
                  col.rejects, data, {"format": fmt})
    return data, mime, run
