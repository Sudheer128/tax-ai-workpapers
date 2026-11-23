"""One coherent fictional taxpayer-year: persona, bank activity, salary, TDS, AIS, GST purchases.

Everything is drawn from a single `random.Random(f"{seed}:{fy}")`, so a seed + FY always yields the same data.
Money is integer paise throughout.
"""
import random
from dataclasses import dataclass, field
from datetime import date, timedelta

from taxai.synthetic import ids

MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]


def fy_dates(fy: str) -> tuple[date, date]:
    y = int(fy[:4])
    return date(y, 4, 1), date(y + 1, 3, 31)


def ay_of(fy: str) -> str:
    y = int(fy[:4]) + 1
    return f"{y}-{(y + 1) % 100:02d}"


def prev_fy(fy: str) -> str:
    y = int(fy[:4]) - 1
    return f"{y}-{(y + 1) % 100:02d}"


def next_fy(fy: str) -> str:
    y = int(fy[:4]) + 1
    return f"{y}-{(y + 1) % 100:02d}"


def tax_law(fy: str) -> str:
    return "ITA2025" if int(fy[:4]) >= 2026 else "ITA1961"


def month_iter(fy: str):
    start, _ = fy_dates(fy)
    y, m = start.year, start.month
    for _ in range(12):
        yield y, m
        m += 1
        if m == 13:
            y, m = y + 1, 1


def month_end(y: int, m: int) -> date:
    nxt = date(y + (m == 12), m % 12 + 1, 1)
    return nxt - timedelta(days=1)


def rupees(rng: random.Random, lo: int, hi: int, paise: bool = True) -> int:
    v = rng.randint(lo, hi) * 100
    return v + (rng.choice([0, 0, 50, rng.randint(1, 99)]) if paise else 0)


@dataclass
class Party:
    name: str
    pan: str | None = None
    tan: str | None = None
    gstin: str | None = None
    city: str = ""
    state: str = "27"
    extra: dict = field(default_factory=dict)


@dataclass
class BankTxn:
    date: date
    narration: str
    ref: str
    amount: int
    direction: str  # dr (withdrawal) | cr (deposit)
    category: str
    counterparty: str = ""
    value_date: date | None = None
    balance: int = 0
    tds: int = 0  # for receipts net of TDS (194J / 194A)


@dataclass
class Account:
    bank_code: str
    bank_name: str
    number: str
    ifsc: str
    branch: str
    kind: str  # Savings | Current
    opening: int
    txns: list[BankTxn] = field(default_factory=list)

    @property
    def masked(self) -> str:
        return ids.mask(self.number)

    @property
    def closing(self) -> int:
        return self.txns[-1].balance if self.txns else self.opening

    def recompute(self):
        bal, low = self.opening, self.opening
        for t in self.txns:
            bal += t.amount if t.direction == "cr" else -t.amount
            low = min(low, bal)
        if low < 0:  # keep the fictional account solvent
            self.opening += -low + 10000000
        bal = self.opening
        for t in self.txns:
            bal += t.amount if t.direction == "cr" else -t.amount
            t.balance = bal


@dataclass
class TdsEntry:
    deductor: Party
    section: str
    date: date
    amount: int  # amount paid / credited
    tds: int
    booking_date: date | None = None


@dataclass
class Invoice:
    supplier: Party
    number: str
    date: date
    taxable: int
    rate: int  # GST % (e.g. 18)
    igst: int
    cgst: int
    sgst: int
    cess: int = 0
    items: list[tuple[str, str, int, int]] = field(default_factory=list)  # desc, hsn, qty, rate_paise

    @property
    def tax(self) -> int:
        return self.igst + self.cgst + self.sgst + self.cess

    @property
    def total(self) -> int:
        return self.taxable + self.tax


