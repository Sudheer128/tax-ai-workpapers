"""Deterministic reconciliation engine (F-019, AI-07). Pure Python, no database, no floats.

    match(left_rows, right_rows, rules) -> MatchResult

Passes, in order (each row is used at most once):
1. exact      - same amount (and tax), same date, same keys/period/direction. Groups of identical rows pair
                only when both sides have the same count; otherwise they fall through and become ambiguous.
2. tolerance  - amount within `amount_tolerance_paise`, date within `date_window_days`. A left row matches
                only if it has exactly one candidate and that candidate has exactly one left row. Anything
                else becomes an `ambiguous_match` exception listing the candidates. Never auto-picked (T-012).
3. mismatch   - rows sharing `mismatch_keys` (e.g. cheque/UTR, GSTIN+invoice no., TAN+section) but outside
                tolerance become `amount_mismatch` / `partial_match` / `period_mismatch` / `date_mismatch`.
4. leftovers  - `missing_*` exceptions. Text similarity (rapidfuzz) only ranks suggested candidates here and
                in ambiguous lists; it never creates a match.

Totals comparisons (Form 16 vs salary slips, interest, capital gains, rent vs HRA) use the same passes on rows
aggregated by `aggregate_by` (e.g. period = "year": one row per side per financial year). `net_of_tax` compares
a side net of its tax (bank credits are interest net of TDS); `informational` keeps every exception at "low".

Determinism (T-004): rows are fingerprinted by content (not database id), sorted by content, and every
exception's `stable_key` is a hash of the fingerprints of the rows involved, so a rerun on the same inputs (even
after a re-parse that changes row ids) gives the same keys and totals.
"""
from __future__ import annotations

import bisect
import hashlib
import json
import re
from collections import defaultdict
from collections.abc import Iterable, Mapping
from dataclasses import asdict, dataclass, field
from datetime import date, datetime

from rapidfuzz import fuzz, utils

from taxai.recon.money import fmt_inr, to_paise_int

ENGINE_VERSION = "recon-1.1.0"
KEY_SCHEME = "k1"  # bump only if stable_key composition changes (it would reset carried-over resolutions)

DIRECTIONS = {"any", "same", "opposite"}
PERIODS = {None, "month", "quarter", "year"}
SIDES = {None, "left", "right"}
NORMALIZERS = {"basic", "invoice"}
FIELDS = {"reference", "tax_id", "section", "counterparty", "period"}
# Leg keys read by the service (which rows to load and how), not by the engine.
LEG_KEYS = {"left", "right", "optional", "description", "left_scope", "right_scope", "left_amount_field",
            "right_amount_field", "left_counterparty_field", "right_counterparty_field"}


# ---------------------------------------------------------------- rules

