import React, { useEffect, useState } from "react";
import { ActivityIndicator, AppState, Platform, StyleSheet, Text, View } from "react-native";
import { Stack } from "expo-router";
import { StatusBar } from "expo-status-bar";
import Constants, { ExecutionEnvironment } from "expo-constants";
import * as ScreenCapture from "expo-screen-capture";
import { ShareIntentProvider } from "expo-share-intent";
import { SafeAreaProvider } from "react-native-safe-area-context";
import { AuthProvider, useAuth } from "../src/auth/AuthContext";
import { ThemeProvider, useTheme } from "../src/theme/ThemeContext";

// expo-share-intent needs native code: disabled in Expo Go and on web (use a dev build to test it).
const shareIntentDisabled =
  Platform.OS === "web" || Constants.executionEnvironment === ExecutionEnvironment.StoreClient;

export default function RootLayout() {
  return (
    <ShareIntentProvider options={{ disabled: shareIntentDisabled, resetOnBackground: false }}>
      <SafeAreaProvider>
        <AuthProvider>
          <Themed />
        </AuthProvider>
      </SafeAreaProvider>
    </ShareIntentProvider>
  );
}

function Themed() {
  const { me } = useAuth();
  return (
    <ThemeProvider firmName={me?.firm.name} theme={me?.firm.theme}>
      <Navigator />
      <PrivacyCover />
    </ThemeProvider>
  );
}

function Navigator() {
  const { status } = useAuth();
  const t = useTheme();

  useEffect(() => {
    // iOS: blur the app-switcher snapshot so documents never show there (Android uses FLAG_SECURE per screen).
    if (Platform.OS === "ios") void ScreenCapture.enableAppSwitcherProtectionAsync(0.9).catch(() => {});
  }, []);

  if (status === "loading") {
    return (
      <View style={[styles.center, { backgroundColor: t.bg }]}>
        <ActivityIndicator color={t.primary} />
      </View>
    );
  }
  return (
    <>
      <StatusBar style={t.onPrimary === "#FFFFFF" ? "light" : "dark"} />
      <Stack
        screenOptions={{
          headerStyle: { backgroundColor: t.primary },
          headerTintColor: t.onPrimary,
          contentStyle: { backgroundColor: t.bg },
        }}
      >
        <Stack.Protected guard={status === "signedOut"}>
          <Stack.Screen name="login" options={{ headerShown: false }} />
        </Stack.Protected>
        <Stack.Protected guard={status === "mfa"}>
          <Stack.Screen name="mfa" options={{ title: "Two-step verification" }} />
        </Stack.Protected>
        <Stack.Protected guard={status === "locked"}>
          <Stack.Screen name="unlock" options={{ headerShown: false }} />
        </Stack.Protected>
        <Stack.Protected guard={status === "signedIn"}>
          <Stack.Screen name="(app)" options={{ headerShown: false }} />
        </Stack.Protected>
        <Stack.Screen name="demo" options={{ title: "Try the demo" }} />
      </Stack>
    </>
  );
}

/** Covers the UI whenever the app is not in the foreground (app switcher, notification shade). */
function PrivacyCover() {
  const t = useTheme();
  const [hidden, setHidden] = useState(false);
  useEffect(() => {
    if (Platform.OS === "web") return;
    const sub = AppState.addEventListener("change", (s) => setHidden(s !== "active"));
    return () => sub.remove();
  }, []);
  if (!hidden) return null;
  return (
    <View style={[StyleSheet.absoluteFill, styles.center, { backgroundColor: t.primary }]} pointerEvents="none">
      <Text style={{ color: t.onPrimary, fontSize: 18, fontWeight: "600" }}>{t.firmName}</Text>
    </View>
  );
}

const styles = StyleSheet.create({ center: { flex: 1, alignItems: "center", justifyContent: "center" } });
