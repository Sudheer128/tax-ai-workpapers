/**
 * Outbox (F-043): client follow-ups, often drafted by AI. Nothing is sent without a human approving
 * it here; this screen only approves (sending is a separate, explicit step on the server/web).
 */
import React, { useState } from "react";
import { View } from "react-native";
import { canWrite, useAuth } from "../../../src/auth/AuthContext";
import { AIDraftLabel, Badge, Button, Card, Empty, ErrorBox, Loading, P, Screen } from "../../../src/components/ui";
import { errorMessage, useQuery, useSensitiveScreen } from "../../../src/lib/hooks";
import { formatDate } from "../../../src/lib/money";
import { useTheme } from "../../../src/theme/ThemeContext";

export default function Outbox() {
  useSensitiveScreen("outbox");
  const { api, me } = useAuth();
  const t = useTheme();
  const q = useQuery(() => api.platform.outbox(), [api]);
  const [busy, setBusy] = useState<string | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const allowed = canWrite(me);

  return (
    <Screen refreshing={q.loading} onRefresh={q.reload}>
      <ErrorBox message={q.error ?? err} onRetry={q.reload} />
      {q.loading && !q.data ? <Loading /> : null}
      {q.data && !q.data.length ? <Empty text="No messages waiting." /> : null}
      {(q.data ?? []).map((m) => (
        <Card key={m.id}>
          <View style={{ flexDirection: "row", alignItems: "center", justifyContent: "space-between" }}>
            {m.drafted_by_ai ? <AIDraftLabel /> : <View />}
            <View style={{ flexDirection: "row" }}>
              <Badge label={m.channel} tone="muted" />
              <Badge label={m.status} />
            </View>
          </View>
          <P muted>To: {m.recipient}</P>
          {m.subject ? <P style={{ fontWeight: "600" }}>{m.subject}</P> : null}
          <P>{m.body}</P>
          {m.last_error ? <P style={{ color: t.danger, fontSize: 13 }}>Last send failed: {m.last_error}</P> : null}
          <P muted style={{ fontSize: 12 }}>
            {formatDate(m.created_at)}
            {m.sent_at ? ` · sent ${formatDate(m.sent_at)}` : ""}
          </P>
          {m.status === "draft" && allowed ? (
            <Button
              title="Approve draft"
              busy={busy === m.id}
              onPress={async () => {
                setBusy(m.id);
                setErr(null);
                try {
                  await api.platform.approveOutbox(m.id);
                  await q.reload();
                } catch (e) {
                  setErr(errorMessage(e));
                } finally {
                  setBusy(null);
                }
              }}
            />
          ) : null}
        </Card>
      ))}
    </Screen>
  );
}
