/**
 * Share-sheet intake (F-008 mobile): files shared into the app from WhatsApp, email, Files etc.
 * The user picks the engagement explicitly (never silently assigned), then the files are uploaded
 * with source="share". Shared copies are deleted after upload.
 */
import React, { useEffect, useMemo, useState } from "react";
import { View } from "react-native";
import { useRouter } from "expo-router";
import { useShareIntentContext } from "expo-share-intent";
import { useAuth } from "../../src/auth/AuthContext";
import { Badge, Button, Card, Empty, ErrorBox, H2, Loading, P, Screen } from "../../src/components/ui";
import { LanguagePicker, useCaptureLanguage } from "../../src/components/LanguagePicker";
import { UploadQueueView, useUploadQueue } from "../../src/components/UploadQueue";
import { useQuery, useSensitiveScreen } from "../../src/lib/hooks";
import { formatBytes } from "../../src/lib/money";
import { safeDelete } from "../../src/lib/tempfiles";

const ACCEPTED = /^(application\/pdf|image\/(jpeg|png)|text\/csv|application\/vnd\.(openxmlformats-officedocument\.spreadsheetml\.sheet|ms-excel))$/;

function toFileUri(path: string) {
  return path.startsWith("file:") || path.startsWith("content:") ? path : `file://${path}`;
}

export default function ShareIntake() {
  useSensitiveScreen("share");
  const { api } = useAuth();
  const router = useRouter();
  const { shareIntent, hasShareIntent, resetShareIntent, error } = useShareIntentContext();
  const engagements = useQuery(() => api.engagements.list(), [api], { refetchOnFocus: false });
  const [engagementId, setEngagementId] = useState<string | null>(null);
  const [lang, setLang] = useCaptureLanguage();
  const queue = useUploadQueue(engagementId ?? "", "share", lang || undefined);
  const [started, setStarted] = useState(false);

  // Snapshot the shared files so a reset does not clear the list mid-upload.
  const [files] = useState(() => (shareIntent.files ?? []).map((f) => ({ ...f, uri: toFileUri(f.path) })));
  const accepted = useMemo(() => files.filter((f) => ACCEPTED.test(f.mimeType)), [files]);
  const skipped = files.length - accepted.length;

  useEffect(() => {
    if (engagements.data?.length === 1 && !engagementId) setEngagementId(engagements.data[0].id);
  }, [engagements.data, engagementId]);

  function upload() {
    if (!engagementId) return;
    setStarted(true);
    queue.enqueue(
      accepted.map((f, i) => ({
        key: `share_${i}_${f.fileName}`,
        file: { uri: f.uri, name: f.fileName || `shared_${i + 1}`, mime: f.mimeType },
        cleanup: [f.uri],
      })),
    );
    resetShareIntent();
  }

  function discard() {
    files.forEach((f) => safeDelete(f.uri));
    resetShareIntent();
    router.back();
  }

  const allDone = started && queue.items.length > 0 && queue.items.every((x) => x.status === "done" || x.status === "rejected");

  return (
    <Screen>
      <ErrorBox message={error} />
      {!hasShareIntent && !started && !files.length ? <Empty text="Nothing was shared." /> : null}
      {files.length ? (
        <Card>
          <H2>
            {files.length} shared file{files.length > 1 ? "s" : ""}
          </H2>
          {files.map((f, i) => (
            <View key={i} style={{ flexDirection: "row", alignItems: "center", marginVertical: 2 }}>
              <P style={{ flex: 1 }}>{f.fileName}</P>
              {f.size ? <P muted>{formatBytes(f.size)}</P> : null}
              {!ACCEPTED.test(f.mimeType) ? <Badge label="unsupported" tone="danger" /> : null}
            </View>
          ))}
          {skipped ? <P muted>{skipped} file(s) are not PDF, JPG, PNG, XLSX or CSV and will be skipped.</P> : null}
          {shareIntent.text && !files.length ? <P muted>Only text was shared; there is no document to upload.</P> : null}
        </Card>
      ) : null}

      {!started && accepted.length ? (
        <>
          <H2>Which engagement are these for?</H2>
          <ErrorBox message={engagements.error} onRetry={engagements.reload} />
          {engagements.loading ? <Loading /> : null}
          {(engagements.data ?? []).map((e) => (
            <Button
              key={e.id}
              title={`${e.name} · FY ${e.financial_year}`}
              kind={engagementId === e.id ? "primary" : "secondary"}
              onPress={() => setEngagementId(e.id)}
            />
          ))}
          <Card>
            <LanguagePicker value={lang} onChange={setLang} />
          </Card>
          <Button title={`Upload ${accepted.length} file(s)`} disabled={!engagementId} onPress={upload} />
          <Button title="Discard" kind="ghost" onPress={discard} />
        </>
      ) : null}

      <UploadQueueView items={queue.items} onRetry={queue.retryFailed} />
      {allDone && engagementId ? (
        <Button title="Open engagement" onPress={() => router.replace({ pathname: "/engagements/[id]", params: { id: engagementId } })} />
      ) : null}
    </Screen>
  );
}
