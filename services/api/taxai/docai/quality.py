"""AI-09 document quality assessor: blank pages, rotation, low resolution, blur, missing pages.

Every issue carries a human-readable `reason` (shown to the user, AI-09 safety requirement) and
whether it should hold the document for review. Metrics come from `sandboxed.analyze`.
Thresholds are deliberately simple and documented; see docs/open-items/docai.md for calibration.
"""
import re

from taxai.docai.fields import ascii_digits

BLANK_INK = 0.003          # share of dark pixels below which a text-less page is blank
BLUR_SHARPNESS = 0.20      # edge sharpness (0..1) below which a scanned page is called blurred
MIN_SCAN_DPI = 120         # embedded scan resolution
MIN_IMAGE_PX = 800         # shorter side of a photo/scan image in pixels
# Row transitions / column transitions for "text lines run vertically". Upright text gives a ratio
# of about 0.3-0.8 and 90°-rotated text 1.25-3.5 across 60-200 dpi in our fixtures; 180° is not detectable.
ROTATION_RATIO = 1.2

_PAGE_OF = re.compile(r"(?:Page|Pg\.?|पृष्ठ|पान)\s*(\d{1,4})\s*(?:of|/|का|पैकी)\s*(\d{1,4})", re.I)


def _issue(code, page_no, reason, needs_review, **metric):
    return {"code": code, "page_no": page_no, "reason": reason, "needs_review": needs_review, "metric": metric}


def assess(analysis: dict) -> list[dict]:
    pages = analysis.get("pages") or []
    issues: list[dict] = []
    blank = []
    for p in pages:
        n, m = p["page_no"], p.get("metrics") or {}
        has_text = bool(p.get("words"))
        ink = m.get("ink_ratio")
        if not has_text and ink is not None and ink < BLANK_INK:
            blank.append(n)
            issues.append(_issue("blank_page", n, f"Page {n} appears to be blank.", False, ink_ratio=ink))
            continue
        rot = p.get("rotation") or 0
        if rot:
            issues.append(_issue("rotated", n, f"Page {n} is stored rotated by {rot}°; check that it reads the right way up.",
                                 False, rotation=rot))
        elif (p.get("rotated_text_ratio") or 0) > 0.5:
            issues.append(_issue("rotated", n, f"Most text on page {n} runs sideways; the page may be rotated.",
                                 False, rotated_text_ratio=p["rotated_text_ratio"]))
        elif p.get("scanned") and m:
            rt, ct = m.get("row_trans", 0), m.get("col_trans", 0)
            if rt >= 6 and rt > ROTATION_RATIO * max(ct, 1):
                issues.append(_issue("rotated", n, f"Page {n} looks rotated by 90° (text lines run vertically); "
                                     "please rotate or rescan it so text can be read reliably.", True,
                                     row_transitions=rt, col_transitions=ct))
        if p.get("scanned"):
            px = min(p.get("px_width") or 10 ** 6, p.get("px_height") or 10 ** 6)
            dpi = p.get("image_dpi")
            if p.get("source") == "image" and px < MIN_IMAGE_PX:
                issues.append(_issue("low_resolution", n, f"Image is only {p['px_width']}×{p['px_height']} pixels; "
                                     f"text may be unreadable. Please rescan at 200 dpi or higher.", True,
                                     px_width=p.get("px_width"), px_height=p.get("px_height")))
            elif p.get("source") == "pdf" and dpi is not None and dpi < MIN_SCAN_DPI:
                issues.append(_issue("low_resolution", n, f"Page {n} was scanned at about {dpi:.0f} dpi; text may be "
                                     "unreadable. Please rescan at 200 dpi or higher.", True, dpi=dpi))
            sharp = m.get("sharpness")
            if sharp is not None and (ink or 0) >= BLANK_INK and sharp < BLUR_SHARPNESS:
                issues.append(_issue("blurred", n, f"Page {n} looks blurred (sharpness {sharp:.2f}, expected at least "
                                     f"{BLUR_SHARPNESS:.2f}); please rescan or retake the photo.", True, sharpness=sharp))
    if pages and len(blank) == len(pages):
        issues.append(_issue("all_blank", None, "Every page appears to be blank; please check the upload.", True))
    issues += missing_pages(pages, analysis.get("page_count") or len(pages))
    return issues


def missing_pages(pages: list[dict], page_count: int) -> list[dict]:
    """'Page x of y' labels that skip numbers or declare more pages than the file contains."""
    seen, declared = set(), set()
    for p in pages:
        for m in _PAGE_OF.finditer(ascii_digits(p.get("text") or "")):
            x, y = int(m.group(1)), int(m.group(2))
            if 0 < x <= y <= 5000:
                seen.add(x)
                declared.add(y)
    if not seen or len(declared) != 1:
        return []
    total = declared.pop()
    missing = sorted(set(range(1, total + 1)) - seen)
    if not missing and total == page_count:
        return []
    shown = ", ".join(map(str, missing[:20])) + ("…" if len(missing) > 20 else "")
    if missing:
        reason = (f"Page numbering says {total} pages but page(s) {shown} are missing from this file "
                  f"({page_count} page(s) received). Please upload the complete document.")
    else:
        reason = f"Page numbering says {total} pages but the file has {page_count}; please check for extra or missing pages."
    return [_issue("missing_pages", None, reason, True, declared_total=total, found=sorted(seen), page_count=page_count)]
