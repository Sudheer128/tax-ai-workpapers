"""Cloud source adapters (F-008): Google Drive v3 and Microsoft Graph (Outlook mail attachments).

Both use the *user's* OAuth access token obtained in the browser (Google Picker with the non-sensitive
`drive.file` scope; MSAL with delegated `Mail.Read`). Tokens are used for the single request and never stored.
"""
import base64
from dataclasses import dataclass

from taxai.integrations.config import http_client, integ_settings

GOOGLE_EXPORTS = {  # Google-native files must be exported to a format the upload scanner accepts
    "application/vnd.google-apps.spreadsheet": ("application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", "xlsx"),
    "application/vnd.google-apps.document": ("application/pdf", "pdf"),
    "application/vnd.google-apps.presentation": ("application/pdf", "pdf"),
}
MAX_BYTES = 50 * 1024 * 1024


class SourceError(Exception):
    pass


@dataclass
class RemoteFile:
    external_ref: str
    filename: str
    data: bytes
    context_text: str = ""  # email subject/body used for wrong-client detection


def _check(r, what: str):
    if r.status_code == 401:
        raise SourceError(f"{what}: access token rejected (401); ask the user to reconnect")
    if r.status_code == 403:
        raise SourceError(f"{what}: permission denied (403)")
    if r.status_code == 404:
        raise SourceError(f"{what}: not found (404)")
    if r.status_code >= 400:
        raise SourceError(f"{what}: HTTP {r.status_code}")


class DriveAdapter:
    def __init__(self, access_token: str):
        self.h = {"Authorization": f"Bearer {access_token}"}
        self.base = integ_settings().google_drive_api_url.rstrip("/")

    def fetch(self, file_id: str) -> RemoteFile:
        with http_client(60) as c:
            r = c.get(f"{self.base}/files/{file_id}", headers=self.h,
                      params={"fields": "id,name,mimeType,size,md5Checksum,trashed", "supportsAllDrives": "true"})
            _check(r, f"drive file {file_id}")
            meta = r.json()
            if meta.get("trashed"):
                raise SourceError(f"drive file {file_id} is in the trash")
            name, mime = meta.get("name") or file_id, meta.get("mimeType", "")
            if mime in GOOGLE_EXPORTS:
                target, ext = GOOGLE_EXPORTS[mime]
                r = c.get(f"{self.base}/files/{file_id}/export", headers=self.h, params={"mimeType": target})
                name = name if name.lower().endswith("." + ext) else f"{name}.{ext}"
            elif mime.startswith("application/vnd.google-apps."):
                raise SourceError(f"Google file type {mime} cannot be imported")
            else:
                if int(meta.get("size") or 0) > MAX_BYTES:
                    raise SourceError(f"drive file {file_id} is larger than 50 MB")
                r = c.get(f"{self.base}/files/{file_id}", headers=self.h,
                          params={"alt": "media", "supportsAllDrives": "true"})
            _check(r, f"drive file {file_id} download")
            return RemoteFile(f"drive:{file_id}", name, r.content)


class GraphMailAdapter:
    def __init__(self, access_token: str):
        self.h = {"Authorization": f"Bearer {access_token}"}
        self.base = integ_settings().graph_api_url.rstrip("/")

    def fetch(self, message_id: str, attachment_ids: list[str] | None = None) -> list[RemoteFile]:
        with http_client(60) as c:
            r = c.get(f"{self.base}/me/messages/{message_id}", headers=self.h,
                      params={"$select": "id,subject,bodyPreview,from,hasAttachments"})
            _check(r, f"message {message_id}")
            msg = r.json()
            context = f"{msg.get('subject') or ''}\n{msg.get('bodyPreview') or ''}"
            r = c.get(f"{self.base}/me/messages/{message_id}/attachments", headers=self.h)
            _check(r, f"message {message_id} attachments")
            out = []
            for a in r.json().get("value", []):
                if a.get("@odata.type") != "#microsoft.graph.fileAttachment":
                    continue  # item/reference attachments (links, embedded mails) are not files
                if attachment_ids and a["id"] not in attachment_ids:
                    continue
                if a.get("contentBytes"):
                    data = base64.b64decode(a["contentBytes"])
                else:  # large attachments omit contentBytes; fetch the raw value
                    rr = c.get(f"{self.base}/me/messages/{message_id}/attachments/{a['id']}/$value", headers=self.h)
                    _check(rr, f"attachment {a['id']}")
                    data = rr.content
                out.append(RemoteFile(f"outlook:{message_id}:{a['id']}", a.get("name") or "attachment", data, context))
            return out
