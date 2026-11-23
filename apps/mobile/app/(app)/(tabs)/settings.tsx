import React, { useEffect, useState } from "react";
import { Image, Switch, View } from "react-native";
import { biometricAvailable, useAuth } from "../../../src/auth/AuthContext";
import { Badge, Button, Card, ErrorBox, H2, P, Screen } from "../../../src/components/ui";
import { LanguagePicker, useCaptureLanguage } from "../../../src/components/LanguagePicker";
import { registerForPush } from "../../../src/lib/push";
import { errorMessage } from "../../../src/lib/hooks";
import { useTheme } from "../../../src/theme/ThemeContext";
import { API_URL } from "../../../src/config";

export default function Settings() {
  const auth = useAuth();
  const t = useTheme();
  const me = auth.me;
  const [bioAvail, setBioAvail] = useState(false);
  const [msg, setMsg] = useState<string | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [lang, setLang] = useCaptureLanguage();

  useEffect(() => {
    biometricAvailable().then(setBioAvail, () => setBioAvail(false));
  }, []);

  if (!me) return null;
  return (
    <Screen>
      <Card>
        {t.logoUrl ? <Image source={{ uri: t.logoUrl }} style={{ width: 120, height: 40, resizeMode: "contain" }} /> : null}
        <H2>{me.firm.name}</H2>
        <P>{me.user.name}</P>
        <P muted>{me.user.email}</P>
        <View style={{ flexDirection: "row", flexWrap: "wrap", marginTop: 6 }}>
          <Badge label={me.role} tone="accent" />
          {me.firm.is_demo ? <Badge label="demo" tone="accent" /> : null}
          <Badge label={me.user.mfa_enabled ? "mfa on" : "mfa off"} tone={me.user.mfa_enabled ? "success" : "warning"} />
        </View>
      </Card>

      {me.firms.length > 1 ? (
        <Card>
          <H2>Switch firm</H2>
          {me.firms.map((f) => (
            <Button
              key={f.id}
              title={`${f.name} (${f.role})`}
              kind={f.id === me.firm.id ? "primary" : "secondary"}
              disabled={f.id === me.firm.id}
              onPress={async () => {
                setErr(null);
                try {
                  await auth.switchFirm(f.id);
                } catch (e) {
                  setErr(errorMessage(e));
                }
              }}
            />
          ))}
        </Card>
      ) : null}

      <Card>
        <H2>Security</H2>
        <View style={{ flexDirection: "row", alignItems: "center", justifyContent: "space-between" }}>
          <P>Biometric unlock</P>
          <Switch
            value={auth.biometricEnabled}
            disabled={!bioAvail}
            accessibilityLabel="Biometric unlock"
            onValueChange={async (v) => {
              const e = await auth.setBiometric(v);
              setErr(e);
            }}
          />
        </View>
        {!bioAvail ? <P muted>No Face ID / fingerprint enrolled on this device.</P> : null}
        <P muted style={{ fontSize: 13 }}>
          Your session token is kept in the device keychain. Documents are never stored on the phone: scans and downloads are deleted
          right after upload or sharing.
        </P>
      </Card>

      <Card>
        <H2>Notifications</H2>
        <Button
          title="Enable push notifications"
          kind="secondary"
          onPress={async () => {
            setErr(null);
            try {
              const r = await registerForPush(auth.api);
              setMsg(r.ok ? "Push notifications enabled for this device." : r.reason);
            } catch (e) {
              setErr(errorMessage(e));
            }
          }}
        />
        {msg ? <P muted>{msg}</P> : null}
      </Card>

      <Card>
        <H2>Capture</H2>
        <LanguagePicker value={lang} onChange={setLang} />
      </Card>

      <ErrorBox message={err} />
      <Button title="Sign out" kind="danger" onPress={() => auth.logout()} />
      <P muted style={{ textAlign: "center", fontSize: 12, marginTop: 12 }}>Server: {API_URL}</P>
    </Screen>
  );
}
