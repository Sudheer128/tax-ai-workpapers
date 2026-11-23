import React, { useEffect, useState } from "react";
import { Linking, Text } from "react-native";
import { useAuth } from "../src/auth/AuthContext";
import { Button, Card, ErrorBox, H1, Input, Loading, P, Screen } from "../src/components/ui";
import { errorMessage, useSensitiveScreen } from "../src/lib/hooks";

export default function Mfa() {
  useSensitiveScreen("mfa");
  const auth = useAuth();
  const [code, setCode] = useState("");
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const [setup, setSetup] = useState<{ secret: string; otpauth_uri: string } | null>(null);
  const enroll = auth.mfaMode === "enroll";

  useEffect(() => {
    if (!enroll) return;
    auth.enrollStart().then(setSetup, (e) => setErr(errorMessage(e)));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [enroll]);

  async function submit() {
    setBusy(true);
    setErr(null);
    try {
      if (enroll) await auth.enrollFinish(code);
      else await auth.verifyMfa(code);
    } catch (e) {
      setErr(errorMessage(e));
    } finally {
      setBusy(false);
    }
  }

  return (
    <Screen>
      <H1>{enroll ? "Set up two-step verification" : "Enter your code"}</H1>
      {enroll ? (
        <Card>
          <P>Your firm requires an authenticator app. Add this account to Google Authenticator, Microsoft Authenticator or similar.</P>
          {setup ? (
            <>
              <Button title="Open in authenticator app" kind="secondary" onPress={() => Linking.openURL(setup.otpauth_uri)} />
              <P muted>Or enter this key manually:</P>
              <Text selectable style={{ fontFamily: "monospace", fontSize: 16, marginVertical: 8 }}>
                {setup.secret}
              </Text>
            </>
          ) : err ? null : (
            <Loading />
          )}
        </Card>
      ) : (
        <P muted>Open your authenticator app and enter the 6-digit code.</P>
      )}
      <Card>
        <Input
          label="6-digit code"
          value={code}
          onChangeText={(v) => setCode(v.replace(/\D/g, "").slice(0, 6))}
          keyboardType="number-pad"
          autoComplete="one-time-code"
          textContentType="oneTimeCode"
          onSubmitEditing={submit}
        />
        <ErrorBox message={err} />
        <Button title={enroll ? "Enable and continue" : "Verify"} onPress={submit} busy={busy} disabled={code.length !== 6} />
        <Button title="Cancel and sign out" kind="ghost" onPress={() => auth.logout()} />
      </Card>
    </Screen>
  );
}
