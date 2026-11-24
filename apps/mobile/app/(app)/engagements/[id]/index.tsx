import React from "react";
import { View } from "react-native";
import { Stack, useLocalSearchParams, useRouter, type Href } from "expo-router";
import { canWrite, isStaff, useAuth } from "../../../../src/auth/AuthContext";
import { Badge, Button, Card, Empty, ErrorBox, H1, H2, Loading, P, Screen } from "../../../../src/components/ui";
import { useQuery, useSensitiveScreen } from "../../../../src/lib/hooks";
import { formatBytes, formatDate } from "../../../../src/lib/money";

export default function EngagementDetail() {
  useSensitiveScreen("engagement");
  const { id } = useLocalSearchParams<{ id: string }>();
  const { api, me } = useAuth();
  const router = useRouter();
  const staff = isStaff(me);

  const eng = useQuery(() => api.engagements.get(id), [id]);
  const docs = useQuery(() => api.documents.list(id), [id]);
  const comp = useQuery(() => (staff ? api.workpapers.completeness(id) : Promise.resolve(null)), [id, staff]);

  const go = (p: string) => router.push(`/engagements/${id}/${p}` as Href);
  const reload = () => Promise.all([eng.reload(), docs.reload(), comp.reload()]);

  const e = eng.data;
  return (
    <Screen refreshing={eng.loading || docs.loading} onRefresh={reload}>
      <Stack.Screen options={{ title: e?.name ?? "Engagement" }} />
      <ErrorBox message={eng.error} onRetry={eng.reload} />
      {!e && eng.loading ? <Loading /> : null}
      {e ? (
        <Card>
          <H1>{e.name}</H1>
          <View style={{ flexDirection: "row", flexWrap: "wrap" }}>
            <Badge label={e.status} />
            <Badge label={`FY ${e.financial_year}`} tone="muted" />
            <Badge label={e.tax_law === "ITA2025" ? "ITA 2025 (tax year)" : "ITA 1961"} tone="muted" />
          </View>
          {comp.data ? (
            <>
              <P>
                Completeness {comp.data.score}/100
                {comp.data.capped ? ` (capped from ${comp.data.raw_score})` : ""}
              </P>
              <P muted>
                {comp.data.components.missing.length} required document(s) missing · {comp.data.components.unreviewed} field(s) unreviewed
              </P>
              {comp.data.components.critical_gaps.map((g, i) => (
                <P key={i} muted style={{ fontSize: 13 }}>
                  • {g.detail}
                </P>
              ))}
            </>
          ) : null}
        </Card>
      ) : null}

      <H2>Actions</H2>
      <View style={{ flexDirection: "row", flexWrap: "wrap", gap: 8, marginBottom: 12 }}>
        <Button title="Scan / upload" onPress={() => go("scan")} />
        <Button title="Checklist" kind="secondary" onPress={() => go("checklist")} />
        {staff ? (
          <>
            <Button title="Exceptions" kind="secondary" onPress={() => go("exceptions")} />
            <Button title="Workpapers" kind="secondary" onPress={() => go("workpapers")} />
            <Button title="Ask documents" kind="secondary" onPress={() => go("ask")} />
            <Button title="AI coding" kind="secondary" onPress={() => go("coding")} />
            <Button title="Tasks" kind="secondary" onPress={() => go("tasks")} />
            <Button
              title="Comments"
              kind="secondary"
              onPress={() => router.push({ pathname: "/comments", params: { refType: "engagement", refId: id } })}
            />
          </>
        ) : null}
      </View>

      <H2>Documents</H2>
      <ErrorBox message={docs.error} onRetry={docs.reload} />
      {docs.data && docs.data.length === 0 ? <Empty text="No documents yet. Scan or share files to upload." /> : null}
      {(docs.data ?? []).map((d) => (
        <Card key={d.id} onPress={staff ? () => router.push({ pathname: "/documents/[id]", params: { id: d.id } }) : undefined}>
          <View style={{ flexDirection: "row", alignItems: "flex-start" }}>
            <View style={{ flex: 1 }}>
              <P>{d.generated_name || d.original_filename}</P>
              <P muted>
                {(!d.doc_type || d.doc_type === "unknown" ? "type pending" : d.doc_type).replace(/_/g, " ")} · {formatBytes(d.size_bytes)} · {d.source} · {formatDate(d.created_at)}
              </P>
              {d.error ? <P style={{ color: "#B3261E" }}>{d.error}</P> : null}
              {d.quality_flags.length ? <P muted>Quality: {d.quality_flags.map((f) => f.replace(/_/g, " ")).join("; ")}</P> : null}
            </View>
            <Badge label={d.status} />
          </View>
          {d.status === "failed" && canWrite(me) ? (
            <Button
              title="Retry processing"
              kind="secondary"
              onPress={async () => {
                await api.documents.retry(d.id).catch(() => {});
                await docs.reload();
              }}
            />
          ) : null}
        </Card>
      ))}
    </Screen>
  );
}
