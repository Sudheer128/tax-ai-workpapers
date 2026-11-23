/**
 * Workpaper review (F-039 maker-checker): submit, approve or reject with reason. Server-side
 * separation-of-duties errors (e.g. self-approval blocked under four-eyes) are shown verbatim.
 * Download / share the xlsx (F-023) and the PDF binder (F-027) via the OS share sheet.
 */
import React, { useState } from "react";
import { View } from "react-native";
import { Stack, useLocalSearchParams, useRouter } from "expo-router";
import { canReview, canWrite, useAuth } from "../../../src/auth/AuthContext";
import { ApiError } from "../../../src/api/client";
import { Badge, Button, Card, ErrorBox, H2, Loading, P, ReasonModal, Screen } from "../../../src/components/ui";
import { errorMessage, useQuery, useSensitiveScreen } from "../../../src/lib/hooks";
import { downloadAndShare } from "../../../src/lib/files";
import { useTheme } from "../../../src/theme/ThemeContext";

const XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet";

export default function WorkpaperDetail() {
  useSensitiveScreen("workpaper");
  const { id } = useLocalSearchParams<{ id: string }>();
  const { api, me } = useAuth();
  const t = useTheme();
  const router = useRouter();
  const q = useQuery(() => api.workpapers.get(id), [id]);
  const [busy, setBusy] = useState<string | null>(null);
  const [err, setErr] = useState<{ message: string; reasons: string[] } | null>(null);
  const [rejecting, setRejecting] = useState(false);
  const w = q.data;
  const fourEyes = me?.firm.settings.four_eyes !== false;
  const isAuthor = !!w && !!me && (w.submitted_by === me.user.id || w.created_by === me.user.id);

  async function act(name: string, fn: () => Promise<unknown>) {
    setBusy(name);
    setErr(null);
    try {
      await fn();
      await q.reload();
    } catch (e) {
      setErr({ message: errorMessage(e), reasons: e instanceof ApiError ? e.reasons : [] });
    } finally {
      setBusy(null);
    }
  }

  async function share(kind: "xlsx" | "binder") {
    if (!w) return;
    await act(kind, () =>
      kind === "xlsx"
        ? downloadAndShare(api.http, api.workpapers.xlsxPath(w.id), `${w.template_code}.xlsx`, XLSX)
        : downloadAndShare(api.http, api.workpapers.binderPath(w.id), `${w.template_code}-binder.pdf`, "application/pdf"),
    );
  }

  return (
    <Screen refreshing={q.loading} onRefresh={q.reload}>
      <Stack.Screen options={{ title: w?.template_code ?? "Workpaper" }} />
      <ErrorBox message={q.error} onRetry={q.reload} />
      {!w && q.loading ? <Loading /> : null}
      {w ? (
        <>
          <Card>
            <View style={{ flexDirection: "row", flexWrap: "wrap" }}>
              <Badge label={w.status} />
              {w.stale ? <Badge label="stale: inputs changed" tone="warning" /> : null}
              {fourEyes ? <Badge label="four-eyes on" tone="muted" /> : null}
            </View>
            {w.reject_reason ? <P style={{ color: t.danger }}>Rejected: {w.reject_reason}</P> : null}
            {fourEyes && isAuthor && w.status === "in_review" ? (
              <P muted>You prepared this workpaper, so another reviewer must approve it.</P>
            ) : null}
          </Card>

          {err ? (
            <View accessibilityRole="alert">
              <ErrorBox message={err.message} />
              {err.reasons.map((r, i) => (
                <P key={i} style={{ color: t.danger }}>• {r}</P>
              ))}
            </View>
          ) : null}

          <H2>Review</H2>
          <View style={{ flexDirection: "row", flexWrap: "wrap", gap: 8 }}>
            {canWrite(me) && (w.status === "draft" || w.status === "rejected") ? (
              <Button title="Submit for review" busy={busy === "submit"} onPress={() => act("submit", () => api.workpapers.submit(w.id))} />
            ) : null}
            {canReview(me) && w.status === "in_review" ? (
              <>
                <Button title="Approve" busy={busy === "approve"} onPress={() => act("approve", () => api.workpapers.approve(w.id))} />
                <Button title="Reject" kind="danger" onPress={() => setRejecting(true)} />
              </>
            ) : null}
          </View>

          <H2>Download & share</H2>
          <View style={{ flexDirection: "row", flexWrap: "wrap", gap: 8 }}>
            <Button title="Excel workpaper (.xlsx)" kind="secondary" busy={busy === "xlsx"} onPress={() => share("xlsx")} />
            <Button title="PDF binder" kind="secondary" busy={busy === "binder"} onPress={() => share("binder")} />
          </View>
          <P muted style={{ fontSize: 12, marginTop: 4 }}>
            Files are passed to the share sheet and deleted from the phone right after.
          </P>
          <Button
            title="Comments"
            kind="ghost"
            onPress={() => router.push({ pathname: "/comments", params: { refType: "workpaper", refId: w.id } })}
          />
          <ReasonModal
            visible={rejecting}
            title="Reject workpaper"
            confirmLabel="Reject"
            onCancel={() => setRejecting(false)}
            onSubmit={async (reason) => {
              try {
                await api.workpapers.reject(w.id, reason);
              } catch (e) {
                throw new Error(e instanceof ApiError && e.reasons.length ? `${e.message}: ${e.reasons.join("; ")}` : errorMessage(e));
              }
              setRejecting(false);
              await q.reload();
            }}
          />
        </>
      ) : null}
    </Screen>
  );
}
