"""Pack composition. Each pack_<name>(seed, fy) returns a list of SyntheticFile."""
import copy
import random
from datetime import timedelta

from taxai.synthetic import docs_bank as bank
from taxai.synthetic import docs_gst as gst
from taxai.synthetic import docs_misc as misc
from taxai.synthetic import docs_tax as tax
from taxai.synthetic.pdf import incremental_update
from taxai.synthetic.scenario import build, month_iter, next_fy, prev_fy
from taxai.synthetic.types import SyntheticFile


def _fyt(fy: str) -> str:
    return f"FY{fy}"


def _dup(f: SyntheticFile, filename: str) -> SyntheticFile:
    t = copy.deepcopy(f.truth)
    t["duplicate_of"] = f.filename
    return SyntheticFile(filename, f.data, f.doc_type, t)


def _revised(sc, filename_orig: str, filename: str) -> SyntheticFile:
    acct, row = bank.revised_account(sc.current, random.Random(f"rev:{sc.seed}:{sc.fy}"))
    sc2 = copy.copy(sc)
    sc2.current = acct
    f = bank.bank_pdf_a(sc2, acct, filename, revised=True)
    f.truth["version_of"] = filename_orig
    f.truth["changed_rows"] = [row]
    return f


def pack_demo(seed: int, fy: str) -> list[SyntheticFile]:
    sc = build(seed, fy)
    g = gst.GstSet(sc)
    return [
        tax.form16_pdf(sc, f"Form16_{sc.employer.name.split()[0]}_{_fyt(fy)}.pdf"),
        bank.bank_pdf_b(sc, sc.savings, f"SDB_savings_statement_{_fyt(fy)}.pdf"),
        bank.bank_pdf_a(sc, sc.current, f"KSB_current_statement_{_fyt(fy)}.pdf"),
        bank.ledger_csv(sc, sc.current, f"Books_bank_ledger_{_fyt(fy)}.csv"),
        tax.ais_json(sc, f"AIS_{sc.taxpayer.pan}_{_fyt(fy)}.json"),
        tax.form26as_txt(sc, f"Form26AS_{sc.taxpayer.pan}_{_fyt(fy)}.txt"),
        misc.rent_receipt_pdf(sc, f"Rent_receipt_{_fyt(fy)}.pdf"),
        misc.salary_slip_pdf(sc, f"Salary_slip_{sc.fy[:2]}{fy[5:7]}_03.pdf"),
        gst.invoice_pdf(sc, g.in_2b[0], f"Invoice_{g.in_2b[0].number.replace('/', '-')}.pdf"),
    ]


def pack_bank_vs_books(seed: int, fy: str) -> list[SyntheticFile]:
    sc = build(seed, fy)
    a = bank.bank_pdf_a(sc, sc.current, f"KSB_current_statement_{_fyt(fy)}.pdf")
    return [
        a,
        bank.bank_csv(sc, sc.current, f"KSB_current_export_{_fyt(fy)}.csv"),
        bank.bank_xlsx(sc, sc.current, f"KSB_current_export_{_fyt(fy)}.xlsx"),
        bank.bank_pdf_b(sc, sc.savings, f"SDB_savings_statement_{_fyt(fy)}.pdf"),
        bank.ledger_csv(sc, sc.current, f"Books_bank_ledger_{_fyt(fy)}.csv"),
        bank.ledger_xlsx(sc, sc.current, f"Books_bank_ledger_{_fyt(fy)}.xlsx"),
        bank.ledger_pdf(sc, sc.current, f"Books_bank_ledger_{_fyt(fy)}.pdf"),
        _dup(a, f"KSB_current_statement_{_fyt(fy)} (1).pdf"),
        _revised(sc, a.filename, f"KSB_current_statement_{_fyt(fy)}_REVISED.pdf"),
    ]


def pack_ais_26as(seed: int, fy: str) -> list[SyntheticFile]:
    sc = build(seed, fy)
    prev = build(seed, prev_fy(fy))
    wrong = tax.form26as_txt(prev, f"Form26AS_{sc.taxpayer.pan}_{_fyt(prev.fy)}.txt")
    wrong.truth["wrong_year"] = True
    wrong.truth["expected_fy"] = fy
    return [
        tax.ais_json(sc, f"AIS_{sc.taxpayer.pan}_{_fyt(fy)}.json"),
        tax.ais_csv(sc, f"AIS_{sc.taxpayer.pan}_{_fyt(fy)}.csv"),
        tax.ais_summary_pdf(sc, f"AIS_summary_{sc.taxpayer.pan}_{_fyt(fy)}.pdf"),
        tax.tis_pdf(sc, f"TIS_{sc.taxpayer.pan}_{_fyt(fy)}.pdf"),
        tax.tis_csv(sc, f"TIS_{sc.taxpayer.pan}_{_fyt(fy)}.csv"),
        tax.form26as_txt(sc, f"Form26AS_{sc.taxpayer.pan}_{_fyt(fy)}.txt"),
        tax.form26as_pdf(sc, f"Form26AS_{sc.taxpayer.pan}_{_fyt(fy)}.pdf"),
        wrong,
        tax.form16_pdf(sc, f"Form16_{_fyt(fy)}.pdf"),
    ]


