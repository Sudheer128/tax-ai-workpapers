/**
 * Multipart upload with progress (F-003, F-005). fetch() has no upload progress in React Native,
 * so this uses XMLHttpRequest. One request per file so a failure never loses files that already
 * went up, and each failed file can be retried on its own.
 */
import { Platform } from "react-native";
import { ApiError, type Http } from "./client";
import type { UploadFileResult, UploadResponse, UploadSource, UUID } from "./types";

export interface LocalFile {
  uri: string;
  name: string;
  mime: string;
}

export interface UploadOptions {
  engagementId: UUID;
  file: LocalFile;
  source: UploadSource;
  entityId?: UUID;
  /**
   * F-016 language hint for multilingual OCR (ISO 639-1, e.g. "hi"). Contract assumption: sent as an
   * extra multipart field `language_hint`; the current backend ignores unknown fields.
   */
  languageHint?: string;
  onProgress?: (fraction: number) => void;
}

export class NetworkError extends Error {}

export async function uploadOne(http: Http, o: UploadOptions): Promise<UploadFileResult> {
  const form = new FormData();
  if (Platform.OS === "web") {
    const blob = await (await fetch(o.file.uri)).blob();
    form.append("files", new File([blob], o.file.name, { type: o.file.mime }));
  } else {
    // React Native's FormData accepts {uri, name, type} file descriptors.
    form.append("files", { uri: o.file.uri, name: o.file.name, type: o.file.mime } as unknown as Blob);
  }
  form.append("source", o.source);
  if (o.entityId) form.append("entity_id", o.entityId);
  if (o.languageHint) form.append("language_hint", o.languageHint);

  const target = http.url(`/engagements/${o.engagementId}/documents`);
  const headers = http.authHeaders();

  const res = await new Promise<UploadResponse>((resolve, reject) => {
    const xhr = new XMLHttpRequest();
    xhr.open("POST", target);
    for (const [k, v] of Object.entries(headers)) xhr.setRequestHeader(k, v);
    xhr.setRequestHeader("Accept", "application/json");
    xhr.upload.onprogress = (e) => {
      if (e.lengthComputable && e.total > 0) o.onProgress?.(e.loaded / e.total);
    };
    xhr.onerror = () => reject(new NetworkError("Network error. Check your connection and retry."));
    xhr.ontimeout = () => reject(new NetworkError("Upload timed out. Retry."));
    xhr.onload = () => {
      let body: unknown;
      try {
        body = JSON.parse(xhr.responseText);
      } catch {
        body = undefined;
      }
      if (xhr.status >= 200 && xhr.status < 300) resolve(body as UploadResponse);
      else {
        const detail = (body as { detail?: unknown } | undefined)?.detail;
        if (xhr.status === 401) http.notifyUnauthorized(typeof detail === "string" ? detail : "");
        reject(new ApiError(xhr.status, detail));
      }
    };
    xhr.timeout = 5 * 60_000;
    xhr.send(form);
  });
  const r = res?.results?.[0];
  if (!r) throw new ApiError(500, "empty upload response");
  return r;
}
