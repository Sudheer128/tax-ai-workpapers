"""Form 16, Form 26AS / Form 168 (text + PDF), AIS (JSON, CSV, summary PDF), TIS (PDF, CSV)."""
import json
import random
from collections import OrderedDict
from datetime import date

from taxai.synthetic.pdf import LEFT, ColSpec, PdfBuilder, fmt_inr, fmt_plain
from taxai.synthetic.scenario import Scenario, TdsEntry, ay_of, fy_dates, tax_law
from taxai.synthetic.types import WATERMARK, SyntheticFile, csv_bytes

QUARTERS = [("Q1", (4, 5, 6)), ("Q2", (7, 8, 9)), ("Q3", (10, 11, 12)), ("Q4", (1, 2, 3))]
NEW_ACT_SECTION = {"192": "392", "194A": "393(1)", "194J": "393(1)"}  # ITA 2025 renumbering (SME to confirm)


def quarter_of(d: date) -> str:
    return next(q for q, ms in QUARTERS if d.month in ms)


def _num(paise: int) -> float:
    return float(fmt_plain(paise))


# ---------------------------------------------------------------- Form 16

def _receipt(rng: random.Random) -> str:
    return "".join(rng.choice("ABCDEFGHJKLMNPQRSTUVWXYZ") for _ in range(8))


# Part B as the statutory annexure prints it: (label, truth key); None = a heading with no amount. Lines this
# employee has nothing under (entertainment allowance, 80CCC, 80CCD(2), 80E, 80G, 80TTA/80TTB) are not printed.
PART_B_LINES = [
    ("1. Gross Salary", None),
    ("(a) Salary as per provisions contained in section 17(1)", "salary_17_1"),
    ("(b) Value of perquisites under section 17(2)", "perquisites_17_2"),
    ("(c) Profits in lieu of salary under section 17(3)", "profits_17_3"),
    ("(d) Total", "gross_salary"),
    ("2. Less: Allowances to the extent exempt under section 10", None),
    ("(a) Travel concession or assistance under section 10(5)", "exemption_10_5"),
    ("(b) House rent allowance under section 10(13A)", "exemption_10_13a"),
    ("(c) Amount of any other exemption under section 10", "exemption_10_other"),
    ("(d) Total amount of exemption claimed under section 10", "exemption_10_total"),
    ("3. Total amount of salary received from current employer [1(d)-2(d)]", "salary_current_employer"),
    ("4. Less: Deductions under section 16", None),
    ("(a) Standard deduction under section 16(ia)", "standard_deduction"),
    ("(b) Tax on employment under section 16(iii)", "professional_tax"),
    ("5. Total amount of deductions under section 16 [4(a)+4(b)]", "deductions_16_total"),
    ('6. Income chargeable under the head "Salaries" [3-5]', "income_chargeable_salaries"),
    ("7. Add: Any other income reported by the employee under section 192(2B)", None),
    ("(a) Income (or admissible loss) from house property reported by employee offered for TDS", "house_property_income"),
    ("(b) Income under the head Other Sources offered for TDS", "income_other_sources"),
    ("8. Total amount of other income reported by the employee [7(a)+7(b)]", "other_income_reported"),
    ("9. Gross total income (6+8)", "gross_total_income"),
    ("10. Deductions under Chapter VI-A", None),
    ("(a) Deduction in respect of life insurance premia, contributions to provident fund etc. under section 80C",
     "deduction_80c"),
    ("(b) Deduction in respect of contribution by taxpayer to pension scheme under section 80CCD(1)", "deduction_80ccd1"),
    ("(c) Total deduction under section 80C, 80CCC and 80CCD(1)", "deduction_80c"),  # 80CCC and 80CCD(1) are nil
    ("(d) Deduction in respect of amount paid/deposited to notified pension scheme under section 80CCD(1B)",
     "deduction_80ccd1b"),
    ("(e) Deduction in respect of health insurance premia under section 80D", "deduction_80d"),
    ("(f) Amount deductible under any other provision(s) of Chapter VI-A", "deduction_via_other"),
    ("11. Aggregate of deductible amount under Chapter VI-A", "deduction_via_total"),
    ("12. Total taxable income (9-11)", "total_taxable_income"),
    ("13. Tax on total income", "tax_on_total_income"),
    ("14. Rebate under section 87A, if applicable", "rebate_87a"),
    ("15. Surcharge, wherever applicable", "surcharge"),
    ("16. Health and education cess", "health_education_cess"),
    ("17. Tax payable (13+15+16-14)", "tax_payable_before_relief"),
    ("18. Less: Relief under section 89", "relief_89"),
    ("19. Net tax payable (17-18)", "tax_payable"),
    ("20. Total tax deducted", "tds_part_b"),
]


