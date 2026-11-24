/** Document detail: extracted fields; every value opens its evidence (F-011). */
import React from "react";
import { Pressable, View } from "react-native";
import { Stack, useLocalSearchParams, useRouter } from "expo-router";
import { useAuth } from "../../../src/auth/AuthContext";
import { Badge, Button, Card, Empty, ErrorBox, H2, Loading, Money, P, Screen } from "../../../src/components/ui";
import { useQuery, useSensitiveScreen } from "../../../src/lib/hooks";
import { formatDate } from "../../../src/lib/money";
import { useTheme } from "../../../src/theme/ThemeContext";
import type { ExtractedField } from "../../../src/api/types";

function FieldValue({ f }: { f: ExtractedField }) {
  const t = useTheme();
  const router = useRouter();
  if (f.value_paise !== null) return <Money paise={f.value_paise} refType="field" refId={f.id} />;
  const text = f.value_date ? formatDate(f.value_date) : f.value_text ?? "—";
  return (
    <Pressable
      accessibilityRole="link"
      accessibilityLabel={`${text}, open evidence`}
      onPress={() => router.push({ pathname: "/evidence", params: { refType: "field", refId: f.id } })}
    >
      <P style={{ color: t.accent, fontWeight: "600" }}>{text}</P>
    </Pressable>
  );
}

export default function DocumentDetail() {
  useSensitiveScreen("document");
  const { id } = useLocalSearchParams<{ id: string }>();
  const { api } = useAuth();
  const router = useRouter();
  const doc = useQuery(() => api.documents.get(id), [id]);
  const fields = useQuery(() => api.documents.fields(id), [id]);
  const d = doc.data;

  return (
    <Screen refreshing={doc.loading || fields.loading} onRefresh={() => Promise.all([doc.reload(), fields.reload()])}>
      <Stack.Screen options={{ title: d ? d.generated_name || d.original_filename : "Document" }} />
      <ErrorBox message={doc.error} onRetry={doc.reload} />
      {d ? (
        <Card>
          <P>{d.generated_name || d.original_filename}</P>
          <View style={{ flexDirection: "row", flexWrap: "wrap", marginTop: 4 }}>
            <Badge label={d.status} />
            {d.doc_type ? <Badge label={d.doc_type} tone="muted" /> : null}
            {d.language ? <Badge label={`lang ${d.language}`} tone="muted" /> : null}
            {d.page_count ? <Badge label={`${d.page_count} page(s)`} tone="muted" /> : null}
          </View>
          {d.needs_review_count ? <P muted>{d.needs_review_count} field(s) need review</P> : null}
          {d.page_count ? (
            <Button
              title="View page 1"
              kind="ghost"
              style={{ alignSelf: "flex-start", paddingHorizontal: 0 }}
              onPress={() => router.push({ pathname: "/evidence", params: { documentId: d.id, pageNo: "1" } })}
            />
          ) : null}
        </Card>
      ) : null}
      <H2>Extracted fields</H2>
      <ErrorBox message={fields.error} onRetry={fields.reload} />
      {fields.loading && !fields.data ? <Loading /> : null}
      {fields.data && !fields.data.length ? <Empty text="No fields extracted yet." /> : null}
      {(fields.data ?? []).map((f) => (
        <Card key={f.id}>
          <View style={{ flexDirection: "row", alignItems: "center" }}>
            <View style={{ flex: 1 }}>
              <P muted>
                {f.field_key.replace(/_/g, " ")}
                {f.critical ? " · critical" : ""}
              </P>
              <FieldValue f={f} />
            </View>
            <View style={{ alignItems: "flex-end" }}>
              <Badge label={f.status} />
              <P muted style={{ fontSize: 12 }}>{Math.round(f.confidence * 100)}% conf.</P>
            </View>
          </View>
          {f.review_reason ? <P muted style={{ fontSize: 12 }}>Review: {f.review_reason}</P> : null}
          <P muted style={{ fontSize: 12 }}>
            {f.page_no ? `p.${f.page_no} · ` : ""}
            {f.extractor} {f.parser_version}
          </P>
        </Card>
      ))}
    </Screen>
  );
}
