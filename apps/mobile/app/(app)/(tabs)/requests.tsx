/** Client request portal (F-006): a client only sees requests for their own engagements. */
import React from "react";
import { View } from "react-native";
import { useRouter } from "expo-router";
import { useAuth } from "../../../src/auth/AuthContext";
import { Badge, Button, Card, Empty, ErrorBox, H2, Loading, P, Screen } from "../../../src/components/ui";
import { useQuery } from "../../../src/lib/hooks";
import { formatDate } from "../../../src/lib/money";

export default function Requests() {
  const { api } = useAuth();
  const router = useRouter();
  const q = useQuery(() => api.portal.requests(), [api]);
  return (
    <Screen refreshing={q.loading} onRefresh={q.reload}>
      <ErrorBox message={q.error} onRetry={q.reload} />
      {q.loading && !q.data ? <Loading /> : null}
      {q.data && !q.data.length ? <Empty text="Your firm has not requested any documents yet." /> : null}
      {(q.data ?? []).map((r) => (
        <Card key={r.id}>
          <View style={{ flexDirection: "row", alignItems: "flex-start" }}>
            <View style={{ flex: 1 }}>
              <H2>{r.title}</H2>
              {r.created_at ? <P muted>Requested {formatDate(r.created_at)}</P> : null}
            </View>
            {r.status ? <Badge label={r.status} /> : null}
          </View>
          {(r.items ?? []).map((i) => (
            <View key={i.id} style={{ flexDirection: "row", alignItems: "center", marginVertical: 2 }}>
              <P style={{ flex: 1 }}>• {i.label}</P>
              <Badge label={i.status} />
            </View>
          ))}
          {!r.items?.length && r.checklist_item_ids.length ? <P muted>{r.checklist_item_ids.length} document(s) requested</P> : null}
          <View style={{ flexDirection: "row", flexWrap: "wrap", gap: 8 }}>
            <Button title="Scan / upload" onPress={() => router.push(`/engagements/${r.engagement_id}/scan`)} />
            <Button title="Checklist" kind="secondary" onPress={() => router.push(`/engagements/${r.engagement_id}/checklist`)} />
          </View>
        </Card>
      ))}
    </Screen>
  );
}
