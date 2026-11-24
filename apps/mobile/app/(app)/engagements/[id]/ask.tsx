/**
 * Ask your documents (F-031): answers are constrained to the engagement's documents, cite exact
 * sources (tap to open the page), or explicitly abstain. Always labelled "AI draft".
 */
import React, { useState } from "react";
import { KeyboardAvoidingView, Platform, Pressable, View } from "react-native";
import { useLocalSearchParams, useRouter } from "expo-router";
import { useAuth } from "../../../../src/auth/AuthContext";
import { AIDraftLabel, Button, Card, ErrorBox, Input, P, Screen } from "../../../../src/components/ui";
import { errorMessage, useSensitiveScreen } from "../../../../src/lib/hooks";
import { useTheme } from "../../../../src/theme/ThemeContext";
import type { AskOut, Citation } from "../../../../src/api/types";

interface Turn {
  q: string;
  a?: AskOut;
  error?: string;
}

export default function Ask() {
  useSensitiveScreen("ask");
  const { id } = useLocalSearchParams<{ id: string }>();
  const { api } = useAuth();
  const t = useTheme();
  const router = useRouter();
  const [question, setQuestion] = useState("");
  const [turns, setTurns] = useState<Turn[]>([]);
  const [busy, setBusy] = useState(false);

  async function ask() {
    const q = question.trim();
    if (!q) return;
    setBusy(true);
    setQuestion("");
    setTurns((ts) => [...ts, { q }]);
    try {
      const a = await api.ai.ask(id, q);
      setTurns((ts) => ts.map((x, i) => (i === ts.length - 1 ? { ...x, a } : x)));
    } catch (e) {
      setTurns((ts) => ts.map((x, i) => (i === ts.length - 1 ? { ...x, error: errorMessage(e) } : x)));
    } finally {
      setBusy(false);
    }
  }

  function openCitation(c: Citation) {
    if (c.field_id) router.push({ pathname: "/evidence", params: { refType: "field", refId: c.field_id } });
    else router.push({ pathname: "/evidence", params: { documentId: c.document_id, pageNo: String(c.page_no ?? 1), snippet: c.snippet } });
  }

  return (
    <KeyboardAvoidingView style={{ flex: 1 }} behavior={Platform.OS === "ios" ? "padding" : undefined} keyboardVerticalOffset={90}>
      <Screen>
        {!turns.length ? (
          <P muted>Ask about this engagement's documents, e.g. "What is the total TDS in Form 16?" Answers cite their source or say they could not find it.</P>
        ) : null}
        {turns.map((turn, i) => (
          <View key={i}>
            <Card style={{ backgroundColor: t.bg }}>
              <P style={{ fontWeight: "600" }}>{turn.q}</P>
            </Card>
            {turn.error ? <ErrorBox message={turn.error} /> : null}
            {turn.a ? (
              <Card>
                <AIDraftLabel />
                {turn.a.answer ? <P style={turn.a.abstained ? { color: t.warning } : undefined}>{turn.a.answer}</P> : null}
                {turn.a.abstained ? (
                  <P muted style={{ fontSize: 13 }}>
                    No answer is given without a source{turn.a.reason ? ` (${turn.a.reason})` : ""}.
                  </P>
                ) : null}
                {turn.a.citations.length ? <P muted style={{ marginTop: 8 }}>Sources</P> : null}
                {turn.a.citations.map((c, j) => (
                  <Pressable key={j} onPress={() => openCitation(c)} accessibilityRole="link" style={{ marginVertical: 4 }}>
                    <P style={{ color: t.accent }}>
                      [{j + 1}] {c.document_name ? `${c.document_name}, ` : ""}
                      {c.page_no ? `page ${c.page_no}` : "source row"}: “{c.snippet}”
                    </P>
                  </Pressable>
                ))}
              </Card>
            ) : !turn.error ? (
              <P muted>Thinking…</P>
            ) : null}
          </View>
        ))}
        <Input placeholder="Ask a question" value={question} onChangeText={setQuestion} onSubmitEditing={ask} returnKeyType="send" />
        <Button title="Ask" onPress={ask} busy={busy} disabled={!question.trim()} />
      </Screen>
    </KeyboardAvoidingView>
  );
}
