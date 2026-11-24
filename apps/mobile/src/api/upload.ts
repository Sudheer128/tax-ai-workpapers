/**
 * Upload one local file to an engagement (F-003, F-005). The shared client posts the multipart form
 * with XMLHttpRequest, so upload progress works in React Native. One request per file, so a failure
 * never loses files that already went up and each failed file can be retried on its own.
 */
import { Platform } from "react-native";
import type { UploadFile } from "@taxai/shared-ts";
import { ApiError, type Api } from "./client";
import type { DocSource, UploadResult, UUID } from "./types";

export interface LocalFile {
  uri: string;
  name: string;
  mime: string;
}

export interface UploadOptions {
  engagementId: UUID;
  file: LocalFile;
  /** "mobile" for camera/picker uploads, "share" for files shared into the app. */
  source: DocSource;
  entityId?: UUID;
  onProgress?: (fraction: number) => void;
}

/** React Native FormData takes `{uri, name, type}`; react-native-web needs a real Blob. */
async function toUploadFile(f: LocalFile): Promise<UploadFile> {
  if (Platform.OS === "web") {
    const blob = await (await fetch(f.uri)).blob();
    return new File([blob], f.name, { type: f.mime });
  }
  return { uri: f.uri, name: f.name, type: f.mime };
}

export async function uploadOne(api: Api, o: UploadOptions): Promise<UploadResult> {
  const file = await toUploadFile(o.file);
  const res = await api.documents.upload(o.engagementId, file, o.file.name, {
    source: o.source,
    entityId: o.entityId,
    onProgress: o.onProgress,
  });
  const r = res?.results?.[0];
  if (!r) throw new ApiError(500, "empty upload response");
  return r;
}

/** Status 0 = the request never reached the server (offline, timeout): safe to retry. */
export function isNetworkError(e: unknown): boolean {
  return e instanceof ApiError && e.status === 0;
}