@dataclass
class Rules:
    name: str = "default"
    left_label: str = "left"
    right_label: str = "right"
    direction: str = "any"
    amount_tolerance_paise: int = 0
    date_window_days: int | None = 3
    compare_tax: bool = False
    tax_tolerance_paise: int = 0
    key_fields: tuple = ()
    mismatch_keys: tuple = ()
    # Second key set tried for rows still unpaired after `mismatch_keys` (e.g. counterparty when bank and books
    # share no cheque/UTR number). Same date window; empty = no second pass.
    mismatch_fallback_keys: tuple = ()
    mismatch_date_window_days: int | None = None
    period: str | None = None
    aggregate_by: tuple = ()
    group_by: tuple = ()
    reference_normalizer: str = "basic"
    section_aliases: dict = field(default_factory=dict)
    left_filter: dict = field(default_factory=dict)
    right_filter: dict = field(default_factory=dict)
    missing_left_kind: str = "missing_in_right"
    missing_right_kind: str = "missing_in_left"
    mismatch_kind: str = "amount_mismatch"
    period_mismatch_kind: str = "period_mismatch"
    date_mismatch_kind: str = "date_mismatch"
    ambiguous_kind: str = "ambiguous_match"
    severity: dict = field(default_factory=lambda: {"critical_paise": 100_000_000, "high_paise": 10_000_000,
                                                    "medium_paise": 1_000_000})
    similarity_min: int = 60
    max_candidates: int = 5
    net_of_tax: str | None = None  # "left" | "right": that side's amount is compared net of its tax_paise
    informational: bool = False  # exceptions are notes for the reviewer, never above "low"

    @classmethod
    def coerce(cls, rules: Rules | Mapping) -> Rules:
        if isinstance(rules, Rules):
            r = rules
        else:
            known = {f for f in cls.__dataclass_fields__}
            unknown = set(rules) - known - LEG_KEYS
            if unknown:
                raise ValueError(f"unknown rule keys: {sorted(unknown)}")
            kw = {k: v for k, v in rules.items() if k in known}
            for k in ("key_fields", "mismatch_keys", "mismatch_fallback_keys", "aggregate_by", "group_by"):
                if k in kw:
                    kw[k] = tuple(kw[k])
            r = cls(**kw)
        r.validate()
        return r

    def validate(self) -> None:
        for k in ("amount_tolerance_paise", "tax_tolerance_paise", "similarity_min", "max_candidates"):
            v = getattr(self, k)
            if isinstance(v, (bool, float)) or not isinstance(v, int) or v < 0:
                raise ValueError(f"{k} must be a non-negative integer")
        for k in ("date_window_days", "mismatch_date_window_days"):
            v = getattr(self, k)
            if v is not None and (isinstance(v, (bool, float)) or not isinstance(v, int) or v < 0):
                raise ValueError(f"{k} must be a non-negative integer or null")
        for v in self.severity.values():
            if isinstance(v, (bool, float)) or not isinstance(v, int):
                raise ValueError("severity thresholds must be integer paise")
        if self.direction not in DIRECTIONS:
            raise ValueError(f"direction must be one of {sorted(DIRECTIONS)}")
        if self.period not in PERIODS:
            raise ValueError("period must be null, 'month', 'quarter' or 'year'")
        if self.net_of_tax not in SIDES:
            raise ValueError("net_of_tax must be null, 'left' or 'right'")
        for flt in (self.left_filter, self.right_filter):
            if "description_matches" in flt:
                re.compile(flt["description_matches"])  # raises on a bad pattern
        if self.reference_normalizer not in NORMALIZERS:
            raise ValueError(f"reference_normalizer must be one of {sorted(NORMALIZERS)}")
        for k in (*self.key_fields, *self.mismatch_keys, *self.mismatch_fallback_keys, *self.aggregate_by,
                  *self.group_by):
            if k not in FIELDS:
                raise ValueError(f"unknown key field '{k}'")

    def to_dict(self) -> dict:
        d = asdict(self)
        for k in ("key_fields", "mismatch_keys", "mismatch_fallback_keys", "aggregate_by", "group_by"):
            d[k] = list(d[k])
        return d


# ---------------------------------------------------------------- rows

@dataclass
class Row:
    id: str
    side: str  # "L" | "R"
    date: date | None
    amount_paise: int
    direction: str | None
    reference: str | None
    description: str
    counterparty: str | None
    tax_id: str | None
    section: str | None
    tax_paise: int | None
    period: str | None
    evidence: dict
    members: tuple = ()
    fingerprint: str = ""
    # normalised comparison values
    ref_norm: str | None = None
    dir_key: str | None = None


def _alnum_upper(s) -> str | None:
    if s is None:
        return None
    out = re.sub(r"[^0-9A-Za-z]", "", str(s)).upper()
    return out or None


def norm_reference(s, how: str = "basic") -> str | None:
    """'basic': upper-case alphanumerics ('UTR 123-45' -> 'UTR12345').
    'invoice' (GST invoice numbers): case, punctuation and leading zeros of each numeric run are ignored, so
    'SS/0101' == 'ss-101' and 'ML/2025/0031' == 'ML/2025/31'. Different digits never compare equal."""
    if s is None:
        return None
    if how != "invoice":
        return _alnum_upper(s)
    tokens = [t for t in re.split(r"[^0-9A-Za-z]+", str(s).upper()) if t]
    tokens = [re.sub(r"(?<![0-9])0+(?=[0-9])", "", t) for t in tokens]
    return "".join(tokens) or None


# A numbered section followed by sub-clauses: "393(1)", "Sec 194-I(a)", "393 (1)(b)". The sub-clause is dropped so
# Form 168 rows compare with the section (and its aliases); codes such as "SFT-016(SB)" are not numbered sections.
_SUBSECTION = re.compile(r"^\s*((?:sec(?:tion)?\.?|u/s)?\s*\d+[A-Za-z-]*)\s*\(.*$", re.I)


def norm_section(s, aliases: Mapping) -> str | None:
    """'Sec 194A' -> '194A'; '393(1)' -> '393'; then mapped through the rule pack's `section_aliases`."""
    if s is not None and (m := _SUBSECTION.match(str(s))):
        s = m.group(1)
    v = _alnum_upper(s)
    if not v:
        return None
    for p in ("SECTION", "SEC", "US"):
        if v.startswith(p) and len(v) > len(p) and v[len(p)].isdigit():
            v = v[len(p):]
            break
    return _alnum_upper(aliases.get(v, v)) if aliases else v


def fy_year(d: date) -> str:
    """Indian financial year: date(2026, 2, 1) -> '2025-26'."""
    start = d.year if d.month >= 4 else d.year - 1
    return f"{start}-{(start + 1) % 100:02d}"


