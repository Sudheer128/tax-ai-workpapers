"""Deterministic PDF rendering for synthetic documents (PyMuPDF), always watermarked "SYNTHETIC SAMPLE".

The diagonal watermark is a raster image (so it never pollutes the text layer); a one-line text banner
at the top of each page keeps the watermark searchable.
"""
import os
from dataclasses import dataclass

import pymupdf as fitz

W, H = 595.0, 842.0  # A4 points
LEFT, RIGHT = 40.0, 555.0
TOP, BOTTOM = 60.0, 790.0
BANNER = "SYNTHETIC SAMPLE - NOT A REAL DOCUMENT - generated test data"

_WM: bytes | None = None
_DEVANAGARI_CANDIDATES = [
    os.environ.get("TAXAI_DEVANAGARI_FONT", ""),
    r"C:\Windows\Fonts\Nirmala.ttc", r"C:\Windows\Fonts\NirmalaUI.ttf", r"C:\Windows\Fonts\mangal.ttf",
    "/usr/share/fonts/truetype/noto/NotoSansDevanagari-Regular.ttf",
    "/usr/share/fonts/opentype/noto/NotoSansDevanagari-Regular.ttf",
    "/usr/share/fonts/truetype/lohit-devanagari/Lohit-Devanagari.ttf",
    "/System/Library/Fonts/Supplemental/Devanagari Sangam MN.ttc",
]


def devanagari_font() -> str | None:
    for p in _DEVANAGARI_CANDIDATES:
        if p and os.path.exists(p):
            return p
    return None


def watermark_png() -> bytes:
    global _WM
    if _WM is None:
        d = fitz.open()
        p = d.new_page(width=W, height=H)
        m = fitz.Matrix(1, 1).prerotate(35)
        p.insert_text((110, 640), "SYNTHETIC SAMPLE", fontsize=56, color=(0.86, 0.86, 0.86),
                      morph=(fitz.Point(110, 640), m))
        _WM = p.get_pixmap(dpi=40, alpha=True).tobytes("png")
    return _WM


def fmt_inr(paise: int, brackets: bool = False) -> str:
    """Indian digit grouping: 12345678 -> '1,23,456.78'."""
    neg = paise < 0
    rupees, ps = divmod(abs(paise), 100)
    s = str(rupees)
    if len(s) > 3:
        head, tail = s[:-3], s[-3:]
        groups = []
        while len(head) > 2:
            groups.insert(0, head[-2:])
            head = head[:-2]
        if head:
            groups.insert(0, head)
        s = ",".join(groups) + "," + tail
    out = f"{s}.{ps:02d}"
    if neg:
        return f"({out})" if brackets else f"-{out}"
    return out


def fmt_plain(paise: int) -> str:
    """Plain decimal (no grouping), as in exports: 12345678 -> '123456.78'."""
    sign = "-" if paise < 0 else ""
    return f"{sign}{abs(paise) // 100}.{abs(paise) % 100:02d}"


@dataclass
class ColSpec:
    title: str
    x0: float
    x1: float
    align: str = "left"  # left | right
    wrap: bool = False


