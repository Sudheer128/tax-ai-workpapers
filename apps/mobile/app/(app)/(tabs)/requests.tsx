/** Client request portal (F-006): a client only sees requests for their own engagements. */
import React from "react";
import { View } from "react-native";
import { useRouter } from "expo-router";
import { useAuth } from "../../../src/auth/AuthContext";
import { Badge, Button, Card, Empty, ErrorBox, H2, Loading, P, Screen } from "../../../src/components/ui";
import { useQuery } from "../../../src/lib/hooks";
import { formatDate, isOverdue } from "../../../src/lib/money";
import { useTheme } from "../../../src/theme/ThemeContext";

export default function Requests() {
  const { api } = useAuth();
  const t = useTheme();
  const router = useRouter();
  const q = useQuery(() => api.platform.portalRequests(), [api]);
  return (
    <Screen refreshing={q.loading} onRefresh={q.reload}>
      <ErrorBox message={q.error} onRetry={q.reload} />
      {q.loading && !q.data ? <Loading /> : null}
      {q.data && !q.data.length ? <Empty text="Your firm has not requested any documents yet." /> : null}
      {(q.data ?? []).map((r) => {
        const late = r.status === "open" && isOverdue(r.due_date);
        return (
          <Card key={r.id}>
            <View style={{ flexDirection: "row", alignItems: "flex-start" }}>
              <View style={{ flex: 1 }}>
                <H2>{r.title}</H2>
                <P muted>Requested {formatDate(r.created_at)}</P>
                {r.due_date ? (
                  <P style={{ color: late ? t.danger : t.muted }}>
                    Due {formatDate(r.due_date)}
                    {late ? " · overdue" : ""}
                  </P>
                ) : null}
              </View>
              <Badge label={r.status} />
            </View>
            {r.message ? <P>{r.message}</P> : null}
            {r.items.map((i) => (
              <View key={i.id} style={{ flexDirection: "row", alignItems: "center", marginVertical: 2 }}>
                <P style={{ flex: 1 }}>
                  • {i.label}
                  {i.required ? " (required)" : ""}
                </P>
                <Badge label={i.status} />
              </View>
            ))}
            <View style={{ flexDirection: "row", flexWrap: "wrap", gap: 8 }}>
              <Button title="Scan / upload" onPress={() => router.push(`/engagements/${r.engagement_id}/scan`)} />
              <Button title="Checklist" kind="secondary" onPress={() => router.push(`/engagements/${r.engagement_id}/checklist`)} />
            </View>
          </Card>
        );
      })}
    </Screen>
  );
}
