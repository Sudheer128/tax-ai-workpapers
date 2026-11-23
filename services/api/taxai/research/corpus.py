"""Curated law corpus (F-036 / AI-11): JSON files under `corpus/<jurisdiction>/<ACT>.json`.

Every entry must cite an official source (allowlisted government domains), carry an act, section,
effective_from/effective_to and a review status. Invalid entries fail loading loudly so an
unsourced provision can never reach an answer.
"""
import json
import re
from dataclasses import dataclass
from datetime import date
from functools import lru_cache
from pathlib import Path
from urllib.parse import urlparse

from taxai.ai.settings import ai_settings

OFFICIAL_HOSTS = {"incometaxindia.gov.in", "incometax.gov.in", "cbic-gst.gov.in", "gst.gov.in"}
ACTS = {"ITA1961", "ITA2025", "CGST", "IGST"}
FY_RE = re.compile(r"^(\d{4})-(\d{2})$")


class CorpusError(ValueError):
    pass


@dataclass(frozen=True)
class Entry:
    id: str
    act: str
    topic: str
    section: str
    title: str
    text: str
    keywords: tuple[str, ...]
    source_url: str
    source_publisher: str
    effective_from: date
    effective_to: date | None
    review_status: str
    last_checked: str
    corpus_version: str

    def applies(self, start: date, end: date) -> bool:
        return self.effective_from <= end and (self.effective_to is None or self.effective_to >= start)

    def out(self) -> dict:
        return {"id": self.id, "act": self.act, "topic": self.topic, "section": self.section, "title": self.title,
                "source_url": self.source_url, "source_publisher": self.source_publisher,
                "effective_from": self.effective_from.isoformat(),
                "effective_to": self.effective_to.isoformat() if self.effective_to else None,
                "review_status": self.review_status, "last_checked": self.last_checked,
                "corpus_version": self.corpus_version}


def _host_ok(url: str) -> bool:
    p = urlparse(url)
    host = (p.hostname or "").lower()
    return p.scheme == "https" and any(host == h or host.endswith("." + h) for h in OFFICIAL_HOSTS)


def parse_entry(raw: dict, act: str, version: str) -> Entry:
    for k in ("id", "topic", "section", "title", "text", "source_url", "effective_from", "review_status"):
        if not raw.get(k):
            raise CorpusError(f"corpus entry {raw.get('id')!r}: missing {k}")
    if act not in ACTS:
        raise CorpusError(f"corpus entry {raw['id']}: unknown act {act}")
    if not _host_ok(raw["source_url"]):
        raise CorpusError(f"corpus entry {raw['id']}: source must be an official https source {sorted(OFFICIAL_HOSTS)}")
    frm = date.fromisoformat(raw["effective_from"])
    to = date.fromisoformat(raw["effective_to"]) if raw.get("effective_to") else None
    if to is not None and to < frm:
        raise CorpusError(f"corpus entry {raw['id']}: effective_to before effective_from")
    return Entry(id=raw["id"], act=act, topic=raw["topic"], section=raw["section"], title=raw["title"],
                 text=raw["text"], keywords=tuple(raw.get("keywords", [])), source_url=raw["source_url"],
                 source_publisher=raw.get("source_publisher", ""), effective_from=frm, effective_to=to,
                 review_status=raw["review_status"], last_checked=raw.get("last_checked", ""), corpus_version=version)


def load_dir(path: Path) -> list[Entry]:
    entries: list[Entry] = []
    for f in sorted(path.rglob("*.json")):
        doc = json.loads(f.read_text(encoding="utf-8"))
        entries += [parse_entry(e, doc["act"], doc.get("corpus_version", "")) for e in doc.get("entries", [])]
    ids = [e.id for e in entries]
    if len(ids) != len(set(ids)):
        raise CorpusError("duplicate corpus entry ids")
    return entries


@lru_cache
def entries() -> tuple[Entry, ...]:
    return tuple(load_dir(Path(ai_settings().corpus_dir)))


def fy_window(tax_year: str) -> tuple[date, date]:
    m = FY_RE.match(tax_year or "")
    if not m or (int(m.group(1)) + 1) % 100 != int(m.group(2)):
        raise ValueError("tax_year must look like 2025-26")
    y = int(m.group(1))
    return date(y, 4, 1), date(y + 1, 3, 31)


def current_tax_year(today: date | None = None) -> str:
    d = today or date.today()
    y = d.year if d.month >= 4 else d.year - 1
    return f"{y}-{(y + 1) % 100:02d}"
