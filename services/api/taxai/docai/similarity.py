"""F-013 near-duplicate / version detection: word-shingle MinHash.

Exact duplicates (same bytes) are caught by core at upload (sha256). Here we catch re-scans,
re-exports and revised statements whose bytes differ:
- near duplicate: same type, same (or no) period, estimated Jaccard >= NEAR_DUP
- version candidate: same type and same detected period, VERSION_MIN <= Jaccard < NEAR_DUP
Both are held for an explicit human decision (see stages.near_duplicates).
"""
import hashlib
import re

from taxai.docai.fields import ascii_digits

NUM_PERM = 64
SHINGLE = 5
NEAR_DUP = 0.85
VERSION_MIN = 0.30
_MASK = (1 << 61) - 1


def _tokens(text: str) -> list[str]:
    return re.findall(r"\w+", ascii_digits(text or "").lower())


def shingles(text: str, k: int = SHINGLE) -> set[str]:
    toks = _tokens(text)
    if len(toks) < k:
        return {" ".join(toks)} if toks else set()
    return {" ".join(toks[i:i + k]) for i in range(len(toks) - k + 1)}


def _h(s: str, seed: int) -> int:
    return int.from_bytes(hashlib.blake2b(s.encode(), digest_size=8, salt=seed.to_bytes(8, "little")).digest(), "little") & _MASK


def minhash(text: str) -> list[int]:
    sh = shingles(text)
    if not sh:
        return []
    base = [int.from_bytes(hashlib.blake2b(s.encode(), digest_size=8).digest(), "little") for s in sh]
    sig = []
    for i in range(NUM_PERM):
        a, b = _h("a", i) | 1, _h("b", i)
        sig.append(min(((a * x + b) & _MASK) for x in base))
    return sig


_IDS = re.compile(r"\b(?:[0-9]{2}[A-Z]{5}[0-9]{4}[A-Z][1-9A-Z]Z[0-9A-Z]|[A-Z]{5}[0-9]{4}[A-Z]|[A-Z]{4}[0-9]{5}[A-Z]"
                  r"|[0-9]{9,18})\b")


def identifiers(text: str) -> list[str]:
    """Hashed account numbers / PAN / GSTIN / TAN in the text. Two documents whose identifier sets are
    disjoint (e.g. statements of two different accounts for the same month) are never linked."""
    found = set(_IDS.findall(ascii_digits(text or "").upper()))
    return sorted(hashlib.sha256(f"taxai-id:{v}".encode()).hexdigest()[:16] for v in found)


def same_party(a: list[str], b: list[str]) -> bool:
    return not a or not b or bool(set(a) & set(b))


def jaccard_estimate(a: list[int], b: list[int]) -> float:
    if not a or not b or len(a) != len(b):
        return 0.0
    return sum(1 for x, y in zip(a, b) if x == y) / len(a)