def pack_gst(seed: int, fy: str) -> list[SyntheticFile]:
    sc = build(seed, fy)
    g = gst.GstSet(sc)
    picks = [i for i in [g.taxable_mm, g.in_2b[0], g.extra_2b[0]] if i is not None]
    seen, invs = set(), []
    for i in picks:
        if id(i) not in seen:
            seen.add(id(i))
            invs.append(gst.invoice_pdf(sc, i, f"Invoice_{i.number.replace('/', '-')}.pdf"))
    return [
        gst.gstr2b_json(sc, f"GSTR2B_{sc.business.gstin}_{g.period}.json"),
        gst.gstr2b_xlsx(sc, f"GSTR2B_{sc.business.gstin}_{g.period}.xlsx"),
        gst.purchase_register_xlsx(sc, f"Purchase_register_{g.period}.xlsx"),
        *invs,
    ]


def pack_income(seed: int, fy: str) -> list[SyntheticFile]:
    """Income documents for the cross-document reconciliations, each with planted differences listed in
    truth['recon_labels'] ({recon_kind, kind, ...}) of the document that carries them:
    form16_vs_salary_slips (a month without a slip; a slip whose TDS is not in Form 16 / 26AS), ais_vs_26as (the
    194A amount and the late 194J entry already planted in AIS / 26AS), tis_vs_ais (TIS savings interest changed by
    feedback), ais_interest_vs_bank (the 194A amount again, as interest net of TDS), capital_gains_vs_ais (one lot's
    sale value differs in AIS) and rent_vs_hra (informational: rent paid vs HRA received)."""
    sc = build(seed, fy)
    rng = random.Random(f"income:{seed}:{fy}")
    t = _fyt(fy)
    months = list(month_iter(fy))
    skip_q, bump_q = rng.sample(range(4), 2)
    skip, bump = months[skip_q * 3 + rng.randrange(3)], months[bump_q * 3 + rng.randrange(3)]
    extra_tds = 100000
    slips = [misc.salary_slip_pdf(sc, f"Salary_slip_{y}_{m:02d}.pdf", month=(y, m),
                                  tds=sc.monthly_tds + (extra_tds if (y, m) == bump else 0))
             for y, m in months if (y, m) != skip]
    form16 = tax.form16_pdf(sc, f"Form16_{t}.pdf")
    form16.truth["recon_labels"] = [
        {"recon_kind": "form16_vs_salary_slips", "kind": "missing_salary_slip", "period": f"{skip[0]}-{skip[1]:02d}",
         "amount_paise": sc.monthly_gross, "tax_paise": sc.monthly_tds},
        {"recon_kind": "form16_vs_salary_slips", "kind": "tds_mismatch", "period": f"{bump[0]}-{bump[1]:02d}",
         "slip_tax_paise": sc.monthly_tds + extra_tds, "form16_tax_paise": sc.monthly_tds,
         "tax_diff_paise": -extra_tds}]

    lots = misc.cg_lots(sc)
    k = rng.randrange(len(lots))
    sec = [{"date": lot["sell_date"], "amount": lot["sale"] + (250000 if i == k else 0), "source": misc.BROKER}
           for i, lot in enumerate(lots)]
    ais = tax.ais_json(sc, f"AIS_{sc.taxpayer.pan}_{t}.json", securities=sec)
    f26 = tax.form26as_txt(sc, f"Form26AS_{sc.taxpayer.pan}_{t}.txt")
    mm = next(p for p in ais.truth["planted"] if p["kind"] == "amount_mismatch_vs_26as")
    late = next(p for p in f26.truth["planted"] if p["kind"] == "missing_in_26as")
    ais.truth["recon_labels"] = [
        {"recon_kind": "ais_vs_26as", "kind": "amount_mismatch", "section": mm["section"], "date": mm["date"],
         "diff_paise": mm["ais_amount_paise"] - mm["form26as_amount_paise"]},
        {"recon_kind": "ais_vs_26as", "kind": "missing_in_26as", "section": late["section"], "date": late["date"],
         "amount_paise": late["amount_paise"], "deductor_tan": late["deductor_tan"]},
        {"recon_kind": "ais_interest_vs_bank", "kind": "interest_mismatch", "bank": sc.savings.bank_name,
         "diff_paise": mm["ais_amount_paise"] - mm["form26as_amount_paise"]},
        {"recon_kind": "capital_gains_vs_ais", "kind": "sale_value_mismatch", "isin": lots[k]["isin"],
         "broker_total_paise": sum(lot["sale"] for lot in lots), "ais_total_paise": sum(s["amount"] for s in sec),
         "diff_paise": -250000}]
    tis = tax.tis_csv(sc, f"TIS_{sc.taxpayer.pan}_{t}.csv", securities=sec)
    sb = next(r for r in tax.tis_rows(sc, sec) if r["category"] == "Interest from savings bank")
    tis.truth["recon_labels"] = [{"recon_kind": "tis_vs_ais", "kind": "tis_ais_mismatch",
                                  "category": sb["category"], "diff_paise": sb["derived"] - sb["processed"]}]
    rent = misc.rent_receipt_pdf(sc, f"Rent_receipt_{t}.pdf")
    rent_paid, hra = sc.rent * 12, sc.salary_parts["hra"] * len(slips)
    rent.truth["recon_labels"] = [{"recon_kind": "rent_vs_hra", "kind": "rent_hra_difference", "informational": True,
                                   "rent_paise": rent_paid, "hra_paise": hra, "diff_paise": rent_paid - hra}]
    return [form16, *slips, f26, ais, tis, bank.bank_pdf_b(sc, sc.savings, f"SDB_savings_statement_{t}.pdf"),
            misc.capital_gains_csv(sc, f"Capital_gains_{t}.csv"), rent]


