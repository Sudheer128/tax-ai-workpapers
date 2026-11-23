/**
 * AI transaction coding suggestions (F-035). Swipe right to accept, left to reject (buttons too, for
 * accessibility). The code can be corrected before accepting, and "Accept all remaining" is a bulk
 * action. Nothing is posted until the reviewer taps Submit (never auto-posts).
 */
import React, { useMemo, useRef, useState } from "react";
import { Animated, PanResponder, View } from "react-native";
import { useLocalSearchParams } from "expo-router";
import { useAuth } from "../../../../src/auth/AuthContext";
import { AIDraftLabel, Badge, Button, Card, Empty, ErrorBox, Input, Loading, Money, P, Screen } from "../../../../src/components/ui";
import { errorMessage, useQuery, useSensitiveScreen } from "../../../../src/lib/hooks";
import { formatDate } from "../../../../src/lib/money";
import { useTheme } from "../../../../src/theme/ThemeContext";
import type { CodingApplyItem, CodingSuggestion } from "../../../../src/api/types";

const THRESHOLD = 110;

function SwipeCard({
  s,
  onDecide,
}: {
  s: CodingSuggestion;
  onDecide: (accept: boolean, code: string) => void;
}) {
  const t = useTheme();
  const [code, setCode] = useState(s.account_code);
  const x = useRef(new Animated.Value(0)).current;
  const codeRef = useRef(code);
  codeRef.current = code;

  const pan = useMemo(
    () =>
      PanResponder.create({
        onMoveShouldSetPanResponder: (_, g) => Math.abs(g.dx) > 12 && Math.abs(g.dx) > Math.abs(g.dy),
        onPanResponderMove: Animated.event([null, { dx: x }], { useNativeDriver: false }),
        onPanResponderRelease: (_, g) => {
          if (Math.abs(g.dx) > THRESHOLD) {
            const accept = g.dx > 0;
            Animated.timing(x, { toValue: accept ? 500 : -500, duration: 160, useNativeDriver: false }).start(() =>
              onDecide(accept, codeRef.current),
            );
          } else {
            Animated.spring(x, { toValue: 0, useNativeDriver: false }).start();
          }
        },
      }),
    [x, onDecide],
  );
  const rotate = x.interpolate({ inputRange: [-300, 0, 300], outputRange: ["-8deg", "0deg", "8deg"] });
  const acceptOpacity = x.interpolate({ inputRange: [0, THRESHOLD], outputRange: [0, 1], extrapolate: "clamp" });
  const rejectOpacity = x.interpolate({ inputRange: [-THRESHOLD, 0], outputRange: [1, 0], extrapolate: "clamp" });

  return (
    <Animated.View {...pan.panHandlers} style={{ transform: [{ translateX: x }, { rotate }] }}>
      <Card>
        <View style={{ flexDirection: "row", justifyContent: "space-between" }}>
          <AIDraftLabel />
          <Animated.Text style={{ color: t.success, fontWeight: "700", opacity: acceptOpacity }}>ACCEPT</Animated.Text>
          <Animated.Text style={{ color: t.danger, fontWeight: "700", opacity: rejectOpacity }}>REJECT</Animated.Text>
        </View>
        <View style={{ flexDirection: "row", alignItems: "center", marginTop: 6 }}>
          <View style={{ flex: 1 }}>
            <P>{s.description ?? "Transaction"}</P>
            <P muted>{formatDate(s.txn_date)}</P>
          </View>
          <Money paise={s.amount_paise} refType="transaction" refId={s.txn_id} />
        </View>
        <P muted style={{ marginTop: 6 }}>
          Current: {s.current_account_code ?? "uncoded"} → suggested
        </P>
        <Input value={code} onChangeText={setCode} accessibilityLabel="Account code" autoCapitalize="none" />
        {s.reason ? <P muted>Why: {s.reason}</P> : null}
        {s.confidence !== null && s.confidence !== undefined ? (
          <Badge label={`${Math.round(s.confidence * 100)}% confidence`} tone={s.confidence >= 0.8 ? "success" : "warning"} />
        ) : null}
        <View style={{ flexDirection: "row", gap: 8, marginTop: 6 }}>
          <Button title="Reject" kind="secondary" style={{ flex: 1 }} onPress={() => onDecide(false, code)} />
          <Button title="Accept" style={{ flex: 1 }} onPress={() => onDecide(true, code)} disabled={!code.trim()} />
        </View>
      </Card>
    </Animated.View>
  );
}

export default function Coding() {
  useSensitiveScreen("coding");
  const { id } = useLocalSearchParams<{ id: string }>();
  const { api } = useAuth();
  const q = useQuery(() => api.ai.codingSuggestions(id), [id], { refetchOnFocus: false });
  const [decisions, setDecisions] = useState<Record<string, CodingApplyItem>>({});
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const [done, setDone] = useState<string | null>(null);

  const pending = (q.data ?? []).filter((s) => !decisions[s.txn_id]);
  const decided = Object.values(decisions);
  const decide = (s: CodingSuggestion) => (accept: boolean, code: string) =>
    setDecisions((d) => ({ ...d, [s.txn_id]: { txn_id: s.txn_id, account_code: code.trim() || s.account_code, accept } }));

  async function submit() {
    setBusy(true);
    setErr(null);
    try {
      await api.ai.applyCoding(decided);
      setDone(`${decided.filter((d) => d.accept).length} accepted, ${decided.filter((d) => !d.accept).length} rejected.`);
      setDecisions({});
      await q.reload();
    } catch (e) {
      setErr(errorMessage(e));
    } finally {
      setBusy(false);
    }
  }

  const current = pending[0];
  return (
    <Screen refreshing={q.loading} onRefresh={q.reload}>
      <ErrorBox message={q.error ?? err} onRetry={q.reload} />
      {done ? <P>Saved: {done}</P> : null}
      {q.loading && !q.data ? <Loading /> : null}
      {q.data ? (
        <P muted>
          {pending.length} to review · {decided.length} decided. Swipe right to accept, left to reject.
        </P>
      ) : null}
      {current ? <SwipeCard key={current.txn_id} s={current} onDecide={decide(current)} /> : null}
      {q.data && !current ? <Empty text={q.data.length ? "All suggestions reviewed." : "No coding suggestions right now."} /> : null}
      {pending.length > 1 ? (
        <Button
          title={`Accept all ${pending.length} remaining as suggested`}
          kind="secondary"
          onPress={() =>
            setDecisions((d) => {
              const next = { ...d };
              for (const s of pending) next[s.txn_id] = { txn_id: s.txn_id, account_code: s.account_code, accept: true };
              return next;
            })
          }
        />
      ) : null}
      {decided.length ? (
        <>
          <Button title={`Submit ${decided.length} decision(s)`} onPress={submit} busy={busy} />
          <Button title="Undo all" kind="ghost" onPress={() => setDecisions({})} />
        </>
      ) : null}
    </Screen>
  );
}
