/**
 * Exception detail (F-024): both sides with tappable amounts (F-011), AI explanation labelled
 * "AI draft" (F-032), resolve/waive with a mandatory reason, reopen, comments (F-042).
 */
import React, { useState } from "react";
import { Pressable, Text, View } from "react-native";
import { Stack, useLocalSearchParams, useRouter } from "expo-router";
import { canWrite, useAuth } from "../../../src/auth/AuthContext";
import { AIDraftLabel, Badge, Button, Card, ErrorBox, H2, Loading, Money, P, ReasonModal, Screen } from "../../../src/components/ui";
import { errorMessage, useQuery, useSensitiveScreen } from "../../../src/lib/hooks";
import { formatDate, isOverdue } from "../../../src/lib/money";
import { useTheme } from "../../../src/theme/ThemeContext";
import type { AiExplanation, Transaction } from "../../../src/api/types";

const DISPOSITIONS = [
  { key: "matched", label: "Matched manually" },
  { key: "timing_difference", label: "Timing difference" },
  { key: "adjusted", label: "Adjustment booked" },
  { key: "not_applicable", label: "Not applicable" },
];

function TxnCard({ title, txn }: { title: string; txn: Transaction | null }) {
  if (!txn) {
    return (
      <Card>
        <P muted>{title}: no matching entry</P>
      </Card>
    );
  }
  return (
    <Card>
      <P muted>{title}{txn.source_kind ? ` · ${txn.source_kind}` : ""}</P>
      <View style={{ flexDirection: "row", alignItems: "center" }}>
        <View style={{ flex: 1 }}>
          <P>{txn.description ?? "—"}</P>
          <P muted>{formatDate((txn.txn_date ?? txn.date) as string | null)}</P>
        </View>
        <Money paise={txn.amount_paise} refType="transaction" refId={txn.id} />
      </View>
    </Card>
  );
}

