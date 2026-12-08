/**
 * Upload queue with per-file progress and retry (F-003, F-005). Files are uploaded one request at a
 * time; a failure leaves every already-uploaded file in place and only failed files are retried.
 * Temp copies are deleted as soon as their upload succeeds.
 */
import React, { useCallback, useEffect, useRef, useState } from "react";
import { View } from "react-native";
import { useAuth } from "../auth/AuthContext";
import { ApiError } from "../api/client";
import { isNetworkError, uploadOne, type LocalFile } from "../api/upload";
import type { DocSource, Document } from "../api/types";
import { safeDelete } from "../lib/tempfiles";
import { useTheme } from "../theme/ThemeContext";
import { Badge, Button, Card, P } from "./ui";

export interface QueueItem {
  key: string;
  file: LocalFile;
  /** Local files to delete once this item has uploaded (captures, combined PDF...). */
  cleanup: string[];
  status: "queued" | "uploading" | "done" | "rejected" | "failed";
  progress: number;
  error?: string;
  document?: Document;
}

export function useUploadQueue(engagementId: string, source: DocSource) {
  const { api } = useAuth();
  const [items, setItems] = useState<QueueItem[]>([]);
  const itemsRef = useRef(items);
  itemsRef.current = items;
  const running = useRef(false);

  const patch = (key: string, p: Partial<QueueItem>) =>
    setItems((xs) => xs.map((x) => (x.key === key ? { ...x, ...p } : x)));

  const run = useCallback(async () => {
    if (running.current) return;
    running.current = true;
    try {
      for (;;) {
        const next = itemsRef.current.find((x) => x.status === "queued");
        if (!next) break;
        patch(next.key, { status: "uploading", progress: 0, error: undefined });
        itemsRef.current = itemsRef.current.map((x) => (x.key === next.key ? { ...x, status: "uploading" } : x));
        try {
          const r = await uploadOne(api, {
            engagementId,
            file: next.file,
            source,
            onProgress: (f) => patch(next.key, { progress: f }),
          });
          if (r.ok) {
            next.cleanup.forEach(safeDelete);
            patch(next.key, { status: "done", progress: 1, document: r.document });
          } else {
            // Server refused the file (virus/MIME/size): retrying the same bytes will not help.
            patch(next.key, { status: "rejected", error: r.error ?? "rejected by server" });
          }
        } catch (e) {
          const msg = isNetworkError(e)
            ? "Network error. Check your connection and retry."
            : e instanceof ApiError && e.status === 428
              ? "Confirm this client's data consent on the engagement's Documents page (web), then retry."
              : e instanceof ApiError
              ? `${e.message} (${e.status})`
              : String(e);
          patch(next.key, { status: "failed", error: msg });
          if (e instanceof ApiError && e.status === 401) break;
        }
      }
    } finally {
      running.current = false;
    }
  }, [api, engagementId, source]);

  const enqueue = useCallback(
    (add: Omit<QueueItem, "status" | "progress">[]) => {
      const fresh = add.map((a) => ({ ...a, status: "queued" as const, progress: 0 }));
      itemsRef.current = [...itemsRef.current, ...fresh];
      setItems(itemsRef.current);
      setTimeout(() => void run(), 0);
    },
    [run],
  );

  const retryFailed = useCallback(() => {
    itemsRef.current = itemsRef.current.map((x) => (x.status === "failed" ? { ...x, status: "queued", progress: 0 } : x));
    setItems(itemsRef.current);
    setTimeout(() => void run(), 0);
  }, [run]);

  // Leaving the screen: never leave document copies behind, even for files that failed to upload.
  useEffect(() => () => itemsRef.current.forEach((x) => x.cleanup.forEach(safeDelete)), []);

  return { items, enqueue, retryFailed };
}

export function UploadQueueView({ items, onRetry }: { items: QueueItem[]; onRetry: () => void }) {
  const t = useTheme();
  if (!items.length) return null;
  const failed = items.filter((x) => x.status === "failed").length;
  const done = items.filter((x) => x.status === "done").length;
  return (
    <Card>
      <P>
        Uploaded {done} of {items.length}
        {failed ? ` · ${failed} failed (already-uploaded files are kept)` : ""}
      </P>
      {items.map((x) => (
        <View key={x.key} style={{ marginVertical: 6 }}>
          <View style={{ flexDirection: "row", alignItems: "center" }}>
            <P style={{ flex: 1 }}>{x.file.name}</P>
            <Badge label={x.document ? x.document.status : x.status} />
          </View>
          {x.status === "uploading" || x.status === "done" ? (
            <View
              style={{ height: 6, backgroundColor: t.border, borderRadius: 3, overflow: "hidden" }}
              accessibilityRole="progressbar"
              accessibilityValue={{ min: 0, max: 100, now: Math.round(x.progress * 100) }}
            >
              <View style={{ width: `${Math.round(x.progress * 100)}%`, height: 6, backgroundColor: t.success }} />
            </View>
          ) : null}
          {x.error ? <P style={{ color: t.danger, fontSize: 13 }}>{x.error}</P> : null}
          {x.document?.status === "duplicate" ? <P muted>Same file already uploaded; a reviewer will resolve it.</P> : null}
        </View>
      ))}
      {failed ? <Button title={`Retry ${failed} failed`} onPress={onRetry} /> : null}
    </Card>
  );
}
