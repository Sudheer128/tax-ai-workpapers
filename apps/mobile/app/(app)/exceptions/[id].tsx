/**
 * Exception detail (F-024): both sides (`left_txn` / `right_txn`, full transactions) with tappable
 * amounts (F-011), ranked candidates, the engine's deterministic `explanation`, the AI explanation
 * (`ai_explanation`, always labelled "AI draft", F-032), resolve with a disposition from
 * GET /exception-dispositions and a mandatory reason, waive (reason), reopen, comments (F-042).
 */
import React, { useState } from "react";
import { Pressable, Text, View } from "react-native";
import { Stack, useLocalSearchParams, useRouter } from "expo-router";
import { canReview, canWrite, useAuth } from "../../../src/auth/AuthContext";
import { AIDraftLabel, Badge, Button, Card, ErrorBox, H2, Loading, Money, P, ReasonModal, Screen } from "../../../src/components/ui";
import { errorMessage, useQuery, useSensitiveScreen } from "../../../src/lib/hooks";
import { formatDate, formatPaise } from "../../../src/lib/money";
import { useTheme } from "../../../src/theme/ThemeContext";
import type { AICitation, Candidate, Transaction } from "../../../src/api/types";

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
      <P muted>
        {title} · {txn.source_kind}
        {txn.document_name ? ` · ${txn.document_name}` : ""}
      </P>
      <View style={{ flexDirection: "row", alignItems: "center" }}>
        <View style={{ flex: 1 }}>
          <P>{txn.description || "—"}</P>
          <P muted>
            {formatDate(txn.txn_date)} · {txn.direction}
            {txn.reference ? ` · ref ${txn.reference}` : ""}
          </P>
        </View>
        <Money paise={txn.amount_paise} refType="transaction" refId={txn.id} />
      </View>
    </Card>
  );
}

