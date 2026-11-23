"""Pack composition. Each pack_<name>(seed, fy) returns a list of SyntheticFile."""
import copy
import random
from datetime import timedelta

from taxai.synthetic import docs_bank as bank
from taxai.synthetic import docs_gst as gst
from taxai.synthetic import docs_misc as misc
from taxai.synthetic import docs_tax as tax
from taxai.synthetic.pdf import incremental_update
from taxai.synthetic.scenario import build, next_fy, prev_fy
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
