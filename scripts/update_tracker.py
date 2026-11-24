"""Write an updated copy of the product tracker (the original Excel is never modified).

- Fixes Dashboard formulas (MVP P0 completion/remaining used whole-backlog cells; fixed ranges).
- Fixes cross-sheet feature-ID mis-links (renumbering drift).
- Sets build status per feature and QA results with automated-test evidence.

Usage: python scripts/update_tracker.py <source.xlsx> <dest.xlsx> <status.json>
status.json: {"features": {"F-001": {"status": "In Review", "pct": 90, "sprint": "P6", "evidence": "..."}},
              "qa": {"T-001": {"result": "Pass", "evidence": "tests/test_foundation.py::..."}}}
Note: openpyxl drops the '% Done' data-bar extension formatting; values are unaffected.
"""
import json
import sys

import openpyxl

ID_FIXES = {
    ("Roadmap & Sprints", "SPR-02"): ("F-056", "F-057"),
    ("Organic Growth Experiments", "G-01"): ("F-058", "F-059"),
    ("Organic Growth Experiments", "G-02"): ("F-060", "F-061"),
    ("Organic Growth Experiments", "G-03"): ("F-061", "F-062"),
    ("Organic Growth Experiments", "G-05"): ("F-064", "F-063"),
    ("Organic Growth Experiments", "G-06"): ("F-059", "F-060"),
    ("USP & Growth", "U-06"): ("F-064", "F-063"),
}


def main(src: str, dst: str, status_path: str) -> None:
    wb = openpyxl.load_workbook(src)
    status = json.load(open(status_path, encoding="utf-8"))

    d = wb["Dashboard"]
    d["A6"] = "=COUNTA('Feature Backlog'!A2:A166)"
    d["C6"] = "=COUNTIF('Feature Backlog'!N2:N166,\"Done\")"
    d["E6"] = "=COUNTIF('Feature Backlog'!N2:N166,\"In Progress\")"
    d["G6"] = "=COUNTIF('Feature Backlog'!N2:N166,\"Blocked\")"
    d["A10"] = "=COUNTIFS('Feature Backlog'!C2:C166,\"MVP\",'Feature Backlog'!D2:D166,\"P0\")"
    d["C10"] = ("=COUNTIFS('Feature Backlog'!C2:C166,\"MVP\",'Feature Backlog'!D2:D166,\"P0\","
                "'Feature Backlog'!N2:N166,\"Done\")")
    d["E10"] = "=IFERROR(C10/A10,0)"  # was C6/A6 (whole backlog)
    d["G10"] = "=A10-C10"             # was A6-C6

    for (sheet, row_id), (old, new) in ID_FIXES.items():
        ws = wb[sheet]
        for row in ws.iter_rows(min_row=2):
            if row[0].value == row_id:
                for c in row:
                    if isinstance(c.value, str) and old in c.value:
                        c.value = c.value.replace(old, new)

    fb = wb["Feature Backlog"]
    for row in fb.iter_rows(min_row=2):
        fid = row[0].value
        s = status.get("features", {}).get(fid)
        if not s:
            continue
        row[13].value = s["status"]          # N Status
        row[14].value = s.get("owner", "Claude (build) / Sunith (review)")  # O Owner
        row[15].value = s.get("pct", 0)      # P % Done
        row[16].value = s.get("sprint")      # Q Sprint
        row[17].value = s.get("start", "2026-11-23")  # R Start
        if s.get("evidence"):
            row[19].value = (row[19].value + " | " if row[19].value else "") + s["evidence"]  # T Source URL/evidence

    qa = wb["QA Acceptance & UAT"]
    for row in qa.iter_rows(min_row=2):
        s = status.get("qa", {}).get(row[0].value)
        if s:
            row[7].value = s["result"]                    # H Result
            row[8].value = s.get("tester", "Automated (synthetic data)")  # I Tester
            row[9].value = s.get("evidence")              # J Defect Link / evidence

    wb.save(dst)
    print("written", dst)


if __name__ == "__main__":
    main(*sys.argv[1:4])