def fy_quarter(d: date) -> str:
    """Indian financial-year quarter: Apr-Jun = Q1 ... Jan-Mar = Q4. date(2026, 2, 1) -> '2025-26-Q4'."""
    start = d.year if d.month >= 4 else d.year - 1
    q = (d.month - 4) % 12 // 3 + 1
    return f"{start}-{(start + 1) % 100:02d}-Q{q}"


_MONTHS = {m: i for i, m in enumerate(["JAN", "FEB", "MAR", "APR", "MAY", "JUN", "JUL", "AUG", "SEP", "OCT", "NOV",
                                       "DEC"], 1)}


def norm_period(raw, d: date | None, how: str | None) -> str | None:
    """Normalise an explicit period ('062025', '06-2025', '2025-06', 'Jun-2025', '2025-26-Q1') or derive it
    from the row date. Month periods -> 'YYYY-MM'; quarter periods -> 'YYYY-YY-Qn'; year periods -> 'YYYY-YY'
    (financial year)."""
    if how is None:
        return None
    if raw:
        s = str(raw).strip().upper()
        if how == "year" and re.fullmatch(r"\d{4}-\d{2}(?:-Q[1-4])?", s) and int(s[5:7]) == (int(s[:4]) + 1) % 100:
            return s[:7]
        if re.fullmatch(r"\d{4}-\d{2}-Q[1-4]", s):
            if how == "quarter":
                return s
            raise ValueError(f"quarter period {raw!r} where a month is required")
        if m := re.fullmatch(r"(\d{2})[-/ ]?(\d{4})", s):
            mm, yyyy = int(m[1]), int(m[2])
        elif m := re.fullmatch(r"(\d{4})[-/](\d{2})", s):
            yyyy, mm = int(m[1]), int(m[2])
        elif (m := re.fullmatch(r"([A-Z]{3})[A-Z]*[-/ ]?(\d{4})", s)) and m[1] in _MONTHS:
            mm, yyyy = _MONTHS[m[1]], int(m[2])
        else:
            raise ValueError(f"unrecognised period {raw!r}")
        if not 1 <= mm <= 12:
            raise ValueError(f"unrecognised period {raw!r}")
        d = date(yyyy, mm, 1)
    if d is None:
        return None
    return f"{d.year}-{d.month:02d}" if how == "month" else fy_quarter(d) if how == "quarter" else fy_year(d)


def _as_date(v) -> date | None:
    if v is None or v == "":
        return None
    if isinstance(v, datetime):
        return v.date()
    if isinstance(v, date):
        return v
    return date.fromisoformat(str(v)[:10])


def _get(raw, k, default=None):
    if isinstance(raw, Mapping):
        return raw.get(k, default)
    return getattr(raw, k, default)


def _passes(row: Row, flt: Mapping) -> bool:
    if not flt:
        return True
    if "section_in" in flt and row.section not in set(flt["section_in"]):
        return False
    if "direction_in" in flt and row.direction not in set(flt["direction_in"]):
        return False
    if "description_matches" in flt and not re.search(flt["description_matches"], row.description or "", re.I):
        return False
    return True


def _content_hash(r: Row, rules: Rules) -> str:
    payload = [rules.name, r.side, r.date.isoformat() if r.date else None, r.amount_paise, r.direction,
               r.ref_norm, utils.default_process(r.description or ""), _alnum_upper(r.counterparty),
               r.tax_id, r.section, r.tax_paise, r.period]
    return hashlib.sha256(json.dumps(payload, separators=(",", ":")).encode()).hexdigest()


def _sort_key(r: Row):
    return (r.date or date.min, r.amount_paise, r.direction or "", r.ref_norm or "", r.fingerprint)


