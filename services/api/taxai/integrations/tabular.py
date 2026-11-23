"""Sandboxed readers for untrusted tabular files (run via taxai.sandbox.run).

Task names: "taxai.integrations.tabular:read_csv", "xlsx_read" (core task).
Both return {"sheets": [{"name", "rows": [[cell, ...], ...]}]}.
"""
import csv
import io

MAX_ROWS = 200000


def read_csv(data: bytes, params: dict) -> dict:
    text = data.decode(params.get("encoding") or "utf-8-sig")
    sample = text[:8192]
    delim = params.get("delimiter")
    if not delim:
        try:
            delim = csv.Sniffer().sniff(sample, delimiters=",;\t|").delimiter
        except csv.Error:
            delim = ","
    rows = []
    for r in csv.reader(io.StringIO(text), delimiter=delim):
        rows.append(r)
        if len(rows) > MAX_ROWS:
            raise ValueError("file too large")
    return {"sheets": [{"name": "csv", "rows": rows}], "delimiter": delim}