def pack_eval(seed: int, fy: str) -> list[SyntheticFile]:
    """Gold set: every document type in every supported format (F-057 eval harness)."""
    sc = build(seed, fy)
    nxt = build(seed, next_fy(fy))
    g = gst.GstSet(sc)
    t = _fyt(fy)
    f168 = tax.form26as_txt(nxt, f"eval_form168_{_fyt(nxt.fy)}.txt")
    return [
        bank.bank_pdf_a(sc, sc.current, f"eval_bank_layoutA_{t}.pdf"),
        bank.bank_pdf_b(sc, sc.savings, f"eval_bank_layoutB_{t}.pdf"),
        bank.bank_csv(sc, sc.current, f"eval_bank_{t}.csv"),
        bank.bank_xlsx(sc, sc.savings, f"eval_bank_{t}.xlsx"),
        bank.ledger_csv(sc, sc.current, f"eval_ledger_{t}.csv"),
        bank.ledger_xlsx(sc, sc.current, f"eval_ledger_{t}.xlsx"),
        bank.ledger_pdf(sc, sc.current, f"eval_ledger_{t}.pdf"),
        tax.form16_pdf(sc, f"eval_form16_{t}.pdf"),
        tax.ais_json(sc, f"eval_ais_{t}.json"),
        tax.ais_csv(sc, f"eval_ais_{t}.csv"),
        tax.ais_summary_pdf(sc, f"eval_ais_summary_{t}.pdf"),
        tax.tis_pdf(sc, f"eval_tis_{t}.pdf"),
        tax.tis_csv(sc, f"eval_tis_{t}.csv"),
        tax.form26as_txt(sc, f"eval_form26as_{t}.txt"),
        tax.form26as_pdf(sc, f"eval_form26as_{t}.pdf"),
        f168,
        gst.gstr2b_json(sc, f"eval_gstr2b_{g.period}.json"),
        gst.gstr2b_xlsx(sc, f"eval_gstr2b_{g.period}.xlsx"),
        gst.purchase_register_xlsx(sc, f"eval_purchase_register_{g.period}.xlsx"),
        gst.invoice_pdf(sc, g.in_2b[0], "eval_invoice.pdf"),
        misc.salary_slip_pdf(sc, "eval_salary_slip.pdf"),
        misc.rent_receipt_pdf(sc, f"eval_rent_receipt_{t}.pdf"),
        misc.capital_gains_pdf(sc, f"eval_capital_gains_{t}.pdf"),
        misc.capital_gains_csv(sc, f"eval_capital_gains_{t}.csv"),
    ]


