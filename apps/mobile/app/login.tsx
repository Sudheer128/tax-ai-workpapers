import React, { useState } from "react";
import { Image, KeyboardAvoidingView, Platform, View } from "react-native";
import { useRouter } from "expo-router";
import { useAuth } from "../src/auth/AuthContext";
import { Button, Card, ErrorBox, H1, Input, P, Screen } from "../src/components/ui";
import { errorMessage, useSensitiveScreen } from "../src/lib/hooks";
import { useTheme } from "../src/theme/ThemeContext";
import { API_URL } from "../src/config";

export default function Login() {
  useSensitiveScreen("login");
  const auth = useAuth();
  const t = useTheme();
  const router = useRouter();
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);

  async function submit() {
    setBusy(true);
    setErr(null);
    try {
      await auth.login(email, password);
    } catch (e) {
      setErr(errorMessage(e));
    } finally {
      setBusy(false);
    }
  }

  return (
    <KeyboardAvoidingView style={{ flex: 1 }} behavior={Platform.OS === "ios" ? "padding" : undefined}>
      <Screen>
        <View style={{ marginTop: 48, marginBottom: 24 }}>
          {t.logoUrl ? <Image source={{ uri: t.logoUrl }} style={{ width: 120, height: 40, resizeMode: "contain" }} /> : null}
          <H1>Tax Workpapers</H1>
          <P muted>Turn tax documents into evidenced workpapers.</P>
        </View>
        <ErrorBox message={auth.notice} />
        <Card>
          <Input
            label="Email"
            value={email}
            onChangeText={setEmail}
            autoCapitalize="none"
            autoComplete="email"
            keyboardType="email-address"
            textContentType="username"
          />
          <Input
            label="Password"
            value={password}
            onChangeText={setPassword}
            secureTextEntry
            autoComplete="password"
            textContentType="password"
            onSubmitEditing={submit}
          />
          <ErrorBox message={err} />
          <Button title="Sign in" onPress={submit} busy={busy} disabled={!email || !password} />
        </Card>
        <Card>
          <P>New here? Try a 3-step demo on synthetic sample documents. No sign-up and no personal data.</P>
          <Button title="Try the demo" kind="secondary" onPress={() => router.push("/demo")} />
        </Card>
        <P muted style={{ fontSize: 12, textAlign: "center" }}>Server: {API_URL}</P>
      </Screen>
    </KeyboardAvoidingView>
  );
}
