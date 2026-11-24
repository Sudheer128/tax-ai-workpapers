/**
 * Authenticated binary access without leaving unencrypted copies on the device.
 *  - loadImageDataUri: page images for the evidence viewer (`Evidence.image_url`, a server-relative
 *    "/v1/..." URL) are fetched by the shared client with the bearer token and held in memory as a
 *    data URI (no disk cache; RN's Image cache is bypassed).
 *  - downloadAndShare: exports (xlsx / binder / demo workbook) must be a file to hand to the OS share
 *    sheet, so they go to the temp dir and are deleted as soon as the share sheet closes.
 */
import { Platform } from "react-native";
import { File } from "expo-file-system";
import * as Sharing from "expo-sharing";
import { ApiError, type Api } from "../api/client";
import { safeDelete, tempFile } from "./tempfiles";

export const XLSX_MIME = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet";

function blobToDataUri(blob: Blob): Promise<string> {
  return new Promise((resolve, reject) => {
    const r = new FileReader();
    r.onerror = () => reject(new Error("could not read image"));
    r.onload = () => resolve(String(r.result));
    r.readAsDataURL(blob);
  });
}

/** `pathOrUrl`: an API path ("/documents/..."), a server-relative "/v1/..." URL or an absolute URL. */
export async function loadImageDataUri(api: Api, pathOrUrl: string): Promise<string> {
  const { blob } = await api.download(pathOrUrl);
  return blobToDataUri(blob);
}

export async function downloadAndShare(api: Api, path: string, filename: string, mimeType: string): Promise<void> {
  if (Platform.OS === "web") {
    const { blob } = await api.download(path);
    const href = URL.createObjectURL(blob);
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
    try {
      downloaded = (await File.downloadFileAsync(api.url(path), dest, { headers: await api.authHeaders() })).uri;
    } catch (e) {
      // expo-file-system reports HTTP errors as a plain Error; fetch the status for a useful message.
      const probe = await api.raw("GET", path, { headers: { Accept: "*/*" } }).then(() => null, (err: unknown) => err);
      if (probe instanceof ApiError) throw probe;
      throw e;
    }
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
