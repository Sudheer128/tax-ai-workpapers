/**
 * Workpaper review (F-039 maker-checker): prepared → in_review → approved | rejected (→ submit again).
 * Submit (write), approve or reject with reason (approve permission). Server-side separation-of-duties
 * errors (403 "four-eyes is enabled: the preparer cannot approve their own ...") and 409 blocking
 * reasons (`ApiError.reasons`) are shown verbatim. Download / share the xlsx (F-023) and the PDF
 * binder (F-027) via the OS share sheet. The DRAFT / APPROVED label comes from the server.
 */
import React, { useState } from "react";
import { View } from "react-native";
import { Stack, useLocalSearchParams, useRouter } from "expo-router";
import { canApprove, canWrite, useAuth } from "../../../src/auth/AuthContext";
import { ApiError } from "../../../src/api/client";
import { Badge, Button, Card, ErrorBox, H2, Loading, P, ReasonModal, Screen } from "../../../src/components/ui";
import { errorMessage, useQuery, useSensitiveScreen } from "../../../src/lib/hooks";
import { downloadAndShare, XLSX_MIME } from "../../../src/lib/files";
import { formatDate } from "../../../src/lib/money";
import { useTheme } from "../../../src/theme/ThemeContext";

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
  const isAuthor =
    !!w && !!me && (w.prepared_by === me.user.id || w.reviews.some((r) => r.action === "submitted" && r.actor_id === me.user.id));
  const lastReject = w ? [...w.reviews].reverse().find((r) => r.action === "rejected") : undefined;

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
        ? downloadAndShare(api, `/workpapers/${w.id}/xlsx`, `${w.template_code}-v${w.version}.xlsx`, XLSX_MIME)
        : downloadAndShare(api, `/workpapers/${w.id}/binder`, `${w.template_code}-v${w.version}-binder.pdf`, "application/pdf"),
    );
  }

  return (
    <Screen refreshing={q.loading} onRefresh={q.reload}>
      <Stack.Screen options={{ title: w ? w.template_code.replace(/_/g, " ") : "Workpaper" }} />
      <ErrorBox message={q.error} onRetry={q.reload} />
      {!w && q.loading ? <Loading /> : null}
      {w ? (
        <>
          <Card>
            <View style={{ flexDirection: "row", flexWrap: "wrap" }}>
              <Badge label={w.label} />
              <Badge label={w.status} />
              {fourEyes ? <Badge label="four-eyes on" tone="muted" /> : null}
              {w.manifest.verification && !w.manifest.verification.ok ? <Badge label="formula check failed" tone="danger" /> : null}
            </View>
            <P muted>
              Template {w.template_code} v{w.template_version} · version {w.version} · generated {formatDate(w.created_at)}
            </P>
            {w.submitted_at ? <P muted>Submitted {formatDate(w.submitted_at)}</P> : null}
            {w.approved_at ? <P muted>Approved {formatDate(w.approved_at)}</P> : null}
            {w.status === "rejected" && lastReject?.reason ? <P style={{ color: t.danger }}>Rejected: {lastReject.reason}</P> : null}
            {fourEyes && isAuthor && w.status === "in_review" ? (
              <P muted>You prepared this workpaper, so another reviewer must approve it.</P>
            ) : null}
          </Card>

          {err ? (
            <View accessibilityRole="alert">
              <ErrorBox message={err.message} />
              {err.reasons.map((r, i) => (
                <P key={i} style={{ color: t.danger }}>
                  • {r}
                </P>
              ))}
            </View>
          ) : null}

          <H2>Review</H2>
          <View style={{ flexDirection: "row", flexWrap: "wrap", gap: 8 }}>
            {canWrite(me) && (w.status === "prepared" || w.status === "rejected" || w.status === "draft") ? (
              <Button title="Submit for review" busy={busy === "submit"} onPress={() => act("submit", () => api.workpapers.submit(w.id))} />
            ) : null}
            {canApprove(me) && w.status === "in_review" ? (
              <>
                <Button title="Approve" busy={busy === "approve"} onPress={() => act("approve", () => api.workpapers.approve(w.id))} />
                <Button title="Reject" kind="danger" onPress={() => setRejecting(true)} />
              </>
            ) : null}
          </View>
          {w.reviews.length ? (
            <Card>
              {w.reviews.map((r, i) => (
                <P key={i} muted style={{ fontSize: 13 }}>
                  {formatDate(r.at)} · {r.action}
                  {r.reason ? `: ${r.reason}` : ""}
                </P>
              ))}
            </Card>
          ) : null}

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