def _part_b(sc: Scenario, gross: int, tds_total: int) -> dict[str, int]:
    """Old-regime salary computation (the employee opted out of 115BAC): HRA exemption from the rent actually
    paid, professional tax, PF + insurance under 80C, NPS 80CCD(1B), health cover 80D. The employer deducted
    exactly the tax computed, so net tax payable = TDS (4% cess carved out of it)."""
    rng = random.Random(f"form16-partb:{sc.seed}:{sc.fy}")  # own stream: Part A receipts stay unchanged
    p = sc.salary_parts
    perq = rng.randint(6, 30) * 100000
    basic, hra = 12 * p["basic"], 12 * p["hra"]
    hra_ex = max(0, min(hra, 12 * sc.rent - basic // 10, basic * 40 // 100)) // 100 * 100
    lta = rng.randint(15, 40) * 100000 if rng.random() < 0.5 else 0
    exempt = hra_ex + lta
    std, pt = 5000000, 12 * p["pt"]
    chargeable = gross - exempt - std - pt
    d80c = min(12 * p["pf"] + rng.randint(20, 60) * 100000, 15000000)
    d80ccd1b, d80d = 5000000, rng.randint(15, 25) * 100000
    via = d80c + d80ccd1b + d80d
    cess = tds_total * 4 // 104 // 100 * 100
    return {"salary_17_1": gross - perq, "perquisites_17_2": perq, "profits_17_3": 0, "gross_salary": gross,
            "exemption_10_5": lta, "exemption_10_13a": hra_ex, "exemption_10_other": 0, "exemption_10_total": exempt,
            "salary_current_employer": gross - exempt, "standard_deduction": std, "professional_tax": pt,
            "deductions_16_total": std + pt, "income_chargeable_salaries": chargeable, "house_property_income": 0,
            "income_other_sources": 0, "other_income_reported": 0, "gross_total_income": chargeable,
            "deduction_80c": d80c, "deduction_80ccd1": 0, "deduction_80ccd1b": d80ccd1b, "deduction_80d": d80d,
            "deduction_via_other": 0, "deduction_via_total": via, "total_taxable_income": max(chargeable - via, 0),
            "tax_on_total_income": tds_total - cess, "rebate_87a": 0, "surcharge": 0, "health_education_cess": cess,
            "tax_payable_before_relief": tds_total, "relief_89": 0, "tax_payable": tds_total, "tds_part_b": tds_total}


def form16_pdf(sc: Scenario, filename: str) -> SyntheticFile:
    rng = random.Random(f"form16:{sc.seed}:{sc.fy}")
    start, end = fy_dates(sc.fy)
    sal = [e for e in sc.tds_entries if e.section == "192"]
    new_act = tax_law(sc.fy) == "ITA2025"
    year_label, year_value = ("Tax Year", sc.fy) if new_act else ("Assessment Year", sc.ay)
    gross = sum(e.amount for e in sal)
    tds_total = sum(e.tds for e in sal)
    pb = _part_b(sc, gross, tds_total)
    b = PdfBuilder(title="Form 16", author=sc.employer.name)
    b.new_page()
    b.heading("FORM NO. 16")
    b.line("[See rule 31(1)(a)] Certificate under section 203 of the Income-tax Act for tax deducted at source on salary",
           size=7.5)
    b.line("PART A", bold=True)
    b.kv([("Name of the Employer", sc.employer.name), ("Address of the Employer", f"Plot 12, MIDC, {sc.employer.city}"),
          ("Name of the Employee", sc.taxpayer.name), ("PAN of the Deductor", sc.employer.pan),
          ("TAN of the Deductor", sc.employer.tan), ("PAN of the Employee", sc.taxpayer.pan),
          (year_label, year_value), ("Period with the Employer", f"From {start:%d-%m-%Y} To {end:%d-%m-%Y}")], x_value=210)
    b.nl(4)
    b.line("Summary of amount paid/credited and tax deducted at source thereon in respect of the employee", bold=True, size=8)
    cols = [ColSpec("Quarter", LEFT, 80), ColSpec("Receipt Number", 90, 190), ColSpec("Amount Paid/Credited", 200, 330, "right"),
            ColSpec("Tax Deducted", 340, 440, "right"), ColSpec("Tax Deposited", 450, 555, "right")]
    rows, qtruth = [], []
    for q, months in QUARTERS:
        es = [e for e in sal if e.date.month in months]
        amt, tds = sum(e.amount for e in es), sum(e.tds for e in es)
        rec = _receipt(rng)
        rows.append([q, rec, fmt_inr(amt), fmt_inr(tds), fmt_inr(tds)])
        qtruth.append({"quarter": q, "reference": rec, "amount_paise": amt, "tax_paise": tds})
    rows.append(["Total", "", fmt_inr(gross), fmt_inr(tds_total), fmt_inr(tds_total)])
    b.table(cols, rows)
    b.new_page()
    b.line("PART B (Annexure) - Details of Salary Paid and any other income and tax deducted", bold=True)
    b.line("Whether opting out of taxation u/s 115BAC(1A)?  Yes", size=7.5)
    b.kv([(label, fmt_inr(pb[key]) if key else "") for label, key in PART_B_LINES], x_value=480, size=7)
    b.nl(6)
    b.line(f"Verification: I, authorised signatory of {sc.employer.name}, certify the above. (synthetic, unsigned)", size=7)
    b.line(f"Place: {sc.employer.city}", size=7)
    b.line(f"Date: {end.year}-06-15", size=7)
    truth = {"doc_type": "form16", "format": "pdf", "fields": {
        "employer_name": sc.employer.name, "employer_tan": sc.employer.tan, "employer_pan": sc.employer.pan,
        "employee_name": sc.taxpayer.name, "employee_pan": sc.taxpayer.pan,
        ("tax_year" if new_act else "assessment_year"): year_value,
        "period_from": start.isoformat(), "period_to": end.isoformat(), "gross_salary": gross,
        **{k: v for k, v in pb.items() if k != "gross_salary"}, "tax_regime": "old", "tds_total": tds_total},
        # captured by the generic label / value pass (`other.*`), not by the Form 16 field list
        "other_fields": {"other.address_of_the_employer": f"Plot 12, MIDC, {sc.employer.city}",
                         "other.place": sc.employer.city,
                         "other.total_deduction_under_section_80c_80ccc_and_80ccd_1": pb["deduction_80c"]},
        "transactions": [{"row_index": i, "txn_date": None, "amount_paise": q["amount_paise"], "direction": "cr",
                          "tax_paise": q["tax_paise"], "reference": q["reference"], "section": "192",
                          "tax_id": sc.employer.tan} for i, q in enumerate(qtruth)]}
    return SyntheticFile(filename, b.finish(), "form16", truth)


# ---------------------------------------------------------------- Form 26AS / Form 168

def entries_26as(sc: Scenario) -> tuple[list[TdsEntry], list[dict]]:
    """26AS = TDS entries minus one late-filed 194J entry (visible in AIS only); truth labels returned."""
    jj = [e for e in sc.tds_entries if e.section == "194J"]
    planted = []
    skip = None
    if jj:
        skip = jj[len(jj) // 2]
        planted.append({"kind": "missing_in_26as", "section": "194J", "date": skip.date.isoformat(),
                        "amount_paise": skip.amount, "tax_paise": skip.tds, "deductor_tan": skip.deductor.tan})
    return [e for e in sc.tds_entries if e is not skip], planted


def _group(entries: list[TdsEntry]) -> "OrderedDict[str, list[TdsEntry]]":
    g: OrderedDict = OrderedDict()
    for e in sorted(entries, key=lambda e: (e.deductor.name, e.date)):
        g.setdefault(e.deductor.tan, []).append(e)
    return g


def _truth_26as(sc, groups, fy, new_act, fmt):
    rows, i = [], 0
    for tan, es in groups.items():
        for e in es:
            rows.append({"row_index": i, "txn_date": e.date.isoformat(), "amount_paise": e.amount, "direction": "cr",
                         "tax_paise": e.tds, "section": NEW_ACT_SECTION.get(e.section, e.section) if new_act else e.section,
                         "tax_id": tan, "counterparty": e.deductor.name.upper()})
            i += 1
    fields = {"pan": sc.taxpayer.pan, "assessee_name": sc.taxpayer.name, "financial_year": fy,
              "form_variant": "form168" if new_act else "form26as",
              "total_tds": sum(e.tds for es in groups.values() for e in es),
              "total_amount_paid": sum(e.amount for es in groups.values() for e in es)}
    if new_act:
        fields["tax_year"] = fy
    else:
        fields["assessment_year"] = ay_of(fy)
    return {"doc_type": "form26as", "format": fmt, "fields": fields, "transactions": rows}


def form26as_txt(sc: Scenario, filename: str, *, corrupt_total: bool = False) -> SyntheticFile:
    """TRACES-style caret-delimited text export (Form 168 layout for tax years under the 2025 Act)."""
    fy = sc.fy
    entries, planted = entries_26as(sc)
    new_act = tax_law(fy) == "ITA2025"
    groups = _group(entries)
    out = [WATERMARK]
    if new_act:
        out += ["Form No. 168 - Annual Tax Statement (Income-tax Act, 2025)",
                f"File Creation Date^15-07-{int(fy[:4]) + 1}",
                f"Permanent Account Number (PAN)^{sc.taxpayer.pan}^Current Status of PAN^Active^Tax Year^{fy}"]
    else:
        out += ["Annual Tax Statement under Section 203AA of the Income Tax Act, 1961 (Form 26AS)",
                f"File Creation Date^15-07-{int(fy[:4]) + 1}",
                f"Permanent Account Number (PAN)^{sc.taxpayer.pan}^Current Status of PAN^Active^Financial Year^{fy}"
                f"^Assessment Year^{ay_of(fy)}"]
    out += [f"Name of Assessee^{sc.taxpayer.name}", f"Address of Assessee^Flat 4, Synthetic Residency, {sc.taxpayer.city}",
            "", "PART-I - Details of Tax Deducted at Source",
            "Sr. No.^Name of Deductor^TAN of Deductor^^^^^Total Amount Paid / Credited(Rs.)^Total Tax Deducted(Rs.)"
            "^Total TDS Deposited(Rs.)"]
    for n, (tan, es) in enumerate(groups.items(), start=1):
        amt, tds = sum(e.amount for e in es), sum(e.tds for e in es)
        if corrupt_total and n == 1:
            tds += 100000
        out.append(f"{n}^{es[0].deductor.name.upper()}^{tan}^^^^^{fmt_plain(amt)}^{fmt_plain(tds)}^{fmt_plain(tds)}")
        out.append("^Sr. No.^Section^Transaction Date^Status of Booking^Date of Booking^Remarks"
                   "^Amount Paid / Credited(Rs.)^Tax Deducted(Rs.)^TDS Deposited(Rs.)")
        for k, e in enumerate(es, start=1):
            sec = NEW_ACT_SECTION.get(e.section, e.section) if new_act else e.section
            out.append(f"^{k}^{sec}^{e.date:%d-%b-%Y}^F^{e.booking_date:%d-%b-%Y}^-^{fmt_plain(e.amount)}"
                       f"^{fmt_plain(e.tds)}^{fmt_plain(e.tds)}")
    out += ["", "PART-II - Details of Tax Collected at Source", "No Transactions Present",
            "PART-III - Details of Tax Paid (other than TDS or TCS)", "No Transactions Present", ""]
    truth = _truth_26as(sc, groups, fy, new_act, "txt")
    truth["planted"] = planted
    if corrupt_total:
        truth["corrupted_total"] = True
    return SyntheticFile(filename, "\n".join(out).encode("utf-8"), "form26as", truth)


def form26as_pdf(sc: Scenario, filename: str) -> SyntheticFile:
    entries, planted = entries_26as(sc)
    fy = sc.fy
    new_act = tax_law(fy) == "ITA2025"
    groups = _group(entries)
    b = PdfBuilder(title="Form 26AS", author="TRACES (synthetic)")
    b.new_page()
    b.heading("Form No. 168 - Annual Tax Statement" if new_act else "Form 26AS - Annual Tax Statement")
    kv = [("Permanent Account Number (PAN)", sc.taxpayer.pan), ("Name of Assessee", sc.taxpayer.name)]
    kv += [("Tax Year", fy)] if new_act else [("Financial Year", fy), ("Assessment Year", ay_of(fy))]
    b.kv(kv, x_value=220)
    b.nl(4)
    b.line("PART-I - Details of Tax Deducted at Source", bold=True)
    cols = [ColSpec("Sr.", LEFT, 60), ColSpec("Section", 64, 110), ColSpec("Transaction Date", 115, 185),
            ColSpec("Booking", 190, 225), ColSpec("Date of Booking", 230, 300),
            ColSpec("Amount Paid/Credited", 310, 410, "right"), ColSpec("Tax Deducted", 415, 480, "right"),
            ColSpec("TDS Deposited", 485, 555, "right")]
    for n, (tan, es) in enumerate(groups.items(), start=1):
        amt, tds = sum(e.amount for e in es), sum(e.tds for e in es)
        b.line(f"Deductor {n}: {es[0].deductor.name.upper()}   TAN: {tan}", bold=True)
        rows = [[str(k), NEW_ACT_SECTION.get(e.section, e.section) if new_act else e.section, f"{e.date:%d-%b-%Y}", "F",
                 f"{e.booking_date:%d-%b-%Y}", fmt_inr(e.amount), fmt_inr(e.tds), fmt_inr(e.tds)]
                for k, e in enumerate(es, start=1)]
        b.table(cols, rows)
        b.text(LEFT, f"Total for TAN {tan}", bold=True)
        b.text(410, fmt_inr(amt), align="right", bold=True)
        b.text(480, fmt_inr(tds), align="right", bold=True)
        b.text(555, fmt_inr(tds), align="right", bold=True)
        b.nl(16)
    b.line("PART-II - Details of Tax Collected at Source: No Transactions Present")
    truth = _truth_26as(sc, groups, fy, new_act, "pdf")
    truth["planted"] = planted
    return SyntheticFile(filename, b.finish(), "form26as", truth)


# ---------------------------------------------------------------- AIS

DESC = {"192": "Salary", "194A": "Interest from deposits", "194J": "Fees for professional or technical services"}
SECURITIES_DESC = "Sale of securities and units of mutual fund"


def ais_groups(sc: Scenario, securities: list[dict] | None = None) -> tuple[list[dict], list[dict]]:
    """AIS information = every TDS entry (incl. the late one) + SFT info; one 194A entry differs from 26AS.
    `securities`: sale of securities reported by the broker (SFT-017), one row per lot ({date, amount, source})."""
    groups: OrderedDict = OrderedDict()
    planted = []
    a_entries = [e for e in sc.tds_entries if e.section == "194A"]
    bump = a_entries[0] if a_entries else None
    for e in sorted(sc.tds_entries, key=lambda e: (e.section, e.deductor.name, e.date)):
        g = groups.setdefault((f"TDS-{e.section}", e.deductor.tan), {
            "code": f"TDS-{e.section}", "desc": DESC[e.section], "source": f"{e.deductor.name.upper()} ({e.deductor.tan})",
            "tax_id": e.deductor.tan, "rows": []})
        amt = e.amount + (50000 if e is bump else 0)
        if e is bump:
            planted.append({"kind": "amount_mismatch_vs_26as", "section": "194A", "date": e.date.isoformat(),
                            "ais_amount_paise": amt, "form26as_amount_paise": e.amount})
        g["rows"].append({"date": e.date, "amount": amt, "tds": e.tds, "quarter": quarter_of(e.date)})
    for s in sc.sft:
        g = groups.setdefault((s["code"], s["source"]), {"code": s["code"], "desc": s["desc"],
                                                         "source": s["source"].upper(), "tax_id": None, "rows": []})
        g["rows"].append({"date": s["date"], "amount": s["amount"], "tds": None, "quarter": quarter_of(s["date"])})
    for s in securities or []:
        g = groups.setdefault(("SFT-017", s["source"]), {"code": "SFT-017", "desc": SECURITIES_DESC,
                                                         "source": s["source"].upper(), "tax_id": None, "rows": []})
        g["rows"].append({"date": s["date"], "amount": s["amount"], "tds": None, "quarter": quarter_of(s["date"])})
    return list(groups.values()), planted


def _ais_truth(sc, groups, fmt):
    txns, i = [], 0
    for g in groups:
        for r in g["rows"]:
            txns.append({"row_index": i, "txn_date": r["date"].isoformat(), "amount_paise": r["amount"], "direction": "cr",
                         "tax_paise": r["tds"], "section": g["code"], "tax_id": g["tax_id"]})
            i += 1
    summary = {}
    for g in groups:
        summary[g["code"]] = summary.get(g["code"], 0) + sum(r["amount"] for r in g["rows"])
    return {"doc_type": "ais", "format": fmt, "fields": {
        "pan": sc.taxpayer.pan, "assessee_name": sc.taxpayer.name, "financial_year": sc.fy, "assessment_year": sc.ay,
        **{f"summary.{k}": v for k, v in summary.items()}}, "transactions": txns}


def ais_json(sc: Scenario, filename: str, *, corrupt_summary: bool = False,
             securities: list[dict] | None = None) -> SyntheticFile:
    groups, planted = ais_groups(sc, securities)
    tds_info, sft_info, summary = [], [], OrderedDict()
    for n, g in enumerate(groups, start=1):
        rows = [{"srNo": k, "quarter": r["quarter"], "dateOfPaymentCredit": f"{r['date']:%d/%m/%Y}",
                 "amountPaidCredited": _num(r["amount"]),
                 **({"tdsDeducted": _num(r["tds"]), "tdsDeposited": _num(r["tds"])} if r["tds"] is not None else {}),
                 "status": "Active"} for k, r in enumerate(g["rows"], start=1)]
        item = {"srNo": n, "informationCode": g["code"], "informationDescription": g["desc"],
                "informationSource": g["source"], "count": len(rows), "amount": _num(sum(r["amount"] for r in g["rows"])),
                "status": "Active", "details": rows}
        (tds_info if g["code"].startswith("TDS") else sft_info).append(item)
        s = summary.setdefault(g["code"], {"informationCode": g["code"], "description": g["desc"], "count": 0, "amount": 0})
        s["count"] += len(rows)
        s["amount"] += sum(r["amount"] for r in g["rows"])
    summ = [{**s, "amount": _num(s["amount"] + (100000 if corrupt_summary and i == 0 else 0))}
            for i, s in enumerate(summary.values())]
    doc = {"_watermark": WATERMARK, "documentType": "Annual Information Statement (AIS)", "pan": sc.taxpayer.pan,
           "name": sc.taxpayer.name, "financialYear": sc.fy, "assessmentYear": sc.ay, "generatedOn": f"{int(sc.fy[:4]) + 1}-06-15",
           "tdsTcsInformation": tds_info, "sftInformation": sft_info, "summary": summ}
    truth = _ais_truth(sc, groups, "json")
    truth["planted"] = planted
    return SyntheticFile(filename, json.dumps(doc, indent=1, ensure_ascii=False).encode("utf-8"), "ais", truth)


def ais_csv(sc: Scenario, filename: str) -> SyntheticFile:
    groups, planted = ais_groups(sc)
    rows = [[WATERMARK], ["Annual Information Statement (AIS)"], ["PAN", sc.taxpayer.pan], ["Name", sc.taxpayer.name],
            ["Financial Year", sc.fy], ["Assessment Year", sc.ay], [],
            ["Information Code", "Information Description", "Information Source", "Quarter", "Date of Payment/Credit",
             "Amount Paid/Credited", "TDS Deducted", "TDS Deposited", "Status"]]
    summary = OrderedDict()
    for g in groups:
        for r in g["rows"]:
            rows.append([g["code"], g["desc"], g["source"], r["quarter"], f"{r['date']:%d/%m/%Y}", fmt_plain(r["amount"]),
                         fmt_plain(r["tds"]) if r["tds"] is not None else "", fmt_plain(r["tds"]) if r["tds"] is not None else "",
                         "Active"])
        s = summary.setdefault(g["code"], [g["code"], g["desc"], 0, 0])
        s[2] += len(g["rows"])
        s[3] += sum(r["amount"] for r in g["rows"])
    rows += [[], ["SUMMARY"], ["Information Code", "Information Description", "Count", "Amount"]]
    rows += [[c, d, str(n), fmt_plain(a)] for c, d, n, a in summary.values()]
    truth = _ais_truth(sc, groups, "csv")
    truth["planted"] = planted
    return SyntheticFile(filename, csv_bytes(rows), "ais", truth)


def ais_summary_pdf(sc: Scenario, filename: str) -> SyntheticFile:
    groups, _ = ais_groups(sc)
    b = PdfBuilder(title="AIS Summary", author="Income Tax Department (synthetic)")
    b.new_page()
    b.heading("Annual Information Statement (AIS) - Summary")
    b.kv([("PAN", sc.taxpayer.pan), ("Name", sc.taxpayer.name), ("Financial Year", sc.fy),
          ("Assessment Year", sc.ay)])
    b.nl(4)
    cols = [ColSpec("Sr", LEFT, 55), ColSpec("Information Code", 60, 140), ColSpec("Information Description", 145, 300, wrap=True),
            ColSpec("Information Source", 305, 440, wrap=True), ColSpec("Count", 445, 470, "right"),
            ColSpec("Amount", 480, 555, "right")]
    rows = [[str(n), g["code"], g["desc"], g["source"], str(len(g["rows"])), fmt_inr(sum(r["amount"] for r in g["rows"]))]
            for n, g in enumerate(groups, start=1)]
    b.table(cols, rows)
    truth = _ais_truth(sc, groups, "pdf")
    truth["transactions"] = []
    truth["summary_rows"] = [{"code": g["code"], "source": g["source"], "count": len(g["rows"]),
                              "amount_paise": sum(r["amount"] for r in g["rows"])} for g in groups]
    return SyntheticFile(filename, b.finish(), "ais", truth)


# ---------------------------------------------------------------- TIS

TIS_CATEGORY = {"TDS-192": "Salary", "TDS-194A": "Interest from deposit", "TDS-194J": "Receipts for professional services",
                "SFT-016(SB)": "Interest from savings bank", "SFT-015": "Dividend", "SFT-017": SECURITIES_DESC}


def tis_rows(sc: Scenario, securities: list[dict] | None = None) -> list[dict]:
    groups, _ = ais_groups(sc, securities)
    cats: OrderedDict = OrderedDict()
    for g in groups:
        c = cats.setdefault(TIS_CATEGORY[g["code"]], {"category": TIS_CATEGORY[g["code"]], "processed": 0})
        c["processed"] += sum(r["amount"] for r in g["rows"])
    out = list(cats.values())
    for c in out:
        c["accepted"] = c["processed"]
        c["derived"] = c["processed"]
    sb = next((c for c in out if c["category"] == "Interest from savings bank"), None)
    if sb:  # taxpayer feedback modified one value
        sb["accepted"] = sb["derived"] = sb["processed"] - 50000
    return out


def _tis_truth(sc, rows, fmt):
    return {"doc_type": "tis", "format": fmt, "fields": {"pan": sc.taxpayer.pan, "assessee_name": sc.taxpayer.name,
                                                          "financial_year": sc.fy, "assessment_year": sc.ay},
            "transactions": [{"row_index": i, "txn_date": None, "amount_paise": r["derived"], "direction": "cr",
                              "description": r["category"], "processed_paise": r["processed"]} for i, r in enumerate(rows)],
            "planted": [{"kind": "derived_differs_from_processed", "category": "Interest from savings bank"}]}


def tis_pdf(sc: Scenario, filename: str) -> SyntheticFile:
    rows = tis_rows(sc)
    b = PdfBuilder(title="TIS", author="Income Tax Department (synthetic)")
    b.new_page()
    b.heading("Taxpayer Information Summary (TIS)")
    b.kv([("PAN", sc.taxpayer.pan), ("Name", sc.taxpayer.name), ("Financial Year", sc.fy), ("Assessment Year", sc.ay)])
    b.nl(4)
    cols = [ColSpec("Sr No", LEFT, 70), ColSpec("Information Category", 75, 300), ColSpec("Processed Value", 310, 400, "right"),
            ColSpec("Accepted Value", 410, 480, "right"), ColSpec("Derived Value", 485, 555, "right")]
    b.table(cols, [[str(i), r["category"], fmt_inr(r["processed"]), fmt_inr(r["accepted"]), fmt_inr(r["derived"])]
                   for i, r in enumerate(rows, start=1)])
    return SyntheticFile(filename, b.finish(), "tis", _tis_truth(sc, rows, "pdf"))


def tis_csv(sc: Scenario, filename: str, *, securities: list[dict] | None = None) -> SyntheticFile:
    rows = tis_rows(sc, securities)
    out = [[WATERMARK], ["Taxpayer Information Summary (TIS)"], ["PAN", sc.taxpayer.pan], ["Name", sc.taxpayer.name],
           ["Financial Year", sc.fy], ["Assessment Year", sc.ay], [],
           ["Sr No", "Information Category", "Processed Value", "Accepted Value", "Derived Value"]]
    out += [[str(i), r["category"], fmt_plain(r["processed"]), fmt_plain(r["accepted"]), fmt_plain(r["derived"])]
            for i, r in enumerate(rows, start=1)]
    return SyntheticFile(filename, csv_bytes(out), "tis", _tis_truth(sc, rows, "csv"))
