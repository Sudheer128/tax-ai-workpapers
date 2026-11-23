/**
 * Authenticated binary access without leaving unencrypted copies on the device.
 *  - loadImageDataUri: page images for the evidence viewer are fetched with the bearer token and
 *    held in memory as a data URI (no disk cache; RN's Image cache is bypassed).
 *  - downloadAndShare: exports (xlsx / binder) must be a file to hand to the OS share sheet, so they
 *    go to the temp dir and are deleted as soon as the share sheet closes.
 */
import { Platform } from "react-native";
import { File } from "expo-file-system";
import * as Sharing from "expo-sharing";
import type { Http } from "../api/client";
import { safeDelete, tempFile } from "./tempfiles";

function blobToDataUri(blob: Blob): Promise<string> {
  return new Promise((resolve, reject) => {
    const r = new FileReader();
    r.onerror = () => reject(new Error("could not read image"));
    r.onload = () => resolve(String(r.result));
    r.readAsDataURL(blob);
  });
}

/** `pathOrUrl` may be an API path ("/documents/..") or an absolute URL returned by the API. */
export function resolveApiUrl(http: Http, pathOrUrl: string): string {
  if (/^https?:\/\//.test(pathOrUrl)) return pathOrUrl;
  if (pathOrUrl.startsWith("/v1/")) return http.baseUrl.replace(/\/v1$/, "") + pathOrUrl;
  return http.baseUrl + (pathOrUrl.startsWith("/") ? pathOrUrl : `/${pathOrUrl}`);
}

export async function loadImageDataUri(http: Http, pathOrUrl: string): Promise<string> {
  const res = await fetch(resolveApiUrl(http, pathOrUrl), {
    headers: { ...http.authHeaders(), "Cache-Control": "no-store" },
    credentials: "omit",
  });
  if (res.status === 401) http.notifyUnauthorized("");
  if (!res.ok) throw new Error(`Page image unavailable (${res.status})`);
  return blobToDataUri(await res.blob());
}

export async function downloadAndShare(
  http: Http,
  path: string,
  filename: string,
  mimeType: string,
): Promise<void> {
  const url = resolveApiUrl(http, path);
  if (Platform.OS === "web") {
    const res = await fetch(url, { headers: http.authHeaders(), credentials: "omit" });
    if (!res.ok) throw new Error(`Download failed (${res.status})`);
    const href = URL.createObjectURL(await res.blob());
    const a = document.createElement("a");
    a.href = href;
    a.download = filename;
    a.click();
    setTimeout(() => URL.revokeObjectURL(href), 10_000);
    return;
  }
  const dest = tempFile(filename);
  let downloaded: string | null = null;
  try {
    downloaded = (await File.downloadFileAsync(url, dest, { headers: http.authHeaders() })).uri;
    if (!(await Sharing.isAvailableAsync())) throw new Error("Sharing is not available on this device");
    await Sharing.shareAsync(downloaded, { mimeType, dialogTitle: filename, UTI: utiFor(mimeType) });
  } finally {
    const uri = downloaded ?? dest.uri;
    // Android target apps may read the shared file shortly after the chooser closes, so give them a
    // minute there; purgeTemp() on next start is the backstop if the app is killed first.
    if (Platform.OS === "android") setTimeout(() => safeDelete(uri), 60_000);
    else safeDelete(uri);
  }
}

function utiFor(mime: string): string | undefined {
  if (mime === "application/pdf") return "com.adobe.pdf";
  if (mime.includes("spreadsheet")) return "org.openxmlformats.spreadsheetml.sheet";
  return undefined;
}