function CandidateCard({ c }: { c: Candidate }) {
  return (
    <Card>
      <P muted>
        #{c.rank} · {c.side === "L" ? "left" : "right"} ({c.evidence.source_kind}) · {Math.round(c.similarity * 100)}% similar
        {c.date_diff_days !== null ? ` · ${c.date_diff_days} day(s) apart` : ""}
      </P>
      <View style={{ flexDirection: "row", alignItems: "center" }}>
        <View style={{ flex: 1 }}>
          <P>{c.description || "—"}</P>
          <P muted>
            {formatDate(c.date)}
            {c.diff_paise ? ` · differs by ${formatPaise(c.diff_paise)}` : ""}
          </P>
        </View>
        <Money paise={c.amount_paise} refType="transaction" refId={c.txn_id} />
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
  const q = useQuery(() => api.recon.getException(id), [id]);
  const dispositions = useQuery(() => api.recon.dispositions(), [api], { refetchOnFocus: false });
  const [mode, setMode] = useState<"resolve" | "waive" | null>(null);
  const [disposition, setDisposition] = useState<string | null>(null);
  const [matchTxn, setMatchTxn] = useState<string | undefined>(undefined);
  const [busy, setBusy] = useState<string | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const x = q.data;
  const write = canWrite(me);
  const ai = x?.ai_explanation ?? null;

  async function act(name: string, fn: () => Promise<unknown>) {
    setBusy(name);
    setErr(null);
    try {
      await fn();
    } catch (e) {
      setErr(errorMessage(e));
    } finally {
      setBusy(null);
    }
  }

  function openCitation(c: AICitation) {
    if (c.txn_id) router.push({ pathname: "/evidence", params: { refType: "transaction", refId: c.txn_id } });
    else if (c.field_id) router.push({ pathname: "/evidence", params: { refType: "field", refId: c.field_id } });
    else
      router.push({
        pathname: "/evidence",
        params: { documentId: c.document_id, pageNo: String(c.page_no ?? 1), ...(c.snippet ? { snippet: c.snippet } : {}) },
      });
  }

  const chosen = disposition ?? dispositions.data?.[0]?.code ?? null;
  const needsMatch = chosen === "manual_match";

  return (
    <Screen refreshing={q.loading} onRefresh={q.reload}>
      <Stack.Screen options={{ title: x ? x.kind.replace(/_/g, " ") : "Exception" }} />
      <ErrorBox message={q.error ?? err} onRetry={q.reload} />
      {!x && q.loading ? <Loading /> : null}
      {x ? (
        <>
          <Card>
            <View style={{ flexDirection: "row", alignItems: "center", justifyContent: "space-between" }}>
              <Money
                paise={x.amount_paise}
                refType="transaction"
                refId={x.left_txn_id ?? x.right_txn_id}
                style={{ fontSize: 22 }}
              />
              <View style={{ flexDirection: "row" }}>
                <Badge label={x.severity} />
                <Badge label={x.status} />
              </View>
            </View>
            <P muted>
              {x.recon_kind.replace(/_/g, " ")} · {x.leg}
            </P>
            {x.due_date ? (
              <P style={{ color: x.overdue ? t.danger : t.muted }}>
                Due {formatDate(x.due_date)}
                {x.overdue ? " · overdue" : ""}
              </P>
            ) : null}
            {x.disposition ? (
              <P>
                Disposition: {dispositions.data?.find((d) => d.code === x.disposition)?.label ?? x.disposition.replace(/_/g, " ")}
              </P>
            ) : null}
            {x.reason ? <P muted>Reason: {x.reason}</P> : null}
            {x.resolved_at ? <P muted>Closed {formatDate(x.resolved_at)}</P> : null}
            {x.status === "obsolete" ? <P muted>Superseded by a newer reconciliation run.</P> : null}
          </Card>

          <TxnCard title="Left" txn={x.left_txn} />
          <TxnCard title="Right" txn={x.right_txn} />

          {x.explanation ? (
            <>
              <H2>Why this is an exception</H2>
              <Card>
                <P>{x.explanation}</P>
              </Card>
            </>
          ) : null}

          {x.candidates.length ? (
            <>
              <H2>Possible matches</H2>
              {x.candidates.map((c) => (
                <CandidateCard key={`${c.side}_${c.txn_id}`} c={c} />
              ))}
            </>
          ) : null}

          <H2>AI explanation</H2>
          <Card>
            {ai ? (
              <>
                <View style={{ flexDirection: "row", alignItems: "center", flexWrap: "wrap" }}>
                  <AIDraftLabel />
                  {ai.status === "approved" ? <Badge label="reviewer approved" tone="success" /> : null}
                </View>
                {ai.label ? <P muted style={{ fontSize: 12 }}>{ai.label}</P> : null}
                <P>{ai.text}</P>
                {ai.hypotheses.length ? (
                  <>
                    <P muted>Possible causes:</P>
                    {ai.hypotheses.map((h, i) => (
                      <P key={i}>
                        • {h.text} ({h.likelihood}){h.citations.length ? ` [${h.citations.join(", ")}]` : ""}
                      </P>
                    ))}
                  </>
                ) : null}
                {ai.next_evidence.length ? (
                  <>
                    <P muted>Evidence to ask for:</P>
                    {ai.next_evidence.map((h, i) => (
                      <P key={i}>• {h}</P>
                    ))}
                  </>
                ) : null}
                {ai.citations.length ? (
                  <>
                    <P muted>Sources:</P>
                    {ai.citations.map((c, i) => (
                      <Pressable key={i} onPress={() => openCitation(c)} accessibilityRole="link" style={{ marginVertical: 3 }}>
                        <P style={{ color: t.accent }}>
                          [{c.label}]{c.page_no ? ` page ${c.page_no}` : ""}
                          {c.snippet ? `: “${c.snippet}”` : ""}
                        </P>
                      </Pressable>
                    ))}
                  </>
                ) : null}
              </>
            ) : (
              <P muted>No AI explanation yet.</P>
            )}
            <View style={{ flexDirection: "row", flexWrap: "wrap", gap: 8 }}>
              {write ? (
                <Button
                  title={ai ? "Regenerate AI draft" : "Explain with AI"}
                  kind="secondary"
                  busy={busy === "explain"}
                  onPress={() =>
                    act("explain", async () => {
                      const exp = await api.recon.explain(id);
                      q.setData({ ...x, ai_explanation: exp });
                    })
                  }
                />
              ) : null}
              {ai && ai.status === "draft" && canReview(me) ? (
                <Button
                  title="Approve explanation"
                  kind="secondary"
                  busy={busy === "approveExp"}
                  onPress={() =>
                    act("approveExp", async () => {
                      const exp = await api.recon.approveExplanation(id);
                      q.setData({ ...x, ai_explanation: exp });
                    })
                  }
                />
              ) : null}
            </View>
          </Card>

          {write ? (
            <View style={{ flexDirection: "row", flexWrap: "wrap", gap: 8 }}>
              {x.status === "open" ? (
                <>
                  <Button title="Resolve" onPress={() => setMode("resolve")} disabled={!dispositions.data?.length} />
                  <Button title="Waive" kind="secondary" onPress={() => setMode("waive")} />
                </>
              ) : x.status === "resolved" || x.status === "waived" ? (
                <Button
                  title="Reopen"
                  kind="secondary"
                  busy={busy === "reopen"}
                  onPress={() =>
                    act("reopen", async () => {
                      await api.recon.reopen(id);
                      await q.reload();
                    })
                  }
                />
              ) : null}
              <Button
                title="Comments"
                kind="secondary"
                onPress={() => router.push({ pathname: "/comments", params: { refType: "exception", refId: id } })}
              />
            </View>
          ) : null}
          {dispositions.error ? <ErrorBox message={`Dispositions: ${dispositions.error}`} onRetry={dispositions.reload} /> : null}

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
                    {(dispositions.data ?? []).map((d) => (
                      <Pressable
                        key={d.code}
                        onPress={() => setDisposition(d.code)}
                        accessibilityRole="radio"
                        accessibilityState={{ selected: chosen === d.code }}
                        style={{
                          borderWidth: 1,
                          borderColor: chosen === d.code ? t.primary : t.border,
                          backgroundColor: chosen === d.code ? t.primary : t.card,
                          borderRadius: 999,
                          paddingHorizontal: 10,
                          paddingVertical: 5,
                          margin: 3,
                        }}
                      >
                        <Text style={{ color: chosen === d.code ? t.onPrimary : t.text }}>{d.label}</Text>
                      </Pressable>
                    ))}
                  </View>
                  {needsMatch ? (
                    x.candidates.length ? (
                      <>
                        <P muted>Match to candidate (required)</P>
                        {x.candidates.map((c) => (
                          <Pressable
                            key={`${c.side}_${c.txn_id}`}
                            onPress={() => setMatchTxn(c.txn_id)}
                            accessibilityRole="radio"
                            accessibilityState={{ selected: matchTxn === c.txn_id }}
                          >
                            <P style={{ color: matchTxn === c.txn_id ? t.primary : t.text }}>
                              {matchTxn === c.txn_id ? "◉" : "○"} {c.description || "—"} · {formatPaise(c.amount_paise)} · {formatDate(c.date)}
                            </P>
                          </Pressable>
                        ))}
                      </>
                    ) : (
                      <P style={{ color: t.warning }}>No candidates to match manually; pick another disposition.</P>
                    )
                  ) : null}
                </View>
              ) : null
            }
            onSubmit={async (reason) => {
              if (mode === "resolve") {
                if (!chosen) throw new Error("Choose a disposition.");
                if (needsMatch && !matchTxn) throw new Error("Choose the candidate to match.");
                await api.recon.resolve(id, { disposition: chosen, reason, match_txn_id: needsMatch ? matchTxn : undefined });
              } else {
                await api.recon.waive(id, reason);
              }
              setMode(null);
              setMatchTxn(undefined);
              await q.reload();
            }}
          />
        </>
      ) : null}
    </Screen>
  );
}