@dataclass
class Scenario:
    seed: int
    fy: str
    rng: random.Random
    taxpayer: Party
    business: Party
    employer: Party
    landlord: Party
    customers: list[Party]
    suppliers: list[Party]
    tds_client: Party
    savings: Account
    current: Account
    monthly_gross: int
    monthly_tds: int
    rent: int
    salary_parts: dict
    tds_entries: list[TdsEntry] = field(default_factory=list)
    invoices: list[Invoice] = field(default_factory=list)
    sft: list[dict] = field(default_factory=list)  # SFT / other AIS information (savings interest, dividend)

    @property
    def ay(self) -> str:
        return ay_of(self.fy)

    @property
    def tax_law(self) -> str:
        return tax_law(self.fy)


def build(seed: int = 1, fy: str = "2025-26") -> Scenario:
    # Persona is per seed (stable across years, so prior/next-year documents belong to the same taxpayer);
    # activity is per seed + FY.
    rng = random.Random(f"taxai-synthetic-persona:{seed}")
    name, surname = ids.person(rng)
    city, state = rng.choice(ids.CITIES)
    tp_pan = ids.pan(rng, "P", surname)
    taxpayer = Party(name, pan=tp_pan, city=city, state=state)
    used: set = set()
    business = Party(f"{surname} Trading Co", pan=tp_pan, gstin=ids.gstin(state, tp_pan, 1), city=city, state=state)
    emp_name = ids.company(rng, used)
    emp_pan = ids.pan(rng, "C", emp_name)
    employer = Party(emp_name, pan=emp_pan, tan=ids.tan(rng, city[:3]), city=city, state=state)
    ll_name, ll_sur = ids.person(rng)
    while ll_name == name:
        ll_name, ll_sur = ids.person(rng)
    landlord = Party(ll_name, pan=ids.pan(rng, "P", ll_sur), city=city, state=state)
    customers = []
    for _ in range(4):
        n = ids.company(rng, used)
        cst_city, cst_state = rng.choice(ids.CITIES)
        p = ids.pan(rng, "C", n)
        customers.append(Party(n, pan=p, tan=ids.tan(rng, cst_city[:3]), gstin=ids.gstin(cst_state, p),
                               city=cst_city, state=cst_state))
    tds_client = customers[0]
    suppliers = []
    for i in range(6):
        n = ids.company(rng, used)
        s_city, s_state = (city, state) if i < 3 else rng.choice([c for c in ids.CITIES if c[1] != state])
        p = ids.pan(rng, rng.choice("CF"), n)
        suppliers.append(Party(n, pan=p, gstin=ids.gstin(s_state, p, rng.randint(1, 3)), city=s_city, state=s_state))

    sdb, ksb = ids.BANKS["SDB"], ids.BANKS["KSB"]
    savings = Account("SDB", sdb["name"], ids.account_no(rng, 12), f"{sdb['ifsc_prefix']}0{rng.randint(100000, 999999)}",
                      f"{city} Main", "Savings", rupees(rng, 150000, 400000))
    current = Account("KSB", ksb["name"], ids.account_no(rng, 14), f"{ksb['ifsc_prefix']}0{rng.randint(100000, 999999)}",
                      f"{city} Camp", "Current", rupees(rng, 300000, 700000))

    monthly_gross = rng.randint(90, 160) * 1000 * 100
    basic = monthly_gross * 50 // 100
    hra = monthly_gross * 20 // 100
    pf = basic * 12 // 100
    pt = 20000
    monthly_tds = (monthly_gross // 100 * 9 // 100) * 100  # whole rupees
    salary_parts = {"basic": basic, "hra": hra, "special": monthly_gross - basic - hra, "pf": pf, "pt": pt}
    rent = rng.randint(18, 40) * 1000 * 100

    rng = random.Random(f"taxai-synthetic-activity:{seed}:{fy}")
    sc = Scenario(seed, fy, rng, taxpayer, business, employer, landlord, customers, suppliers, tds_client,
                  savings, current, monthly_gross, monthly_tds, rent, salary_parts)
    _savings_activity(sc)
    _current_activity(sc)
    _purchases(sc)
    return sc


def _net_salary(sc: Scenario) -> int:
    p = sc.salary_parts
    return sc.monthly_gross - p["pf"] - p["pt"] - sc.monthly_tds


def _savings_activity(sc: Scenario):
    rng, acct = sc.rng, sc.savings
    txns: list[BankTxn] = []
    fd_interest_q = rupees(rng, 9000, 16000, paise=False)
    bank_party = Party(acct.bank_name, pan=ids.pan(rng, "C", "S"), tan=ids.tan(rng, "PNE"))
    for i, (y, m) in enumerate(month_iter(sc.fy)):
        mon = f"{MONTHS[m - 1].upper()}{y % 100:02d}"
        sal_day = month_end(y, m) - timedelta(days=rng.randint(0, 2))
        u = ids.utr(rng, "KSYNN")
        txns.append(BankTxn(sal_day, f"NEFT CR-{u}-{sc.employer.name.upper()}-SALARY {mon}", u, _net_salary(sc), "cr",
                            "salary", sc.employer.name))
        sc.tds_entries.append(TdsEntry(sc.employer, "192", sal_day, sc.monthly_gross, sc.monthly_tds,
                                       sal_day + timedelta(days=rng.randint(10, 20))))
        rrn = str(rng.randint(10 ** 11, 10 ** 12 - 1))
        txns.append(BankTxn(date(y, m, 5), f"IMPS/P2A/{rrn}/{sc.landlord.name.upper()}/RENT {mon}", rrn, sc.rent, "dr",
                            "rent", sc.landlord.name))
        for _ in range(rng.randint(2, 3)):
            mer = rng.choice(ids.MERCHANTS)
            rrn = str(rng.randint(10 ** 11, 10 ** 12 - 1))
            d = date(y, m, rng.randint(1, 27))
            vpa = mer.split()[0].lower() + "@oksynth"
            txns.append(BankTxn(d, f"UPI/{rrn}/{mer}/{vpa}/Payment from Phone", rrn, rupees(rng, 150, 6500), "dr",
                                "upi", mer))
        if rng.random() < 0.6:
            d = date(y, m, rng.randint(8, 25))
            atm = f"SDCB{rng.randint(1000, 9999)}"
            txns.append(BankTxn(d, f"ATM WDL/{atm}/{sc.taxpayer.city.upper()}", atm, rng.choice([2000, 5000, 10000]) * 100,
                                "dr", "atm"))
        if m in (6, 9, 12, 3):
            d = month_end(y, m)
            tds = fd_interest_q // 10
            ref = f"FD{rng.randint(100000, 999999)}"
            txns.append(BankTxn(d, f"FD INT CR {ref} NET OF TDS", ref, fd_interest_q - tds, "cr", "fd_interest",
                                acct.bank_name, tds=tds))
            sc.tds_entries.append(TdsEntry(bank_party, "194A", d, fd_interest_q, tds, d + timedelta(days=15)))
            sb_int = rupees(rng, 600, 2400)
            txns.append(BankTxn(d, f"SB INT PAID {date(y, m, 1):%d-%m-%Y} TO {d:%d-%m-%Y}", "", sb_int, "cr",
                                "sb_interest", acct.bank_name))
            sc.sft.append({"code": "SFT-016(SB)", "desc": "Interest income (savings bank)", "source": acct.bank_name,
                           "date": d, "amount": sb_int})
        if m == 9:
            div = rupees(rng, 1500, 9000)
            co = ids.company(rng)
            txns.append(BankTxn(date(y, m, 18), f"ACH CR DIVIDEND {co.upper()}", f"DIV{rng.randint(1000, 9999)}", div, "cr",
                                "dividend", co))
            sc.sft.append({"code": "SFT-015", "desc": "Dividend", "source": co, "date": date(y, m, 18), "amount": div})
    txns.sort(key=lambda t: (t.date, t.direction != "cr", t.ref))
    for t in txns:
        t.value_date = t.date
    acct.txns = txns
    acct.recompute()
    sc.tds_entries.sort(key=lambda e: (e.deductor.name, e.date))


def _current_activity(sc: Scenario):
    rng, acct = sc.rng, sc.current
    txns: list[BankTxn] = []
    inv_no = 100
    chq = rng.randint(100100, 100900)
    for (y, m) in month_iter(sc.fy):
        for _ in range(rng.randint(2, 3)):
            c = rng.choice(sc.customers)
            inv_no += 1
            gross = rupees(rng, 25000, 180000, paise=False)
            d = date(y, m, rng.randint(1, 26))
            u = ids.utr(rng, "SDCBR")
            tds = gross // 10 if c is sc.tds_client else 0
            txns.append(BankTxn(d, f"NEFT CR/{u}/{c.name.upper()}/INV {inv_no}", u, gross - tds, "cr", "customer",
                                c.name, tds=tds))
            if tds:
                sc.tds_entries.append(TdsEntry(c, "194J", d, gross, tds, d + timedelta(days=rng.randint(20, 40))))
        for _ in range(rng.randint(1, 2)):
            s = rng.choice(sc.suppliers)
            d = date(y, m, rng.randint(3, 27))
            u = ids.utr(rng, "KSYNR")
            txns.append(BankTxn(d, f"RTGS DR/{u}/{s.name.upper()}/PURCHASE", u, rupees(rng, 20000, 120000), "dr",
                                "supplier", s.name))
        if rng.random() < 0.5:
            chq += 1
            d = date(y, m, rng.randint(5, 25))
            payee = rng.choice(sc.suppliers).name
            txns.append(BankTxn(d, f"CHQ PAID-{chq}-{payee.upper()}", str(chq), rupees(rng, 5000, 40000), "dr", "cheque", payee))
        d = date(y, m, rng.randint(18, 20))
        cpin = f"{y % 100:02d}{m:02d}{sc.business.state}{rng.randint(10 ** 9, 10 ** 10 - 1)}"
        txns.append(BankTxn(d, f"GST PMT CPIN {cpin}", cpin, rupees(rng, 4000, 30000, paise=False), "dr", "gst", "GSTN"))
        if m in (6, 9, 12, 3):
            txns.append(BankTxn(month_end(y, m), "SMS ALERT CHGS INCL GST", "", rng.choice([1770, 2950, 3540]), "dr",
                                "charges", acct.bank_name))
        if m in (10,):
            txns.append(BankTxn(date(y, m, 12), f"TRF TO SB {sc.savings.masked} OWN ACCOUNT", "", 5000000, "dr",
                                "transfer", sc.taxpayer.name))
    txns.sort(key=lambda t: (t.date, t.direction != "cr", t.ref))
    for t in txns:
        t.value_date = t.date
    acct.txns = txns
    acct.recompute()
    sc._inv_no = inv_no


def _purchases(sc: Scenario):
    rng = sc.rng
    _, end = fy_dates(sc.fy)
    y = end.year
    for mon in (2, 3):
        for k in range(8 if mon == 3 else 4):
            s = rng.choice(sc.suppliers)
            d = date(y, mon, rng.randint(1, 26 if mon == 3 else 27))
            items = []
            for _ in range(rng.randint(1, 3)):
                qty = rng.randint(1, 20)
                rate = rupees(rng, 300, 9000, paise=False)
                items.append((rng.choice(["Corrugated boxes", "Steel fasteners", "LED panels", "Cotton yarn",
                                          "Printer cartridges", "PVC pipes", "Packing tape", "Office chairs"]),
                              rng.choice(["4819", "7318", "9405", "5205", "8443", "3917", "3919", "9401"]), qty, rate))
            taxable = sum(q * r for _, _, q, r in items)
            rate = 18
            tax = taxable * rate // 100
            if s.state == sc.business.state:
                cg = tax // 2
                inv = Invoice(s, "", d, taxable, rate, 0, cg, tax - cg, 0, items)
            else:
                inv = Invoice(s, "", d, taxable, rate, tax, 0, 0, 0, items)
            inv.number = f"{s.name.split()[0][:3].upper()}/{sc.fy[2:4]}-{sc.fy[5:7]}/{rng.randint(10, 999):04d}"
            sc.invoices.append(inv)
    sc.invoices.sort(key=lambda i: (i.date, i.number))