export default function ExceptionDetail() {
  useSensitiveScreen("exception");
  const { id } = useLocalSearchParams<{ id: string }>();
  const { api, me } = useAuth();
  const t = useTheme();
  const router = useRouter();
  const q = useQuery(() => api.exceptions.get(id), [id]);
  const [mode, setMode] = useState<"resolve" | "waive" | null>(null);
  const [disposition, setDisposition] = useState(DISPOSITIONS[0].key);
  const [matchTxn, setMatchTxn] = useState<string | undefined>(undefined);
  const [explaining, setExplaining] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const x = q.data;
  const write = canWrite(me);

  async function explain() {
    setExplaining(true);
    setErr(null);
    try {
      const r = await api.exceptions.explain(id);
      const exp: AiExplanation = "ai_explanation" in r ? r.ai_explanation : r;
      if (x) q.setData({ ...x, ai_explanation: exp });
    } catch (e) {
      setErr(errorMessage(e));
    } finally {
      setExplaining(false);
    }
  }

  return (
    <Screen refreshing={q.loading} onRefresh={q.reload}>
      <Stack.Screen options={{ title: x ? x.kind.replace(/_/g, " ") : "Exception" }} />
      <ErrorBox message={q.error ?? err} onRetry={q.reload} />
      {!x && q.loading ? <Loading /> : null}
      {x ? (
        <>
          <Card>
            <View style={{ flexDirection: "row", alignItems: "center", justifyContent: "space-between" }}>
              <Money paise={x.amount_paise} refType="transaction" refId={x.left_txn?.id ?? x.right_txn?.id} style={{ fontSize: 22 }} />
              <View style={{ flexDirection: "row" }}>
                <Badge label={x.severity} />
                <Badge label={x.status} />
              </View>
            </View>
            {x.due_date ? (
              <P style={{ color: x.status === "open" && isOverdue(x.due_date) ? t.danger : t.muted }}>
                Due {formatDate(x.due_date)}{x.status === "open" && isOverdue(x.due_date) ? " · overdue" : ""}
              </P>
            ) : null}
            {x.disposition ? <P>Disposition: {x.disposition.replace(/_/g, " ")}</P> : null}
            {x.reason ? <P muted>Reason: {x.reason}</P> : null}
            {x.resolved_at ? <P muted>Closed {formatDate(x.resolved_at)}</P> : null}
          </Card>

          <TxnCard title="Left" txn={x.left_txn} />
          <TxnCard title="Right" txn={x.right_txn} />

          {x.candidates.length ? (
            <>
              <H2>Possible matches</H2>
              {x.candidates.map((c) => (
                <TxnCard key={c.id} title="Candidate" txn={c} />
              ))}
            </>
          ) : null}

          <H2>Explanation</H2>
          <Card>
            {x.ai_explanation ? (
              <>
                <AIDraftLabel />
                <P>{x.ai_explanation.text}</P>
                {x.ai_explanation.hypotheses?.length ? (
                  <>
                    <P muted>Possible causes:</P>
                    {x.ai_explanation.hypotheses.map((h, i) => <P key={i}>• {h}</P>)}
                  </>
                ) : null}
                {x.ai_explanation.next_evidence?.length ? (
                  <>
                    <P muted>Evidence to ask for:</P>
                    {x.ai_explanation.next_evidence.map((h, i) => <P key={i}>• {h}</P>)}
                  </>
                ) : null}
              </>
            ) : (
              <P muted>No explanation yet.</P>
            )}
            {write ? <Button title={x.ai_explanation ? "Regenerate AI draft" : "Explain with AI"} kind="secondary" busy={explaining} onPress={explain} /> : null}
          </Card>

          {write ? (
            <View style={{ flexDirection: "row", flexWrap: "wrap", gap: 8 }}>
              {x.status === "open" ? (
                <>
                  <Button title="Resolve" onPress={() => setMode("resolve")} />
                  <Button title="Waive" kind="secondary" onPress={() => setMode("waive")} />
                </>
              ) : (
                <Button
                  title="Reopen"
                  kind="secondary"
                  onPress={async () => {
                    try {
                      await api.exceptions.reopen(id);
                      await q.reload();
                    } catch (e) {
                      setErr(errorMessage(e));
                    }
                  }}
                />
              )}
              <Button
                title="Comments"
                kind="secondary"
                onPress={() => router.push({ pathname: "/comments", params: { refType: "exception", refId: id } })}
              />
            </View>
          ) : null}

          <ReasonModal
            visible={mode !== null}
            title={mode === "resolve" ? "Resolve exception" : "Waive exception"}
            confirmLabel={mode === "resolve" ? "Resolve" : "Waive"}
            onCancel={() => setMode(null)}
            extra={
              mode === "resolve" ? (
                <View style={{ marginBottom: 8 }}>
                  <P muted>Disposition</P>
                  <View style={{ flexDirection: "row", flexWrap: "wrap" }}>
                    {DISPOSITIONS.map((d) => (
                      <Pressable
                        key={d.key}
                        onPress={() => setDisposition(d.key)}
                        accessibilityRole="radio"
                        accessibilityState={{ selected: disposition === d.key }}
                        style={{
                          borderWidth: 1,
                          borderColor: disposition === d.key ? t.primary : t.border,
                          backgroundColor: disposition === d.key ? t.primary : t.card,
                          borderRadius: 999,
                          paddingHorizontal: 10,
                          paddingVertical: 5,
                          margin: 3,
                        }}
                      >
                        <Text style={{ color: disposition === d.key ? t.onPrimary : t.text }}>{d.label}</Text>
                      </Pressable>
                    ))}
                  </View>
                  {disposition === "matched" && x.candidates.length ? (
                    <>
                      <P muted>Match to candidate</P>
                      {x.candidates.map((c) => (
                        <Pressable key={c.id} onPress={() => setMatchTxn(c.id)} accessibilityRole="radio" accessibilityState={{ selected: matchTxn === c.id }}>
                          <P style={{ color: matchTxn === c.id ? t.primary : t.text }}>
                            {matchTxn === c.id ? "◉" : "○"} {c.description ?? c.id}
                          </P>
                        </Pressable>
                      ))}
                    </>
                  ) : null}
                </View>
              ) : null
            }
            onSubmit={async (reason) => {
              const r =
                mode === "resolve"
                  ? await api.exceptions.resolve(id, disposition, reason, disposition === "matched" ? matchTxn : undefined)
                  : await api.exceptions.waive(id, reason);
              void r;
              setMode(null);
              await q.reload();
            }}
          />
        </>
      ) : null}
    </Screen>
  );
}
