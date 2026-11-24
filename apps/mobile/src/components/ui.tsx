import React, { useState } from "react";
import {
  ActivityIndicator,
  Modal,
  Pressable,
  RefreshControl,
  ScrollView,
  StyleSheet,
  Text,
  TextInput,
  View,
  type TextInputProps,
  type ViewStyle,
} from "react-native";
import { useRouter } from "expo-router";
import { useTheme } from "../theme/ThemeContext";
import { formatPaise } from "../lib/money";
import type { EvidenceRefType } from "../api/types";

export function Screen({
  children,
  refreshing,
  onRefresh,
  scroll = true,
}: {
  children: React.ReactNode;
  refreshing?: boolean;
  onRefresh?: () => void;
  scroll?: boolean;
}) {
  const t = useTheme();
  if (!scroll) return <View style={[s.screen, { backgroundColor: t.bg }]}>{children}</View>;
  return (
    <ScrollView
      style={{ backgroundColor: t.bg }}
      contentContainerStyle={s.screen}
      keyboardShouldPersistTaps="handled"
      refreshControl={onRefresh ? <RefreshControl refreshing={!!refreshing} onRefresh={onRefresh} /> : undefined}
    >
      {children}
    </ScrollView>
  );
}

export function Card({ children, style, onPress }: { children: React.ReactNode; style?: ViewStyle; onPress?: () => void }) {
  const t = useTheme();
  const body = <View style={[s.card, { backgroundColor: t.card, borderColor: t.border }, style]}>{children}</View>;
  if (!onPress) return body;
  return (
    <Pressable onPress={onPress} accessibilityRole="button" style={({ pressed }) => ({ opacity: pressed ? 0.7 : 1 })}>
      {body}
    </Pressable>
  );
}

export function H1({ children }: { children: React.ReactNode }) {
  const t = useTheme();
  return <Text style={[s.h1, { color: t.text }]}>{children}</Text>;
}
export function H2({ children }: { children: React.ReactNode }) {
  const t = useTheme();
  return <Text style={[s.h2, { color: t.text }]}>{children}</Text>;
}
export function P({ children, muted, style }: { children: React.ReactNode; muted?: boolean; style?: object }) {
  const t = useTheme();
  return <Text style={[s.p, { color: muted ? t.muted : t.text }, style]}>{children}</Text>;
}

type BtnKind = "primary" | "secondary" | "danger" | "ghost";
export function Button({
  title,
  onPress,
  kind = "primary",
  disabled,
  busy,
  style,
  accessibilityLabel,
}: {
  title: string;
  onPress: () => void | Promise<void>;
  kind?: BtnKind;
  disabled?: boolean;
  busy?: boolean;
  style?: ViewStyle;
  accessibilityLabel?: string;
}) {
  const t = useTheme();
  const bg = kind === "primary" ? t.primary : kind === "danger" ? t.danger : "transparent";
  const fg = kind === "primary" ? t.onPrimary : kind === "danger" ? "#fff" : t.primary;
  return (
    <Pressable
      accessibilityRole="button"
      accessibilityLabel={accessibilityLabel ?? title}
      accessibilityState={{ disabled: !!disabled || !!busy }}
      disabled={disabled || busy}
      onPress={onPress}
      style={({ pressed }) => [
        s.btn,
        { backgroundColor: bg, borderColor: kind === "ghost" ? "transparent" : kind === "secondary" ? t.primary : bg },
        (disabled || busy) && { opacity: 0.5 },
        pressed && { opacity: 0.75 },
        style,
      ]}
    >
      {busy ? <ActivityIndicator color={fg} /> : <Text style={[s.btnText, { color: fg }]}>{title}</Text>}
    </Pressable>
  );
}

export function Input(props: TextInputProps & { label?: string }) {
  const t = useTheme();
  const { label, style, ...rest } = props;
  return (
    <View style={{ marginBottom: 12 }}>
      {label ? <Text style={[s.label, { color: t.muted }]}>{label}</Text> : null}
      <TextInput
        placeholderTextColor={t.muted}
        accessibilityLabel={label}
        {...rest}
        style={[s.input, { borderColor: t.border, color: t.text, backgroundColor: t.card }, style]}
      />
    </View>
  );
}

const STATUS_COLORS: Record<string, "success" | "warning" | "danger" | "muted" | "accent"> = {
  ready: "success",
  APPROVED: "success",
  DRAFT: "accent",
  prepared: "accent",
  pending: "accent",
  obsolete: "muted",
  due_soon: "warning",
  approved: "success",
  resolved: "success",
  received: "success",
  done: "success",
  sent: "success",
  matched: "success",
  waived: "muted",
  needs_review: "warning",
  in_review: "warning",
  processing: "accent",
  uploaded: "accent",
  draft: "accent",
  open: "warning",
  missing: "warning",
  duplicate: "warning",
  rejected: "danger",
  failed: "danger",
  overdue: "danger",
  high: "danger",
  critical: "danger",
  medium: "warning",
  low: "muted",
};

export function Badge({ label, tone }: { label: string; tone?: "success" | "warning" | "danger" | "muted" | "accent" }) {
  const t = useTheme();
  const k = tone ?? STATUS_COLORS[label] ?? "muted";
  const color = k === "success" ? t.success : k === "warning" ? t.warning : k === "danger" ? t.danger : k === "accent" ? t.accent : t.muted;
  return (
    <View style={[s.badge, { borderColor: color }]}>
      <Text style={[s.badgeText, { color }]}>{label.replace(/_/g, " ")}</Text>
    </View>
  );
}