def _prepare(raw_rows: Iterable, side: str, rules: Rules) -> list[Row]:
    rows: list[Row] = []
    for raw in raw_rows:
        d = _as_date(_get(raw, "date", _get(raw, "txn_date")))
        tax = _get(raw, "tax_paise")
        direction = _get(raw, "direction")
        r = Row(
            id=str(_get(raw, "id")), side=side, date=d,
            amount_paise=to_paise_int(_get(raw, "amount_paise")),
            direction=str(direction).lower() if direction else None,
            reference=_get(raw, "reference"), description=_get(raw, "description") or "",
            counterparty=_get(raw, "counterparty"),
            tax_id=_alnum_upper(_get(raw, "tax_id")),
            section=norm_section(_get(raw, "section"), rules.section_aliases),
            tax_paise=None if tax is None else to_paise_int(tax, "tax_paise"),
            period=norm_period(_get(raw, "period"), d, rules.period),
            evidence=dict(_get(raw, "evidence") or {}),
        )
        if r.amount_paise < 0:  # signed input: sign becomes direction (cr = money in)
            r.amount_paise, r.direction = -r.amount_paise, "dr" if r.direction in (None, "cr") else "cr"
        if rules.net_of_tax == ("left" if side == "L" else "right") and r.tax_paise:
            r.amount_paise -= r.tax_paise  # e.g. AIS gross interest vs the bank credit net of TDS
        r.ref_norm = norm_reference(r.reference, rules.reference_normalizer)
        if not _passes(r, rules.left_filter if side == "L" else rules.right_filter):
            continue
        r.members = (r.id,)
        rows.append(r)
    if rules.aggregate_by:
        rows = _aggregate(rows, side, rules)
    # Content fingerprints; identical rows get an occurrence suffix so each has its own key.
    seen: dict[str, int] = defaultdict(int)
    for r in sorted(rows, key=lambda x: (_content_hash(x, rules), x.id)):
        h = r.fingerprint or _content_hash(r, rules)
        r.fingerprint = f"{h}:{seen[h]}"
        seen[h] += 1
    for r in rows:
        flip = side == "R" and rules.direction == "opposite"
        r.dir_key = None if rules.direction == "any" else ({"dr": "cr", "cr": "dr"}.get(r.direction) if flip
                                                           else r.direction)
    rows.sort(key=_sort_key)
    return rows


def _aggregate(rows: list[Row], side: str, rules: Rules) -> list[Row]:
    groups: dict[tuple, list[Row]] = {}
    out: list[Row] = []
    for r in rows:
        k = tuple(_field(r, f) for f in rules.aggregate_by)
        if any(v is None for v in k):
            out.append(r)  # cannot be grouped safely; kept as an individual row
            continue
        groups.setdefault(k, []).append(r)
    for k, members in groups.items():
        for m in members:
            m.fingerprint = _content_hash(m, rules)
        members.sort(key=lambda m: (m.fingerprint, m.id))
        net = sum(m.amount_paise if m.direction != "dr" else -m.amount_paise for m in members)
        dirs = {m.direction for m in members}
        taxes = [m.tax_paise for m in members if m.tax_paise is not None]
        first = members[0]
        agg = Row(
            id=first.id, side=side, date=min((m.date for m in members if m.date), default=None),
            amount_paise=abs(net) if len(dirs) > 1 else sum(m.amount_paise for m in members),
            direction=(("cr" if net >= 0 else "dr") if len(dirs) > 1 else first.direction),
            reference=None, description=f"{len(members)} row(s) for " + " / ".join(str(v) for v in k),
            counterparty=first.counterparty, tax_id=first.tax_id, section=first.section,
            tax_paise=sum(taxes) if taxes else None, period=first.period,
            evidence={**first.evidence, "aggregated_rows": len(members)},
            members=tuple(m.id for m in members),
        )
        agg.fingerprint = hashlib.sha256(("agg|" + ",".join(m.fingerprint for m in members)).encode()).hexdigest()
        out.append(agg)
    for r in out:
        if r.members == ():
            r.members = (r.id,)
        if len(r.members) == 1:
            r.fingerprint = ""
    return out


def _field(r: Row, f: str):
    return {"reference": r.ref_norm, "tax_id": r.tax_id, "section": r.section,
            "counterparty": _alnum_upper(r.counterparty), "period": r.period}[f]


# ---------------------------------------------------------------- output types

@dataclass
class MatchOut:
    left_id: str
    right_id: str
    match_type: str  # exact | tolerance
    diff_paise: int
    date_diff_days: int
    tax_diff_paise: int
    left_members: list
    right_members: list
    left_fingerprint: str
    right_fingerprint: str
    explanation: str


@dataclass
class ExceptionOut:
    stable_key: str
    kind: str
    severity: str
    amount_paise: int
    left_id: str | None
    right_id: str | None
    candidates: list
    explanation: str
    details: dict


@dataclass
class MatchResult:
    engine_version: str
    rules: dict
    input_hash: str
    matches: list[MatchOut]
    exceptions: list[ExceptionOut]
    summary: dict

    def to_dict(self) -> dict:
        return {"engine_version": self.engine_version, "rules": self.rules, "input_hash": self.input_hash,
                "matches": [asdict(m) for m in self.matches], "exceptions": [asdict(e) for e in self.exceptions],
                "summary": self.summary}


# ---------------------------------------------------------------- matching