class PdfBuilder:
    def __init__(self, *, title: str, author: str, creator: str = "TaxAI Synthetic Generator",
                 producer: str = "taxai.synthetic", created: str = "D:20260401090000+05'30'",
                 modified: str | None = None, hindi: bool = False):
        self.doc = fitz.open()
        self.meta = {"title": title, "author": author, "creator": creator, "producer": producer,
                     "creationDate": created, "modDate": modified or created, "subject": "SYNTHETIC SAMPLE"}
        self.page = None
        self.y = TOP
        self.hindi_font = devanagari_font() if hindi else None
        self.on_new_page = None
        self._fonts = {"helv": fitz.Font("helv"), "hebo": fitz.Font("hebo"), "cour": fitz.Font("cour")}
        if self.hindi_font:
            self._fonts["deva"] = fitz.Font(fontfile=self.hindi_font)
        self._writers: dict = {}  # colour -> TextWriter for the current page (one content stream per page)

    # ------------------------------------------------------------ primitives
    def _flush(self):
        for color, tw in self._writers.items():
            tw.write_text(self.page, color=color)
        self._writers = {}

    def new_page(self):
        if self.page is not None:
            self._flush()
        self.page = self.doc.new_page(width=W, height=H)
        self.page.insert_image(fitz.Rect(0, 0, W, H), stream=watermark_png(), overlay=False)
        self.y = TOP
        self.text(LEFT, BANNER, y=26, size=6.5, color=(0.55, 0.1, 0.1))
        if self.on_new_page:
            self.on_new_page(self)
        return self.page

    def _font(self, s: str, bold: bool, mono: bool) -> str:
        if self.hindi_font and any("\u0900" <= ch <= "\u097f" for ch in s):
            return "deva"
        if mono:
            return "cour"
        return "hebo" if bold else "helv"

    def width(self, s: str, size: float = 8.5, bold=False, mono=False) -> float:
        return self._fonts[self._font(s, bold, mono)].text_length(s, fontsize=size)

    def text(self, x: float, s: str, *, y: float | None = None, size: float = 8.5, bold=False, mono=False,
             align="left", color=(0, 0, 0)):
        if self.page is None:
            self.new_page()
        y = self.y if y is None else y
        if align == "right":
            x = x - self.width(s, size, bold, mono)
        elif align == "center":
            x = x - self.width(s, size, bold, mono) / 2
        tw = self._writers.setdefault(tuple(color), fitz.TextWriter(self.page.rect))
        tw.append((x, y), s, font=self._fonts[self._font(s, bold, mono)], fontsize=size)

    def nl(self, h: float = 12.0):
        self.y += h
        if self.y > BOTTOM:
            self.new_page()

    def line(self, s: str = "", **kw):
        self.text(LEFT, s, **kw)
        self.nl(kw.get("size", 8.5) + 4)

    def heading(self, s: str, size: float = 13):
        self.text(W / 2, s, size=size, bold=True, align="center")
        self.nl(size + 8)

    def kv(self, pairs: list[tuple[str, str]], x_label: float = LEFT, x_value: float = 190, size=8.5):
        for label, value in pairs:
            self.text(x_label, label, size=size)
            self.text(x_value, value, size=size, bold=True)
            self.nl(size + 4)

    def rule(self):
        if self.page is None:
            self.new_page()
        self.page.draw_line((LEFT, self.y - 9), (RIGHT, self.y - 9), color=(0.6, 0.6, 0.6), width=0.5)

    def wrap(self, s: str, width: float, size: float) -> list[str]:
        words, lines, cur = s.split(" "), [], ""
        for w in words:
            cand = f"{cur} {w}".strip()
            if cur and self.width(cand, size) > width:
                lines.append(cur)
                cur = w
            else:
                cur = cand
        if cur:
            lines.append(cur)
        return lines or [""]

    # ------------------------------------------------------------ tables
    def table(self, cols: list[ColSpec], rows: list[list[str]], *, size: float = 8, row_h: float = 11.5,
              fonts: dict | None = None, page_footer=None, page_header=None):
        """Multi-page table; repeats the header on each page. `fonts[(row, col)] = 'cour'` overrides a cell font.
        page_footer(builder, rows_on_page_idx_last) is called before a page break (e.g. carried forward);
        page_header(builder, next_row_idx) right after the repeated header (e.g. brought forward)."""
        fonts = fonts or {}
        if self.page is None:
            self.new_page()

        def header():
            for c in cols:
                self.text(c.x1 if c.align == "right" else c.x0, c.title, size=size, bold=True, align=c.align)
            self.nl(4)
            self.rule()
            self.nl(row_h - 4)

        header()
        for i, r in enumerate(rows):
            wrapped = [self.wrap(v, c.x1 - c.x0, size) if c.wrap else [v] for v, c in zip(r, cols)]
            n = max(len(w) for w in wrapped)
            if self.y + (n - 1) * row_h > BOTTOM - 20:
                if page_footer:
                    page_footer(self, i - 1)
                self.new_page()
                header()
                if page_header:
                    page_header(self, i)
            for k in range(n):
                for j, (w, c) in enumerate(zip(wrapped, cols)):
                    if k < len(w) and w[k]:
                        f = fonts.get((i, j))
                        self.text(c.x1 if c.align == "right" else c.x0, w[k], size=size, align=c.align,
                                  mono=(f == "cour"))
                self.y += row_h
        self.nl(4)

    def finish(self, page_numbers: bool = True) -> bytes:
        self._flush()
        if page_numbers:
            n = self.doc.page_count
            for i, p in enumerate(self.doc, start=1):
                tw = fitz.TextWriter(p.rect)
                tw.append((W / 2 - 20, H - 24), f"Page {i} of {n}", font=self._fonts["helv"], fontsize=7)
                tw.write_text(p)
        self.doc.set_metadata(self.meta)
        if self.hindi_font:
            self.doc.subset_fonts()
        return self.doc.tobytes(garbage=3, deflate=True, no_new_id=True)


def incremental_update(data: bytes, info: dict[str, str]) -> bytes:
    """Append a classic incremental update that replaces the document Info dictionary (as a PDF editor would).
    Hand-written so the bytes stay deterministic."""
    import re
    tail = data[-1024:]
    prev = int(re.findall(rb"startxref\s+(\d+)", tail)[-1])
    size = int(re.findall(rb"/Size\s+(\d+)", tail)[-1])
    root = re.findall(rb"/Root\s+(\d+\s+\d+)\s+R", tail)[-1].decode()

    def esc(v: str) -> str:
        return v.replace("\\", "\\\\").replace("(", r"\(").replace(")", r"\)")

    body = "".join(f"/{k}({esc(v)})" for k, v in info.items())
    obj_off = len(data) + 1
    obj = f"\n{size} 0 obj\n<<{body}>>\nendobj\n".encode("latin-1")
    xref_off = len(data) + len(obj)
    xref = (f"xref\n0 1\n0000000000 65535 f \n{size} 1\n{obj_off:010d} 00000 n \n"
            f"trailer\n<</Size {size + 1}/Root {root} R/Info {size} 0 R/Prev {prev}>>\nstartxref\n{xref_off}\n%%EOF\n")
    return data + obj + xref.encode("latin-1")