def pack_multilingual(seed: int, fy: str) -> list[SyntheticFile]:
    """Hindi (Devanagari) variants. PDFs need a Devanagari font on the machine (see pdf.devanagari_font);
    without one they fall back to English labels and say so in truth['limitation']. CSV is always Hindi."""
    sc = build(seed, fy)
    t = _fyt(fy)
    return [
        bank.bank_pdf_b(sc, sc.savings, f"hi_bank_statement_{t}.pdf", hindi=True),
        bank.bank_csv(sc, sc.savings, f"hi_bank_statement_{t}.csv", hindi=True),
        misc.rent_receipt_pdf(sc, f"hi_rent_receipt_{t}.pdf", hindi=True),
        misc.salary_slip_pdf(sc, "hi_en_salary_slip.pdf", bilingual=True),
    ]


def pack_tampered(seed: int, fy: str) -> list[SyntheticFile]:
    """Documents with planted inconsistencies (F-017 tamper hints; F-015 totals checks)."""
    sc = build(seed, fy)
    rng = random.Random(f"tamper:{seed}:{fy}")
    t = _fyt(fy)
    out = []

    # 1. broken running balance: an amount edited without fixing balances
    a1 = copy.deepcopy(sc.current)
    k = rng.randrange(5, len(a1.txns) - 5)
    a1.txns[k].amount += 100000
    sc1 = copy.copy(sc)
    sc1.current = a1
    f = bank.bank_pdf_a(sc1, a1, f"tampered_balance_{t}.pdf")
    f.truth["fields"]["closing_balance"] = sc.current.closing
    f.truth["planted"] = [{"kind": "running_balance_break", "row_index": k},
                          {"kind": "closing_balance_does_not_reconcile"}]
    out.append(f)

    # 2. edited dates: a row's date moved out of sequence
    m = rng.randrange(10, len(sc.current.txns) - 10)
    orig = sc.current.txns[m].date
    edited = orig - timedelta(days=21)
    f = bank.bank_pdf_a(sc, sc.current, f"tampered_dates_{t}.pdf", tamper={"dates": {m: edited}})
    f.truth["transactions"][m]["txn_date"] = edited.isoformat()
    f.truth["planted"] = [{"kind": "edited_date", "row_index": m, "printed_date": edited.isoformat(),
                           "original_date": orig.isoformat()}]
    out.append(f)

    # 3. inconsistent metadata + incremental update + font inconsistency on one amount
    j = rng.randrange(3, len(sc.current.txns) - 3)
    f = bank.bank_pdf_a(sc, sc.current, f"tampered_metadata_{t}.pdf", tamper={"font_rows": {j}},
                        meta={"creator": sc.current.bank_name + " e-Statement", "producer": "taxai.synthetic",
                              "created": "D:20260405100000+05'30'"})
    f.data = incremental_update(f.data, {"Title": f"{sc.current.bank_name} statement", "Author": sc.current.bank_name,
                                         "Creator": sc.current.bank_name + " e-Statement",
                                         "Producer": "QuickPDF Editor 3.2 (synthetic)",
                                         "CreationDate": "D:20260405100000+05'30'",
                                         "ModDate": "D:20260301120000+05'30'", "Subject": "SYNTHETIC SAMPLE"})
    f.truth["planted"] = [{"kind": "inconsistent_metadata", "detail": "producer changed; modDate before creationDate"},
                          {"kind": "incremental_update"}, {"kind": "font_inconsistency", "row_index": j}]
    out.append(f)

    # 4. totals that do not reconcile to rows
    f = tax.form26as_txt(sc, f"tampered_form26as_total_{t}.txt", corrupt_total=True)
    f.truth["planted"] = f.truth.get("planted", []) + [{"kind": "deductor_total_mismatch"}]
    out.append(f)
    f = tax.ais_json(sc, f"tampered_ais_summary_{t}.json", corrupt_summary=True)
    code = next(k for k in f.truth["fields"] if k.startswith("summary."))
    f.truth["fields"][code] += 100000  # truth = what the document prints
    f.truth["planted"] = f.truth.get("planted", []) + [{"kind": "summary_total_mismatch", "field": code}]
    out.append(f)
    g = gst.GstSet(sc)
    f = gst.gstr2b_json(sc, f"tampered_gstr2b_summary_{g.period}.json", corrupt_summary=True)
    f.truth["fields"]["total_igst"] += 123400
    f.truth["planted"] = [{"kind": "summary_total_mismatch", "field": "total_igst"}]
    out.append(f)
    f = gst.purchase_register_xlsx(sc, f"tampered_purchase_register_{g.period}.xlsx", corrupt_total=True)
    f.truth["fields"]["total_taxable_value"] += 100000
    f.truth["planted"] = [{"kind": "register_total_mismatch", "field": "total_taxable_value"}]
    out.append(f)
    return out
