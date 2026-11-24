/** Exceptions list (F-024) with status filter; overdue items surfaced (F-041). */
import React, { useState } from "react";
import { Pressable, Text, View } from "react-native";
import { useLocalSearchParams, useRouter } from "expo-router";
import { useAuth } from "../../../../src/auth/AuthContext";
import { Badge, Card, Empty, ErrorBox, Loading, Money, P, Screen } from "../../../../src/components/ui";
import { useQuery, useSensitiveScreen } from "../../../../src/lib/hooks";
import { formatDate } from "../../../../src/lib/money";
import { useTheme } from "../../../../src/theme/ThemeContext";

const FILTERS = [
  { key: "open", label: "Open" },
  { key: "resolved", label: "Resolved" },
  { key: "waived", label: "Waived" },
  { key: "", label: "All" },
];

export default function Exceptions() {
  useSensitiveScreen("exceptions");
  const { id } = useLocalSearchParams<{ id: string }>();
  const { api } = useAuth();
  const t = useTheme();
  const router = useRouter();
  const [status, setStatus] = useState("open");
  const q = useQuery(() => api.recon.exceptions(id, { status: status || undefined }), [id, status]);

  return (
    <Screen refreshing={q.loading} onRefresh={q.reload}>
      <View style={{ flexDirection: "row", marginBottom: 12 }}>
        {FILTERS.map((f) => (
          <Pressable
            key={f.key || "all"}
            onPress={() => setStatus(f.key)}
            accessibilityRole="tab"
            accessibilityState={{ selected: status === f.key }}
            style={{
              paddingHorizontal: 12,
              paddingVertical: 6,
              borderRadius: 999,
              marginRight: 6,
              backgroundColor: status === f.key ? t.primary : t.card,
              borderWidth: 1,
              borderColor: status === f.key ? t.primary : t.border,
            }}
          >
            <Text style={{ color: status === f.key ? t.onPrimary : t.text }}>{f.label}</Text>
          </Pressable>
        ))}
      </View>
      <ErrorBox message={q.error} onRetry={q.reload} />
      {q.loading && !q.data ? <Loading /> : null}
      {q.data && !q.data.length ? <Empty text="No exceptions in this view." /> : null}
      {(q.data ?? []).map((x) => {
        const overdue = x.status === "open" && x.overdue;
        // One side may be missing (e.g. "missing in books"); describe the side that exists.
        const txn = x.left_txn ?? x.right_txn;
        return (
          <Card key={x.id} onPress={() => router.push({ pathname: "/exceptions/[id]", params: { id: x.id } })}>
            <View style={{ flexDirection: "row", alignItems: "flex-start" }}>
              <View style={{ flex: 1 }}>
                <P>{x.kind.replace(/_/g, " ")}</P>
                <P muted>
                  {x.recon_kind.replace(/_/g, " ")}
                  {txn ? ` · ${txn.description || formatDate(txn.txn_date)}` : ""}
                </P>
                {x.due_date ? <P muted>Due {formatDate(x.due_date)}</P> : null}
              </View>
              <View style={{ alignItems: "flex-end" }}>
                <Money paise={x.amount_paise} refType="transaction" refId={txn?.id} />
                <View style={{ flexDirection: "row", marginTop: 4 }}>
                  <Badge label={x.severity} />
                  <Badge label={overdue ? "overdue" : x.status} />
                </View>
              </View>
            </View>
          </Card>
        );
      })}
    </Screen>
  );
}
