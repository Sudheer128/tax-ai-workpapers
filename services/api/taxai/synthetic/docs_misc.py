"""Salary slip, rent receipt, capital-gains statement (PDF/CSV), incl. Hindi / bilingual variants."""
import calendar
import random
from datetime import date, timedelta

from taxai.synthetic import ids
from taxai.synthetic.pdf import LEFT, ColSpec, PdfBuilder, fmt_inr, fmt_plain
from taxai.synthetic.scenario import Scenario, fy_dates, month_end
from taxai.synthetic.types import WATERMARK, SyntheticFile, csv_bytes

MONTH_NAMES = ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October",
               "November", "December"]


def salary_slip_pdf(sc: Scenario, filename: str, *, bilingual: bool = False, month: tuple[int, int] | None = None,
                    tds: int | None = None) -> SyntheticFile:
    """Slip for `month` ((year, month); default the last month of the FY). `tds` overrides the month's TDS (a
    planted difference against Form 16 / 26AS); deductions and net pay follow it, so the slip itself adds up."""
    _, end = fy_dates(sc.fy)
    if month:
        end = date(month[0], month[1], calendar.monthrange(*month)[1])
    p = sc.salary_parts
    gross = sc.monthly_gross
    tds = sc.monthly_tds if tds is None else tds
    ded = p["pf"] + p["pt"] + tds
    b = PdfBuilder(title="Salary Slip", author=sc.employer.name, hindi=bilingual)
    bi = bilingual and b.hindi_font is not None
    L = (lambda hi, en: f"{hi} / {en}" if bi else en)
    b.new_page()
    b.heading(sc.employer.name)
    b.heading(L("वेतन पर्ची", "Salary Slip") + f" - {MONTH_NAMES[end.month - 1]} {end.year}", size=10)
    b.kv([(L("कर्मचारी का नाम", "Employee Name"), sc.taxpayer.name), (L("कर्मचारी पैन", "Employee PAN"), sc.taxpayer.pan),
          ("Employee ID", f"EMP{sc.seed:03d}{len(sc.taxpayer.name):02d}"), (L("वेतन माह", "Pay Period"), f"{MONTH_NAMES[end.month - 1]} {end.year}"),
          ("Paid Days", str(end.day))], x_value=230)
    b.nl(4)
    b.line(L("आय", "Earnings"), bold=True)
    b.kv([(L("मूल वेतन", "Basic"), fmt_inr(p["basic"])), (L("मकान किराया भत्ता", "HRA"), fmt_inr(p["hra"])),
          (L("विशेष भत्ता", "Special Allowance"), fmt_inr(p["special"])), (L("कुल आय", "Gross Earnings"), fmt_inr(gross))],
         x_value=330)
    b.line(L("कटौतियाँ", "Deductions"), bold=True)
    b.kv([(L("भविष्य निधि", "Provident Fund"), fmt_inr(p["pf"])), (L("व्यवसाय कर", "Professional Tax"), fmt_inr(p["pt"])),
          (L("आयकर (टीडीएस)", "Income Tax (TDS)"), fmt_inr(tds)), (L("कुल कटौती", "Total Deductions"), fmt_inr(ded))],
         x_value=330)
    b.nl(4)
    b.kv([(L("शुद्ध वेतन", "Net Pay"), fmt_inr(gross - ded))], x_value=330)
    truth = {"doc_type": "salary_slip", "format": "pdf", "language": "hi+en" if bi else "en", "fields": {
        "employer_name": sc.employer.name, "employee_name": sc.taxpayer.name, "employee_pan": sc.taxpayer.pan,
        "pay_period": f"{end.year}-{end.month:02d}", "basic": p["basic"], "hra": p["hra"], "special_allowance": p["special"],
        "gross_earnings": gross, "provident_fund": p["pf"], "professional_tax": p["pt"], "tds": tds,
        "total_deductions": ded, "net_pay": gross - ded},
        "transactions": [{"row_index": 0, "txn_date": end.isoformat(), "amount_paise": gross, "direction": "cr",
                          "tax_paise": tds, "section": "192", "description": f"Salary {end.year}-{end.month:02d}"}]}
    if bilingual and not bi:
        truth["limitation"] = "no Devanagari font found; rendered in English only"
    return SyntheticFile(filename, b.finish(), "salary_slip", truth)


