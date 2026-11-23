import React, { useCallback, useEffect, useState } from "react";
import { View } from "react-native";
import { useAuth } from "../src/auth/AuthContext";
import { Button, ErrorBox, H1, P, Screen } from "../src/components/ui";
import { useTheme } from "../src/theme/ThemeContext";

export default function Unlock() {
  const auth = useAuth();
  const t = useTheme();
  const [err, setErr] = useState<string | null>(null);

  const tryUnlock = useCallback(async () => {
    setErr(null);
    const ok = await auth.unlock();
    if (!ok) setErr("Not unlocked. Try again, or sign in with your password.");
  }, [auth]);

  useEffect(() => {
    void tryUnlock();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  return (
    <Screen>
      <View style={{ marginTop: 96, alignItems: "center" }}>
        <H1>{t.firmName}</H1>
        <P muted>Locked to protect client documents.</P>
      </View>
      <ErrorBox message={err} />
      <Button title="Unlock" onPress={tryUnlock} />
      <Button title="Sign in with password instead" kind="ghost" onPress={() => auth.logout()} />
    </Screen>
  );
}
