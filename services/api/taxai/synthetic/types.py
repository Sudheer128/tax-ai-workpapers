from dataclasses import dataclass, field

WATERMARK = "SYNTHETIC SAMPLE - NOT A REAL DOCUMENT"


@dataclass
class SyntheticFile:
    filename: str
    data: bytes
    doc_type: str
    truth: dict = field(default_factory=dict)

    @property
    def mime(self) -> str:
        ext = self.filename.rsplit(".", 1)[-1].lower()
        return {"pdf": "application/pdf", "csv": "text/csv", "json": "application/json", "txt": "text/plain",
                "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"}.get(ext, "application/octet-stream")


def xlsx_bytes(wb) -> bytes:
    """Deterministic workbook bytes (fixed core-properties timestamps)."""
    import io
    import zipfile
    from datetime import datetime
    wb.properties.created = datetime(2026, 4, 1, 9, 0, 0)
    wb.properties.modified = datetime(2026, 4, 1, 9, 0, 0)
    wb.properties.creator = "taxai.synthetic"
    wb.properties.title = WATERMARK
    buf = io.BytesIO()
    wb.save(buf)
    # Re-zip with fixed timestamps so identical content gives identical bytes.
    src = zipfile.ZipFile(io.BytesIO(buf.getvalue()))
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for info in src.infolist():
            zi = zipfile.ZipInfo(info.filename, date_time=(2026, 4, 1, 9, 0, 0))
            zi.compress_type = zipfile.ZIP_DEFLATED
            data = src.read(info.filename)
            if info.filename == "docProps/core.xml":
                import re
                data = re.sub(rb"<dcterms:modified[^>]*>[^<]*</dcterms:modified>",
                              b'<dcterms:modified xsi:type="dcterms:W3CDTF">2026-04-01T09:00:00Z</dcterms:modified>', data)
            z.writestr(zi, data)
    return out.getvalue()


def csv_bytes(rows: list[list]) -> bytes:
    import csv
    import io
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\n")
    for r in rows:
        w.writerow(r)
    return buf.getvalue().encode("utf-8")