HI_RENT = {"title": "किराया रसीद", "receipt_no": "रसीद संख्या", "date": "दिनांक", "tenant": "किरायेदार",
           "amount": "राशि", "from": "अवधि से", "to": "अवधि तक", "property": "संपत्ति", "landlord": "मकान मालिक",
           "landlord_pan": "मकान मालिक पैन", "mode": "भुगतान का तरीका"}


def rent_receipt_pdf(sc: Scenario, filename: str, *, hindi: bool = False) -> SyntheticFile:
    start, end = fy_dates(sc.fy)
    rng = random.Random(f"rent:{sc.seed}:{sc.fy}")
    no = f"RR/{sc.fy}/{rng.randint(1, 99):02d}"
    amount = sc.rent * 12
    addr = f"Flat 4, Synthetic Residency, {sc.taxpayer.city}"
    b = PdfBuilder(title="Rent Receipt", author=sc.landlord.name, hindi=hindi)
    hi = hindi and b.hindi_font is not None
    L = (lambda k, en: HI_RENT[k] if hi else en)
    b.new_page()
    b.heading(L("title", "RENT RECEIPT"))
    b.kv([(L("receipt_no", "Receipt No"), no), (L("date", "Date"), f"{end:%d/%m/%Y}"),
          (L("tenant", "Received From"), sc.taxpayer.name), (L("amount", "Amount"), f"Rs. {fmt_inr(amount)}"),
          (L("from", "Period From"), f"{start:%d/%m/%Y}"), (L("to", "Period To"), f"{end:%d/%m/%Y}"),
          (L("property", "Property Address"), addr), (L("landlord", "Landlord Name"), sc.landlord.name),
          (L("landlord_pan", "Landlord PAN"), sc.landlord.pan), (L("mode", "Mode of Payment"), "Bank transfer (IMPS)")],
         x_value=200)
    b.nl(8)
    b.line("Received with thanks towards rent for the period stated above. (synthetic, unsigned)", size=7)
    truth = {"doc_type": "rent_receipt", "format": "pdf", "language": "hi" if hi else "en", "fields": {
        "receipt_no": no, "receipt_date": end.isoformat(), "tenant_name": sc.taxpayer.name, "rent_amount": amount,
        "period_from": start.isoformat(), "period_to": end.isoformat(), "property_address": addr,
        "landlord_name": sc.landlord.name, "landlord_pan": sc.landlord.pan},
        "transactions": [{"row_index": 0, "txn_date": end.isoformat(), "amount_paise": amount, "direction": "dr",
                          "reference": no}]}
    if hindi and not hi:
        truth["limitation"] = "no Devanagari font found; rendered with English labels"
    return SyntheticFile(filename, b.finish(), "rent_receipt", truth)


SCRIPS = ["NILGIRI SOFTWORKS LTD", "TAPTI ENGINEERING LTD", "ARAVALI AGRO FOODS LTD", "KONKAN LOGISTICS LTD",
          "VINDHYA ELECTRICALS LTD", "SHIVALIK TEXTILES LTD", "NARMADA INFOTECH LTD", "GANGA HARDWARE LTD"]
BROKER = "Godavari Synthetic Securities Ltd"


def cg_lots(sc: Scenario) -> list[dict]:
    rng = random.Random(f"cg:{sc.seed}:{sc.fy}")
    start, end = fy_dates(sc.fy)
    lots = []
    for k in range(8):
        sell = start + timedelta(days=rng.randint(10, 350))
        hold = rng.choice([rng.randint(30, 300), rng.randint(400, 1500)])
        buy = sell - timedelta(days=hold)
        qty = rng.randint(5, 200)
        bp = rng.randint(100, 3000) * 100 + rng.randint(0, 99)
        sp = int(bp * rng.uniform(0.8, 1.6))
        lots.append({"scrip": SCRIPS[k], "isin": ids.isin(rng), "qty": qty, "buy_date": buy, "sell_date": sell,
                     "cost": qty * bp, "sale": qty * sp, "gain": qty * sp - qty * bp,
                     "term": "LTCG" if hold > 365 else "STCG"})
    lots.sort(key=lambda l: (l["sell_date"], l["scrip"]))
    return lots


