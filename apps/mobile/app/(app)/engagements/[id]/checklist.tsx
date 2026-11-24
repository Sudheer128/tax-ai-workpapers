/** Smart missing-document checklist (F-007): missing vs received vs waived; waive needs a reason. */
import React, { useState } from "react";
import { View } from "react-native";
import { useLocalSearchParams, useRouter } from "expo-router";
import { canWrite, useAuth } from "../../../../src/auth/AuthContext";
import { Badge, Button, Card, Empty, ErrorBox, H2, Loading, P, ReasonModal, Screen } from "../../../../src/components/ui";
import { errorMessage, useQuery } from "../../../../src/lib/hooks";
import type { ChecklistItem, ChecklistStatus } from "../../../../src/api/types";

export default function Checklist() {
  const { id } = useLocalSearchParams<{ id: string }>();
  const { api, me } = useAuth();
  const router = useRouter();
  const q = useQuery(() => api.platform.checklist(id), [id]);
  const [waiving, setWaiving] = useState<ChecklistItem | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const write = canWrite(me);

  const items = q.data ?? [];
  const groups: [string, ChecklistItem[]][] = [
    ["Missing", items.filter((i) => i.status === "missing")],
    ["Received", items.filter((i) => i.status === "received")],
    ["Waived", items.filter((i) => i.status === "waived")],
  ];

  async function setStatus(item: ChecklistItem, status: ChecklistStatus, reason?: string) {
    setErr(null);
    try {
      await api.platform.updateChecklistItem(item.id, { status, waived_reason: reason ?? null });
      await q.reload();
    } catch (e) {
      setErr(errorMessage(e));
      throw e;
    }
  }

  return (
    <Screen refreshing={q.loading} onRefresh={q.reload}>
      <ErrorBox message={q.error ?? err} onRetry={q.reload} />
      {q.loading && !q.data ? <Loading /> : null}
      {q.data && !items.length ? <Empty text="No checklist for this engagement yet." /> : null}
      {items.length ? (
        <P muted>
          {groups[0][1].length} missing · {groups[1][1].length} received · {groups[2][1].length} waived
        </P>
      ) : null}
      {groups.map(([title, list]) =>
        list.length ? (
          <View key={title}>
            <H2>{title}</H2>
            {list.map((item) => (
              <Card key={item.id}>
                <View style={{ flexDirection: "row", alignItems: "flex-start" }}>
                  <P style={{ flex: 1 }}>
                    {item.label}
                    {item.required ? "  (required)" : ""}
                  </P>
                  <Badge label={item.status} />
                </View>
                {item.waived_reason ? <P muted>Waived: {item.waived_reason}</P> : null}
                <View style={{ flexDirection: "row", flexWrap: "wrap" }}>
                  {item.status === "missing" ? (
                    <Button title="Upload for this" kind="ghost" onPress={() => router.push(`/engagements/${id}/scan`)} />
                  ) : null}
                  {write && item.status !== "waived" ? <Button title="Waive" kind="ghost" onPress={() => setWaiving(item)} /> : null}
                  {write && item.status === "waived" ? (
                    <Button title="Un-waive" kind="ghost" onPress={() => setStatus(item, "missing").catch(() => {})} />
                  ) : null}
                </View>
              </Card>
            ))}
          </View>
        ) : null,
      )}
      <ReasonModal
        visible={!!waiving}
        title={`Waive "${waiving?.label ?? ""}"`}
        confirmLabel="Waive"
        onCancel={() => setWaiving(null)}
        onSubmit={async (reason) => {
          if (waiving) await setStatus(waiving, "waived", reason);
          setWaiving(null);
        }}
      />
    </Screen>
  );
}
