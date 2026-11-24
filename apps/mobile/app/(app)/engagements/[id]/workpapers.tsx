import React from "react";
import { View } from "react-native";
import { useLocalSearchParams, useRouter } from "expo-router";
import { useAuth } from "../../../../src/auth/AuthContext";
import { Badge, Card, Empty, ErrorBox, H2, Loading, P, Screen } from "../../../../src/components/ui";
import { useQuery } from "../../../../src/lib/hooks";
import { formatDate } from "../../../../src/lib/money";

export default function Workpapers() {
  const { id } = useLocalSearchParams<{ id: string }>();
  const { api } = useAuth();
  const router = useRouter();
  const q = useQuery(() => api.workpapers.list(id), [id]);
  return (
    <Screen refreshing={q.loading} onRefresh={q.reload}>
      <ErrorBox message={q.error} onRetry={q.reload} />
      {q.loading && !q.data ? <Loading /> : null}
      {q.data && !q.data.length ? <Empty text="No workpapers yet. Generate them from the web app." /> : null}
      {(q.data ?? []).map((w) => (
        <Card key={w.id} onPress={() => router.push({ pathname: "/workpapers/[id]", params: { id: w.id } })}>
          <View style={{ flexDirection: "row", alignItems: "flex-start" }}>
            <View style={{ flex: 1 }}>
              <H2>{w.template_code.replace(/_/g, " ")}</H2>
              <P muted>
                template v{w.template_version} · version {w.version} · {formatDate(w.created_at)}
              </P>
            </View>
            <Badge label={w.label} />
            <Badge label={w.status} />
          </View>
        </Card>
      ))}
    </Screen>
  );
}
