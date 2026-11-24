/**
 * Comments with @mentions (F-042). Each comment is tied to the exact ref (field / exception /
 * workpaper / document) and, when opened from the evidence viewer, the document page.
 */
import React, { useMemo, useState } from "react";
import { KeyboardAvoidingView, Platform, Pressable, Text, View } from "react-native";
import { useLocalSearchParams } from "expo-router";
import { useAuth } from "../../src/auth/AuthContext";
import { Button, Card, Empty, ErrorBox, Input, Loading, P, Screen } from "../../src/components/ui";
import { errorMessage, useQuery } from "../../src/lib/hooks";
import { formatDate } from "../../src/lib/money";
import { useTheme } from "../../src/theme/ThemeContext";
import type { Member } from "../../src/api/types";

export default function Comments() {
  const p = useLocalSearchParams<{ refType: string; refId: string; refVersion?: string; documentId?: string; pageNo?: string }>();
  const { api } = useAuth();
  const t = useTheme();
  const comments = useQuery(() => api.platform.comments({ ref_type: p.refType, ref_id: p.refId }), [p.refType, p.refId]);
  const members = useQuery(() => api.firm.members().catch(() => [] as Member[]), [api], { refetchOnFocus: false });
  const [body, setBody] = useState("");
  const [mentions, setMentions] = useState<Member[]>([]);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);

  const byId = useMemo(() => new Map((members.data ?? []).map((m) => [m.user_id, m.name])), [members.data]);
  const mentionQuery = /@([\p{L}\w.-]*)$/u.exec(body)?.[1];
  const suggestions =
    mentionQuery !== undefined
      ? (members.data ?? [])
          .filter((m) => m.role !== "client" && m.name.toLowerCase().includes(mentionQuery.toLowerCase()))
          .slice(0, 5)
      : [];

  function pick(m: Member) {
    setBody((b) => b.replace(/@([\p{L}\w.-]*)$/u, `@${m.name} `));
    setMentions((ms) => (ms.some((x) => x.user_id === m.user_id) ? ms : [...ms, m]));
  }

  async function send() {
    setBusy(true);
    setErr(null);
    try {
      const live = mentions.filter((m) => body.includes(`@${m.name}`));
      await api.platform.addComment({
        ref_type: p.refType,
        ref_id: p.refId,
        ref_version: p.refVersion ?? null,
        document_id: p.documentId ?? null,
        page_no: p.pageNo ? Number(p.pageNo) : null,
        body: body.trim(),
        mentions: live.map((m) => m.user_id),
      });
      setBody("");
      setMentions([]);
      await comments.reload();
    } catch (e) {
      setErr(errorMessage(e));
    } finally {
      setBusy(false);
    }
  }

  return (
    <KeyboardAvoidingView style={{ flex: 1 }} behavior={Platform.OS === "ios" ? "padding" : undefined} keyboardVerticalOffset={90}>
      <Screen refreshing={comments.loading} onRefresh={comments.reload}>
        <P muted>
          On {p.refType.replace(/_/g, " ")}
          {p.pageNo ? ` · page ${p.pageNo}` : ""}
        </P>
        <ErrorBox message={comments.error} onRetry={comments.reload} />
        {comments.loading && !comments.data ? <Loading /> : null}
        {comments.data && !comments.data.length ? <Empty text="No comments yet." /> : null}
        {(comments.data ?? []).map((c) => (
          <Card key={c.id}>
            <P muted style={{ fontSize: 13 }}>
              {byId.get(c.author_id) ?? "Former member"} · {formatDate(c.created_at)}
              {c.page_no ? ` · p.${c.page_no}` : ""}
              {c.ref_version ? ` · v${c.ref_version}` : ""}
            </P>
            {c.stale ? <P style={{ color: t.warning, fontSize: 13 }}>Made on an earlier version (now {c.current_version ?? "changed"}).</P> : null}
            <P>{c.body}</P>
            {c.mentions.length ? (
              <P muted style={{ fontSize: 13 }}>Mentioned: {c.mentions.map((m) => byId.get(m) ?? "user").join(", ")}</P>
            ) : null}
          </Card>
        ))}
        <Input
          label="Add a comment (type @ to mention)"
          value={body}
          onChangeText={setBody}
          multiline
          style={{ minHeight: 70, textAlignVertical: "top" }}
        />
        {suggestions.length ? (
          <Card>
            {suggestions.map((m) => (
              <Pressable key={m.user_id} onPress={() => pick(m)} accessibilityRole="button" style={{ paddingVertical: 6 }}>
                <Text style={{ color: t.accent }}>
                  @{m.name} <Text style={{ color: t.muted }}>({m.role})</Text>
                </Text>
              </Pressable>
            ))}
          </Card>
        ) : null}
        <ErrorBox message={err} />
        <Button title="Post comment" onPress={send} busy={busy} disabled={!body.trim()} />
      </Screen>
    </KeyboardAvoidingView>
  );
}