def _cg_truth(sc, lots, fmt):
    return {"doc_type": "capital_gains", "format": fmt, "fields": {
        "broker_name": BROKER, "client_pan": sc.taxpayer.pan, "financial_year": sc.fy,
        "total_sale_value": sum(l["sale"] for l in lots), "total_cost": sum(l["cost"] for l in lots),
        "stcg_total": sum(l["gain"] for l in lots if l["term"] == "STCG"),
        "ltcg_total": sum(l["gain"] for l in lots if l["term"] == "LTCG")},
        "transactions": [{"row_index": i, "txn_date": l["sell_date"].isoformat(), "amount_paise": l["sale"], "direction": "cr",
                          "reference": l["isin"], "description": l["scrip"], "gain_paise": l["gain"], "cost_paise": l["cost"],
                          "term": l["term"]} for i, l in enumerate(lots)]}


def capital_gains_pdf(sc: Scenario, filename: str) -> SyntheticFile:
    lots = cg_lots(sc)
    b = PdfBuilder(title="Capital Gains Statement", author=BROKER)
    b.new_page()
    b.heading(BROKER.upper())
    b.heading("Capital Gains Statement (Equity - Delivery)", size=10)
    b.kv([("Client Name", sc.taxpayer.name), ("Client PAN", sc.taxpayer.pan), ("Financial Year", sc.fy)])
    b.nl(4)
    cols = [ColSpec("Scrip", LEFT, 150, wrap=True), ColSpec("ISIN", 153, 222), ColSpec("Qty", 225, 250, "right"),
            ColSpec("Buy Date", 255, 302), ColSpec("Buy Value", 305, 365, "right"), ColSpec("Sell Date", 370, 417),
            ColSpec("Sell Value", 420, 480, "right"), ColSpec("Gain/Loss", 485, 535, "right"), ColSpec("Term", 538, 562)]
    b.table(cols, [[l["scrip"], l["isin"], str(l["qty"]), f"{l['buy_date']:%d-%m-%Y}", fmt_inr(l["cost"]),
                    f"{l['sell_date']:%d-%m-%Y}", fmt_inr(l["sale"]), fmt_inr(l["gain"], brackets=True), l["term"]]
                   for l in lots], size=7)
    t = _cg_truth(sc, lots, "pdf")
    f = t["fields"]
    b.kv([("Total Sale Value", fmt_inr(f["total_sale_value"])), ("Total Cost", fmt_inr(f["total_cost"])),
          ("Short Term Capital Gain", fmt_inr(f["stcg_total"], brackets=True)),
          ("Long Term Capital Gain", fmt_inr(f["ltcg_total"], brackets=True))], x_value=250)
    return SyntheticFile(filename, b.finish(), "capital_gains", t)


def capital_gains_csv(sc: Scenario, filename: str) -> SyntheticFile:
    lots = cg_lots(sc)
    t = _cg_truth(sc, lots, "csv")
    f = t["fields"]
    rows = [[WATERMARK], ["Broker", BROKER], ["Capital Gains Statement"], ["Client PAN", sc.taxpayer.pan],
            ["Financial Year", sc.fy], [],
            ["Scrip Name", "ISIN", "Quantity", "Purchase Date", "Purchase Value", "Sale Date", "Sale Value",
             "Gain/Loss", "Term"]]
    rows += [[l["scrip"], l["isin"], str(l["qty"]), f"{l['buy_date']:%d/%m/%Y}", fmt_plain(l["cost"]),
              f"{l['sell_date']:%d/%m/%Y}", fmt_plain(l["sale"]), fmt_plain(l["gain"]), l["term"]] for l in lots]
    rows += [[], ["Total Sale Value", fmt_plain(f["total_sale_value"])], ["Total Cost", fmt_plain(f["total_cost"])],
             ["Short Term Capital Gain", fmt_plain(f["stcg_total"])], ["Long Term Capital Gain", fmt_plain(f["ltcg_total"])]]
    return SyntheticFile(filename, csv_bytes(rows), "capital_gains", t)


_ = (date, month_end)
