"""Upload validation and malware scanning (F-053).

Order: size -> magic-byte type sniffing (extension must agree) -> format-specific
structural checks (active PDF content, macro workbooks, zip bombs) -> ClamAV.
Parsing of untrusted files happens later in a separate subprocess (sandbox.py).
"""
import io
import socket
import struct
import zipfile

from taxai.config import get_settings

ALLOWED = {
    "pdf": "application/pdf",
    "png": "image/png",
    "jpg": "image/jpeg",
    "jpeg": "image/jpeg",
    "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    "csv": "text/csv",
    "json": "application/json",
    "txt": "text/plain",
    "xml": "application/xml",
}

PDF_ACTIVE = [b"/JavaScript", b"/JS ", b"/JS(", b"/Launch", b"/EmbeddedFile", b"/RichMedia", b"/XFA"]
EICAR = b"X5O!P%@AP[4\\PZX54(P^)7CC)7}$EICAR-STANDARD-ANTIVIRUS-TEST-FILE!"


class ScanError(Exception):
    pass


def sniff(data: bytes, filename: str) -> str:
    ext = filename.rsplit(".", 1)[-1].lower() if "." in filename else ""
    if ext not in ALLOWED:
        raise ScanError(f"file type .{ext or '?'} not allowed")
    head = data[:8]
    kind = None
    if head.startswith(b"%PDF-"):
        kind = "pdf"
    elif head.startswith(b"\x89PNG\r\n\x1a\n"):
        kind = "png"
    elif head.startswith(b"\xff\xd8\xff"):
        kind = "jpg"
    elif head.startswith(b"PK\x03\x04"):
        kind = "xlsx"
    else:
        if b"\x00" in data[:4096]:
            raise ScanError("binary content not recognised")
        try:
            data[:65536].decode("utf-8-sig")
        except UnicodeDecodeError:
            raise ScanError("text file is not valid UTF-8")
        kind = "text"
    expected = {"jpeg": "jpg", "csv": "text", "json": "text", "txt": "text", "xml": "text"}.get(ext, ext)
    if kind != expected:
        raise ScanError(f"content does not match extension .{ext}")
    return ALLOWED[ext]


def structural_checks(data: bytes, mime: str) -> list[str]:
    """Returns warnings; raises ScanError for unsafe content."""
    warnings: list[str] = []
    if mime == "application/pdf":
        for marker in PDF_ACTIVE:
            if marker in data:
                raise ScanError(f"PDF contains active content ({marker.decode().strip()})")
        if b"/Encrypt" in data:
            raise ScanError("password-protected PDFs are not supported; upload an unlocked copy")
    if mime.endswith("spreadsheetml.sheet"):
        try:
            z = zipfile.ZipFile(io.BytesIO(data))
        except zipfile.BadZipFile:
            raise ScanError("corrupt workbook")
        names = z.namelist()
        if any(n.lower().endswith("vbaproject.bin") for n in names):
            raise ScanError("macro-enabled workbooks are not allowed")
        total = sum(i.file_size for i in z.infolist())
        if total > 200 * 1024 * 1024 or (len(data) and total / len(data) > 150):
            raise ScanError("workbook expands too much (possible zip bomb)")
        if "[Content_Types].xml" not in names:
            raise ScanError("not a valid xlsx workbook")
    return warnings


def clamav_scan(data: bytes) -> str | None:
    """Returns a signature name if infected, None if clean. Raises OSError if clamd unreachable."""
    s = get_settings()
    with socket.create_connection((s.clamav_host, s.clamav_port), timeout=30) as sock:
        sock.sendall(b"zINSTREAM\0")
        for i in range(0, len(data), 1 << 16):
            chunk = data[i:i + (1 << 16)]
            sock.sendall(struct.pack("!L", len(chunk)) + chunk)
        sock.sendall(struct.pack("!L", 0))
        resp = sock.recv(4096).decode(errors="replace").strip("\0\n ")
    if resp.endswith("OK"):
        return None
    if "FOUND" in resp:
        return resp.split(":", 1)[-1].replace("FOUND", "").strip()
    raise OSError(f"clamd error: {resp}")


def scan(data: bytes, filename: str) -> tuple[str, list[str]]:
    """Full validation for an upload. Returns (mime, warnings) or raises ScanError."""
    s = get_settings()
    if len(data) == 0:
        raise ScanError("empty file")
    if len(data) > s.max_upload_mb * 1024 * 1024:
        raise ScanError(f"file larger than {s.max_upload_mb} MB")
    if EICAR in data:
        raise ScanError("malware detected (EICAR test signature)")
    mime = sniff(data, filename)
    warnings = structural_checks(data, mime)
    try:
        sig = clamav_scan(data)
        if sig:
            raise ScanError(f"malware detected ({sig})")
    except OSError:
        if s.clamav_required:
            raise ScanError("virus scanner unavailable; upload held")
        warnings.append("virus scanner unavailable in this environment; structural checks only")
    return mime, warnings