/** Every AI-produced text is labelled as a draft (non-negotiable #5). */
export function AIDraftLabel() {
  const t = useTheme();
  return (
    <View style={[s.badge, { borderColor: t.aiDraft, alignSelf: "flex-start" }]} accessibilityLabel="AI draft">
      <Text style={[s.badgeText, { color: t.aiDraft }]}>AI draft</Text>
    </View>
  );
}

export function ErrorBox({ message, onRetry }: { message: string | null | undefined; onRetry?: () => void }) {
  const t = useTheme();
  if (!message) return null;
  return (
    <View style={[s.errorBox, { borderColor: t.danger }]} accessibilityRole="alert">
      <Text style={{ color: t.danger, flex: 1 }}>{message}</Text>
      {onRetry ? <Button title="Retry" kind="ghost" onPress={onRetry} /> : null}
    </View>
  );
}

export function Loading() {
  const t = useTheme();
  return <ActivityIndicator style={{ marginVertical: 24 }} color={t.primary} />;
}

export function Empty({ text }: { text: string }) {
  return <P muted style={{ textAlign: "center", marginVertical: 24 }}>{text}</P>;
}

export function Row({ left, right }: { left: React.ReactNode; right?: React.ReactNode }) {
  return (
    <View style={s.row}>
      <View style={{ flex: 1 }}>{left}</View>
      {right}
    </View>
  );
}

/**
 * Any number shown in the app opens its evidence (F-011): tapping it navigates to the evidence viewer
 * with the page image and bbox highlight.
 */
export function Money({
  paise,
  refType,
  refId,
  style,
}: {
  paise: number | null | undefined;
  refType?: EvidenceRefType;
  refId?: string | null;
  style?: object;
}) {
  const t = useTheme();
  const router = useRouter();
  const text = <Text style={[s.money, { color: refId ? t.accent : t.text }, style]}>{formatPaise(paise)}</Text>;
  if (!refType || !refId) return text;
  return (
    <Pressable
      accessibilityRole="link"
      accessibilityLabel={`${formatPaise(paise)}, open evidence`}
      hitSlop={8}
      onPress={() => router.push({ pathname: "/evidence", params: { refType, refId } })}
    >
      {text}
    </Pressable>
  );
}

/** Modal that refuses to submit without a reason (F-024, F-039 reject). */
export function ReasonModal({
  visible,
  title,
  confirmLabel,
  onCancel,
  onSubmit,
  extra,
}: {
  visible: boolean;
  title: string;
  confirmLabel: string;
  onCancel: () => void;
  onSubmit: (reason: string) => Promise<void>;
  extra?: React.ReactNode;
}) {
  const t = useTheme();
  const [reason, setReason] = useState("");
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const ok = reason.trim().length >= 3;
  return (
    <Modal visible={visible} transparent animationType="slide" onRequestClose={onCancel}>
      <View style={s.modalBack}>
        <View style={[s.modal, { backgroundColor: t.card }]}>
          <H2>{title}</H2>
          {extra}
          <Input
            label="Reason (required)"
            value={reason}
            onChangeText={setReason}
            multiline
            placeholder="Why? This is recorded in the audit trail."
            style={{ minHeight: 80, textAlignVertical: "top" }}
          />
          <ErrorBox message={err} />
          <View style={s.row}>
            <Button title="Cancel" kind="secondary" onPress={onCancel} style={{ flex: 1, marginRight: 8 }} />
            <Button
              title={confirmLabel}
              disabled={!ok}
              busy={busy}
              style={{ flex: 1 }}
              onPress={async () => {
                setBusy(true);
                setErr(null);
                try {
                  await onSubmit(reason.trim());
                  setReason("");
                } catch (e) {
                  setErr(e instanceof Error ? e.message : String(e));
                } finally {
                  setBusy(false);
                }
              }}
            />
          </View>
        </View>
      </View>
    </Modal>
  );
}

export const s = StyleSheet.create({
  screen: { padding: 16, paddingBottom: 48, flexGrow: 1 },
  card: { borderWidth: 1, borderRadius: 10, padding: 14, marginBottom: 12 },
  h1: { fontSize: 22, fontWeight: "700", marginBottom: 8 },
  h2: { fontSize: 17, fontWeight: "600", marginBottom: 8, marginTop: 4 },
  p: { fontSize: 15, lineHeight: 21 },
  btn: { borderRadius: 8, borderWidth: 1, paddingVertical: 12, paddingHorizontal: 16, alignItems: "center", marginVertical: 4, minHeight: 46, justifyContent: "center" },
  btnText: { fontSize: 15, fontWeight: "600" },
  label: { fontSize: 13, marginBottom: 4 },
  input: { borderWidth: 1, borderRadius: 8, paddingHorizontal: 12, paddingVertical: 10, fontSize: 16 },
  badge: { borderWidth: 1, borderRadius: 999, paddingHorizontal: 8, paddingVertical: 2, marginRight: 6, marginBottom: 4 },
  badgeText: { fontSize: 12, fontWeight: "600", textTransform: "capitalize" },
  errorBox: { borderWidth: 1, borderRadius: 8, padding: 10, marginVertical: 8, flexDirection: "row", alignItems: "center" },
  row: { flexDirection: "row", alignItems: "center" },
  money: { fontSize: 15, fontWeight: "600", fontVariant: ["tabular-nums"] },
  modalBack: { flex: 1, backgroundColor: "rgba(0,0,0,0.4)", justifyContent: "flex-end" },
  modal: { padding: 16, borderTopLeftRadius: 16, borderTopRightRadius: 16, paddingBottom: 32 },
});