class _Engine:
    def __init__(self, left: list[Row], right: list[Row], rules: Rules):
        self.L, self.R, self.rules = left, right, rules
        self.used: set[str] = set()  # fingerprints consumed (matched or covered by an exception)
        self.matches: list[MatchOut] = []
        self.exceptions: list[ExceptionOut] = []
        self._mkeys: tuple = tuple(rules.mismatch_keys)
        self.r_index = {r.fingerprint: r for r in right}

    # -- predicates
    def _keys(self, r: Row, fields) -> tuple | None:
        k = tuple(_field(r, f) for f in fields)
        return None if any(v is None for v in k) else k

    def _bucket(self, r: Row) -> tuple | None:
        keys = self._keys(r, self.rules.key_fields)
        if keys is None:
            return None
        return (r.dir_key, keys, r.period if self.rules.period else None)

    @staticmethod
    def _date_diff(a: Row, b: Row) -> int | None:
        if a.date is None or b.date is None:
            return None
        return (b.date - a.date).days

    def _tax_diff(self, a: Row, b: Row) -> int | None:
        if a.tax_paise is None and b.tax_paise is None:
            return 0
        if a.tax_paise is None or b.tax_paise is None:
            return None
        return a.tax_paise - b.tax_paise

    def _within(self, a: Row, b: Row) -> bool:
        ru = self.rules
        if abs(a.amount_paise - b.amount_paise) > ru.amount_tolerance_paise:
            return False
        if ru.compare_tax:
            td = self._tax_diff(a, b)
            if td is None or abs(td) > ru.tax_tolerance_paise:
                return False
        if ru.date_window_days is not None:
            dd = self._date_diff(a, b)
            if dd is None or abs(dd) > ru.date_window_days:
                return False
        return True

    def similarity(self, a: Row, b: Row) -> int:
        ta = " ".join(x for x in (a.reference, a.description, a.counterparty) if x)
        tb = " ".join(x for x in (b.reference, b.description, b.counterparty) if x)
        if not ta.strip() or not tb.strip():
            return 0
        return int(fuzz.token_set_ratio(ta, tb, processor=utils.default_process))

    # -- helpers
    def _match(self, a: Row, b: Row, mtype: str, why: str) -> None:
        self.used.update((a.fingerprint, b.fingerprint))
        dd = self._date_diff(a, b) or 0
        td = self._tax_diff(a, b) or 0
        self.matches.append(MatchOut(a.id, b.id, mtype, a.amount_paise - b.amount_paise, dd, td,
                                     list(a.members), list(b.members), a.fingerprint, b.fingerprint, why))

    def _severity(self, amount: int, floor: str = "low") -> str:
        if self.rules.informational:
            return "low"
        s = self.rules.severity
        order = ["low", "medium", "high", "critical"]
        lvl = ("critical" if amount >= s.get("critical_paise", 10**18) else
               "high" if amount >= s.get("high_paise", 10**18) else
               "medium" if amount >= s.get("medium_paise", 10**18) else "low")
        return order[max(order.index(lvl), order.index(floor))]

    def _key(self, kind: str, rows: list[Row]) -> str:
        fps = sorted(r.fingerprint for r in rows)
        return hashlib.sha256(f"{KEY_SCHEME}|{self.rules.name}|{kind}|{','.join(fps)}".encode()).hexdigest()

    def _cand(self, x: Row, c: Row, rank: int) -> dict:
        return {"rank": rank, "txn_id": c.id, "members": list(c.members), "side": c.side,
                "date": c.date.isoformat() if c.date else None, "amount_paise": c.amount_paise,
                "direction": c.direction, "reference": c.reference, "description": c.description,
                "tax_id": c.tax_id, "section": c.section, "tax_paise": c.tax_paise, "period": c.period,
                "diff_paise": x.amount_paise - c.amount_paise, "date_diff_days": self._date_diff(x, c),
                "similarity": self.similarity(x, c), "evidence": c.evidence}

    def _rank(self, x: Row, cands: list[Row], by_similarity: bool = False) -> list[Row]:
        def k(c):
            dd = self._date_diff(x, c)
            closeness = (abs(x.amount_paise - c.amount_paise), abs(dd) if dd is not None else 10**6)
            sim = -self.similarity(x, c)
            return (sim, *closeness, c.fingerprint) if by_similarity else (*closeness, sim, c.fingerprint)
        return sorted(cands, key=k)

    def _label(self, r: Row) -> str:
        lab = self.rules.left_label if r.side == "L" else self.rules.right_label
        when = r.date.isoformat() if r.date else (r.period or "undated")
        extra = f", tax {fmt_inr(r.tax_paise)}" if self.rules.compare_tax and r.tax_paise is not None else ""
        ref = f", ref {r.reference}" if r.reference else ""
        return f"{lab} {fmt_inr(r.amount_paise)}{extra} on {when}{ref}"

    def _exc(self, kind: str, rows: list[Row], left: Row | None, right: Row | None, amount: int, cands: list[dict],
             why: str, details: dict, floor: str = "low") -> None:
        for r in rows:
            self.used.add(r.fingerprint)
        details = {**details, **({"informational": True} if self.rules.informational else {}),
                   "left_members": list(left.members) if left else [],
                   "right_members": list(right.members) if right else [],
                   "fingerprints": sorted(r.fingerprint for r in rows)}
        if left is not None:
            details["left_period"] = left.period
        if right is not None:
            details["right_period"] = right.period
        self.exceptions.append(ExceptionOut(self._key(kind, rows), kind, self._severity(amount, floor), amount,
                                            left.id if left else None, right.id if right else None, cands, why,
                                            details))

    def _components(self, cands: dict[str, list[Row]]) -> list[tuple[list[Row], list[Row]]]:
        parent: dict[str, str] = {}

        def find(a):
            while parent.setdefault(a, a) != a:
                parent[a] = parent[parent[a]]
                a = parent[a]
            return a
        lrows = {r.fingerprint: r for r in self.L}
        for lf, rs in cands.items():
            find(lf)
            for r in rs:
                parent[find(r.fingerprint)] = find(lf)
        comps: dict[str, tuple[list, list]] = {}
        for lf in cands:  # cands is in sorted left order -> deterministic component order
            root = find(lf)
            comps.setdefault(root, ([], {}))[0].append(lrows[lf])
            for r in cands[lf]:
                comps[root][1][r.fingerprint] = r
        return [(ls, sorted(rs.values(), key=_sort_key)) for ls, rs in comps.values()]

    # -- passes
    def exact(self) -> None:
        def ek(r: Row):
            b = self._bucket(r)
            if b is None:
                return None
            d = r.date if self.rules.date_window_days is not None else None
            t = r.tax_paise if self.rules.compare_tax else None
            return (b, d, r.amount_paise, t)
        groups: dict = {}
        for r in self.L:
            k = ek(r)
            if k is not None:
                groups.setdefault(k, ([], []))[0].append(r)
        for r in self.R:
            k = ek(r)
            if k is not None and k in groups:
                groups[k][1].append(r)
        for ls, rs in groups.values():
            if ls and len(ls) == len(rs):
                for a, b in zip(ls, rs):  # both lists are in content order
                    self._match(a, b, "exact", f"Exact match: {self._label(a)} = {self._label(b)}.")

    def tolerance(self) -> None:
        ru = self.rules
        index: dict = defaultdict(list)
        for r in self.R:
            if r.fingerprint not in self.used:
                b = self._bucket(r)
                if b is not None:
                    index[b].append(r)
        amounts = {}
        for b, rs in index.items():
            rs.sort(key=lambda r: (r.amount_paise, _sort_key(r)))
            amounts[b] = [r.amount_paise for r in rs]
        cands: dict[str, list[Row]] = {}
        for a in self.L:
            if a.fingerprint in self.used:
                continue
            b = self._bucket(a)
            if b is None or b not in index:
                continue
            lo = bisect.bisect_left(amounts[b], a.amount_paise - ru.amount_tolerance_paise)
            hi = bisect.bisect_right(amounts[b], a.amount_paise + ru.amount_tolerance_paise)
            found = [r for r in index[b][lo:hi] if self._within(a, r)]
            if found:
                cands[a.fingerprint] = sorted(found, key=_sort_key)
        self._resolve(cands, "tolerance")

    def _resolve(self, cands: dict[str, list[Row]], stage: str) -> None:
        ru = self.rules
        for ls, rs in self._components(cands):
            if len(ls) == 1 and len(rs) == 1:
                a, b = ls[0], rs[0]
                if stage == "tolerance":
                    self._match(a, b, "tolerance", self._tol_why(a, b))
                else:
                    self._mismatch(a, b)
                continue
            for a in ls:
                mine = self._rank(a, cands[a.fingerprint])
                contested = [c.id for c in mine
                             if sum(c.fingerprint in {y.fingerprint for y in cands[x.fingerprint]} for x in ls) > 1]
                cl = [self._cand(a, c, i + 1) for i, c in enumerate(mine)]
                why = (f"Ambiguous: {self._label(a)} has {len(mine)} possible counterpart(s) in "
                       f"{ru.right_label}" + (f" within ±{ru.date_window_days} day(s)" if ru.date_window_days
                                              is not None and stage == "tolerance" else "")
                       + (f" and {fmt_inr(ru.amount_tolerance_paise)} tolerance" if stage == "tolerance" else
                          f" sharing {', '.join(self._mkeys)}")
                       + (f"; {len(contested)} candidate(s) are also claimed by another row" if contested else "")
                       + ". Not auto-matched: a reviewer must pick the correct one.")
                self._exc(ru.ambiguous_kind, [a, *mine], a, None, a.amount_paise, cl, why,
                          {"stage": stage, "contested_candidates": contested}, floor="medium")
            for b in rs:
                self.used.add(b.fingerprint)

    def _tol_why(self, a: Row, b: Row) -> str:
        bits = []
        if a.amount_paise != b.amount_paise:
            bits.append(f"amount differs by {fmt_inr(abs(a.amount_paise - b.amount_paise))} "
                        f"(tolerance {fmt_inr(self.rules.amount_tolerance_paise)})")
        dd = self._date_diff(a, b)
        if dd:
            bits.append(f"dates {abs(dd)} day(s) apart (window ±{self.rules.date_window_days})")
        td = self._tax_diff(a, b)
        if td:
            bits.append(f"tax differs by {fmt_inr(abs(td))}")
        return f"Tolerance match: {self._label(a)} ~ {self._label(b)}; " + ("; ".join(bits) or "within tolerance") + "."

    def mismatch(self) -> None:
        for keys in (self.rules.mismatch_keys, self.rules.mismatch_fallback_keys):
            if keys:
                self._mismatch_pass(tuple(keys))

    def _mismatch_pass(self, keys: tuple) -> None:
        ru = self.rules
        self._mkeys = keys  # named in the explanations of the exceptions this pass raises
        index: dict = defaultdict(list)
        for r in self.R:
            if r.fingerprint not in self.used:
                k = self._keys(r, keys)
                if k is not None:
                    index[(r.dir_key, k)].append(r)
        cands: dict[str, list[Row]] = {}
        for a in self.L:
            if a.fingerprint in self.used:
                continue
            k = self._keys(a, keys)
            if k is None:
                continue
            found = []
            for r in index.get((a.dir_key, k), []):
                if ru.mismatch_date_window_days is not None:
                    dd = self._date_diff(a, r)
                    if dd is None or abs(dd) > ru.mismatch_date_window_days:
                        continue
                found.append(r)
            if found:
                cands[a.fingerprint] = sorted(found, key=_sort_key)
        self._resolve(cands, "mismatch")

    def _mismatch(self, a: Row, b: Row) -> None:
        ru = self.rules
        diff = a.amount_paise - b.amount_paise
        td = self._tax_diff(a, b)
        value_bad = abs(diff) > ru.amount_tolerance_paise
        tax_bad = ru.compare_tax and (td is None or abs(td) > ru.tax_tolerance_paise)
        period_bad = bool(ru.period) and a.period != b.period
        dd = self._date_diff(a, b)
        details = {"stage": "mismatch", "diff_paise": diff, "tax_diff_paise": td, "date_diff_days": dd,
                   "value_mismatch": value_bad, "tax_mismatch": bool(tax_bad), "period_mismatch": period_bad,
                   "matched_on": list(self._mkeys)}
        on = f"same {', '.join(self._mkeys)}"
        if value_bad or tax_bad:
            parts = []
            if value_bad:
                parts.append(f"amount differs by {fmt_inr(abs(diff))}")
            if tax_bad:
                parts.append("tax missing on one side" if td is None else f"tax differs by {fmt_inr(abs(td))}")
            if period_bad:
                parts.append(f"period {a.period} vs {b.period}")
            amount = abs(diff) if value_bad else abs(td or 0)
            why = f"Mismatch ({on}): {self._label(a)} vs {self._label(b)}; " + "; ".join(parts) + "."
            self._exc(ru.mismatch_kind, [a, b], a, b, amount, [], why, details)
        elif period_bad:
            why = f"Period mismatch ({on}): {self._label(a)} is in {a.period}, {self._label(b)} is in {b.period}."
            self._exc(ru.period_mismatch_kind, [a, b], a, b, a.amount_paise, [], why, details)
        else:
            why = (f"Date mismatch ({on}): {self._label(a)} vs {self._label(b)}; "
                   + (f"{abs(dd)} day(s) apart, outside the ±{ru.date_window_days} day window." if dd is not None
                      else "a date is missing on one side."))
            self._exc(ru.date_mismatch_kind, [a, b], a, b, a.amount_paise, [], why, details)

    def leftovers(self) -> None:
        ru = self.rules
        free_l = [r for r in self.L if r.fingerprint not in self.used]
        free_r = [r for r in self.R if r.fingerprint not in self.used]
        for rows, others, kind, other_label in ((free_l, free_r, ru.missing_left_kind, ru.right_label),
                                                (free_r, free_l, ru.missing_right_kind, ru.left_label)):
            for x in rows:
                sugg = [c for c in others if self.similarity(x, c) >= ru.similarity_min
                        or abs(x.amount_paise - c.amount_paise) * 100 <= x.amount_paise]
                sugg = self._rank(x, sugg, by_similarity=True)[:ru.max_candidates]
                why = (f"No counterpart: {self._label(x)} has no match in {other_label}"
                       + (f" within ±{ru.date_window_days} day(s)" if ru.date_window_days is not None else "")
                       + f" and {fmt_inr(ru.amount_tolerance_paise)} tolerance"
                       + (f" on {', '.join(ru.key_fields)}" if ru.key_fields else "")
                       + (f" and period {x.period}" if ru.period else "") + "."
                       + (f" {len(sugg)} suggestion(s) ranked by similarity; not matched." if sugg else ""))
                left, right = (x, None) if x.side == "L" else (None, x)
                self._exc(kind, [x], left, right, x.amount_paise, [self._cand(x, c, i + 1) for i, c in
                                                                   enumerate(sugg)], why, {"stage": "unmatched"})

    def summary(self) -> dict:
        ru = self.rules

        def side(rows, members_used):
            total = sum(r.amount_paise for r in rows)
            net = sum((r.amount_paise if r.dir_key != "dr" else -r.amount_paise) for r in rows)
            tax = sum(r.tax_paise or 0 for r in rows)
            m = [r for r in rows if r.fingerprint in members_used]
            return {"count": len(rows), "total_paise": total, "net_paise": net, "tax_paise": tax,
                    "matched_count": len(m), "matched_paise": sum(r.amount_paise for r in m),
                    "unmatched_count": len(rows) - len(m),
                    "unmatched_paise": total - sum(r.amount_paise for r in m)}
        ml = {m.left_fingerprint for m in self.matches}
        mr = {m.right_fingerprint for m in self.matches}
        by_kind: dict[str, dict] = {}
        for e in sorted(self.exceptions, key=lambda e: e.kind):
            k = by_kind.setdefault(e.kind, {"count": 0, "amount_paise": 0})
            k["count"] += 1
            k["amount_paise"] += e.amount_paise
        left, right = side(self.L, ml), side(self.R, mr)
        groups = []
        if ru.group_by:
            g: dict = {}
            for r in (*self.L, *self.R):
                k = tuple(_field(r, f) or "" for f in ru.group_by)
                d = g.setdefault(k, {"left_paise": 0, "right_paise": 0, "left_tax_paise": 0, "right_tax_paise": 0})
                s = "left" if r.side == "L" else "right"
                d[f"{s}_paise"] += r.amount_paise
                d[f"{s}_tax_paise"] += r.tax_paise or 0
            for k in sorted(g):
                d = g[k]
                groups.append({"group": dict(zip(ru.group_by, k)), **d, "diff_paise": d["left_paise"] - d["right_paise"],
                               "tax_diff_paise": d["left_tax_paise"] - d["right_tax_paise"]})
        return {
            "left": left, "right": right,
            "matched": len(self.matches),
            "matched_exact": sum(m.match_type == "exact" for m in self.matches),
            "matched_tolerance": sum(m.match_type == "tolerance" for m in self.matches),
            "tolerance_diff_paise": sum(abs(m.diff_paise) for m in self.matches),
            "exceptions": len(self.exceptions),
            "exception_amount_paise": sum(e.amount_paise for e in self.exceptions),
            "exceptions_by_kind": by_kind,
            "difference_paise": left["net_paise"] - right["net_paise"],
            "group_totals": groups,
        }


