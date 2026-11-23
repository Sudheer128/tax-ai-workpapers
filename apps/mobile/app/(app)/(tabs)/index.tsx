import React, { useMemo, useState } from "react";
import { View } from "react-native";
import { useRouter } from "expo-router";
import { useAuth } from "../../../src/auth/AuthContext";
import { Badge, Card, Empty, ErrorBox, H2, Input, Loading, P, Screen } from "../../../src/components/ui";
import { useQuery } from "../../../src/lib/hooks";
import { formatDate } from "../../../src/lib/money";

export default function Engagements() {
  const { api, me } = useAuth();
  const router = useRouter();
  const [q, setQ] = useState("");
  const data = useQuery(async () => {
    const [engagements, clients] = await Promise.all([api.engagements.list(), api.clients.list().catch(() => [])]);
    return { engagements, clients: new Map(clients.map((c) => [c.id, c.name])) };
  }, [api, me?.firm.id]);

  const list = useMemo(() => {
    const all = data.data?.engagements ?? [];
    const needle = q.trim().toLowerCase();
    if (!needle) return all;
    return all.filter((e) =>
      [e.name, e.financial_year, e.status, data.data?.clients.get(e.client_id) ?? ""].some((x) => x.toLowerCase().includes(needle)),
    );
  }, [data.data, q]);

  return (
    <Screen refreshing={data.loading} onRefresh={data.reload}>
      {me?.firm.is_demo ? <Badge label="demo firm · synthetic data" tone="accent" /> : null}
      <Input placeholder="Search engagements" value={q} onChangeText={setQ} accessibilityLabel="Search engagements" />
      <ErrorBox message={data.error} onRetry={data.reload} />
      {data.loading && !data.data ? <Loading /> : null}
      {data.data && list.length === 0 ? <Empty text="No engagements yet." /> : null}
      {list.map((e) => (
        <Card key={e.id} onPress={() => router.push({ pathname: "/engagements/[id]", params: { id: e.id } })}>
          <View style={{ flexDirection: "row", justifyContent: "space-between", alignItems: "flex-start" }}>
            <View style={{ flex: 1 }}>
              <H2>{e.name}</H2>
              <P muted>
                {data.data?.clients.get(e.client_id) ?? "Client"} · FY {e.financial_year} · {e.engagement_type.replace(/_/g, " ")}
              </P>
              <P muted>
                {e.tax_law === "ITA2025" ? "Income-tax Act 2025" : "Income-tax Act 1961"} · created {formatDate(e.created_at)}
              </P>
            </View>
            <Badge label={e.status} />
          </View>
        </Card>
      ))}
    </Screen>
  );
}
