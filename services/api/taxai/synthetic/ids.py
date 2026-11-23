"""Valid-format but fictitious Indian identifiers and names. Nothing here refers to a real person or bank."""
import random
import string

_ALNUM = string.digits + string.ascii_uppercase

FIRST = ["Aarav", "Vihaan", "Ishaan", "Kabir", "Reyansh", "Anaya", "Diya", "Myra", "Saanvi", "Kiara", "Advait",
         "Tanvi", "Nikhil", "Meera", "Rohan", "Pallavi", "Siddharth", "Lavanya", "Omkar", "Gauri"]
LAST = ["Deshpande", "Iyer", "Kulkarni", "Banerjee", "Rao", "Menon", "Chauhan", "Patil", "Joshi", "Nair",
        "Bhatt", "Saxena", "Gokhale", "Pillai", "Trivedi", "Khanna", "Dutta", "Hegde"]
CO_A = ["Nilgiri", "Tapti", "Aravali", "Ganga", "Godavari", "Shivalik", "Narmada", "Konkan", "Vindhya"]
CO_B = ["Softworks", "Engineering Works", "Trading Co", "Packaging", "Agro Foods", "Logistics", "Textiles",
        "Electricals", "Infotech", "Hardware Stores"]
CO_C = ["Pvt Ltd", "LLP", "Pvt Ltd", "& Sons", "Enterprises", "Pvt Ltd"]
CITIES = [("Pune", "27"), ("Mumbai", "27"), ("Nashik", "27"), ("Bengaluru", "29"), ("Chennai", "33"),
          ("Ahmedabad", "24"), ("Hyderabad", "36"), ("Jaipur", "08"), ("Indore", "23"), ("Kochi", "32")]
MERCHANTS = ["FRESHMART GROCERS", "CITY MEDICALS", "QUICKFUEL STATION", "BOOKNOOK STORES", "METRO MOBILE RECHARGE",
             "GREENLEAF CAFE", "HOMEWARE BAZAAR", "SPARKLE LAUNDRY"]

# Fictional banks (made-up names, no real logos). Layout A / B renderers are keyed on these codes.
BANKS = {
    "KSB": {"name": "Kaveri Synthetic Bank Ltd", "ifsc_prefix": "KSYN", "layout": "A"},
    "SDB": {"name": "Sahyadri Demo Co-operative Bank", "ifsc_prefix": "SDCB", "layout": "B"},
}


def pan(rng: random.Random, kind: str = "P", surname: str | None = None) -> str:
    """5 letters (4th = holder type: P person, C company, F firm, T trust...; 5th = surname/name initial),
    4 digits, check letter."""
    first3 = "".join(rng.choice(string.ascii_uppercase) for _ in range(3))
    fifth = (surname or rng.choice(string.ascii_uppercase))[0].upper()
    return f"{first3}{kind}{fifth}{rng.randint(1000, 9999)}{rng.choice(string.ascii_uppercase)}"


def tan(rng: random.Random, city: str = "PNE") -> str:
    """4 letters (city code + deductor initial), 5 digits, letter."""
    return f"{city[:3].upper()}{rng.choice(string.ascii_uppercase)}{rng.randint(10000, 99999)}{rng.choice(string.ascii_uppercase)}"


def gstin_checksum(first14: str) -> str:
    total = 0
    for i, ch in enumerate(first14):
        p = _ALNUM.index(ch) * (1 if i % 2 == 0 else 2)
        total += p // 36 + p % 36
    return _ALNUM[(36 - total % 36) % 36]


def gstin(state: str, pan_: str, entity: int = 1) -> str:
    base = f"{state}{pan_}{_ALNUM[entity]}Z"
    return base + gstin_checksum(base)


def valid_gstin(g: str) -> bool:
    import re
    return bool(re.fullmatch(r"\d{2}[A-Z]{5}\d{4}[A-Z][1-9A-Z]Z[0-9A-Z]", g)) and gstin_checksum(g[:14]) == g[14]


def isin(rng: random.Random) -> str:
    """INE + 9 chars + Luhn check digit over the letter-expanded string."""
    body = "INE" + "".join(rng.choice(string.ascii_uppercase + string.digits) for _ in range(5)) + \
        f"{rng.randint(1, 99):02d}" + "0"
    digits = "".join(str(int(c, 36)) for c in body)
    total = 0
    for i, d in enumerate(reversed(digits)):
        n = int(d) * (2 if i % 2 == 0 else 1)
        total += n // 10 + n % 10
    return body + str((10 - total % 10) % 10)


def account_no(rng: random.Random, n: int = 14) -> str:
    return str(rng.randint(1, 9)) + "".join(str(rng.randint(0, 9)) for _ in range(n - 1))


def mask(acct: str) -> str:
    return "X" * (len(acct) - 4) + acct[-4:]


def utr(rng: random.Random, prefix: str) -> str:
    return prefix + "".join(str(rng.randint(0, 9)) for _ in range(12))


def person(rng: random.Random) -> tuple[str, str]:
    first, last = rng.choice(FIRST), rng.choice(LAST)
    return f"{first} {last}", last


def company(rng: random.Random, used: set | None = None) -> str:
    for _ in range(50):
        n = f"{rng.choice(CO_A)} {rng.choice(CO_B)} {rng.choice(CO_C)}"
        if used is None or n not in used:
            if used is not None:
                used.add(n)
            return n
    return n