def count_rows(rows: Iterable, side: str, rules: Rules | Mapping) -> int:
    """How many rows of one side ("L" | "R") take part after the rules' filters (and aggregation)."""
    return len(_prepare(rows, side, Rules.coerce(rules)))


def match(left_rows: Iterable, right_rows: Iterable, rules: Rules | Mapping) -> MatchResult:
    """Reconcile two row sets deterministically. Rows are mappings (or objects) with:
    id, date|txn_date, amount_paise (int; negative = outflow if no direction), direction (dr|cr),
    reference, description, counterparty, tax_id, section, tax_paise, period, evidence (dict, passed through)."""
    ru = Rules.coerce(rules)
    left, right = _prepare(left_rows, "L", ru), _prepare(right_rows, "R", ru)
    eng = _Engine(left, right, ru)
    eng.exact()
    eng.tolerance()
    eng.mismatch()
    eng.leftovers()
    eng.matches.sort(key=lambda m: (m.left_fingerprint, m.right_fingerprint))
    eng.exceptions.sort(key=lambda e: e.stable_key)
    rules_d = ru.to_dict()
    h = hashlib.sha256(json.dumps({"engine": ENGINE_VERSION, "rules": rules_d,
                                   "left": sorted(r.fingerprint for r in left),
                                   "right": sorted(r.fingerprint for r in right)},
                                  sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    return MatchResult(ENGINE_VERSION, rules_d, h, eng.matches, eng.exceptions, eng.summary())
