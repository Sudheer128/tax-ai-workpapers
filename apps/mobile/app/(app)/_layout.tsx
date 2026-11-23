import React, { useEffect, useRef } from "react";
import { Stack, useRouter } from "expo-router";
import { useShareIntentContext } from "expo-share-intent";
import * as Notifications from "expo-notifications";
import { useAuth } from "../../src/auth/AuthContext";
import { registerForPush } from "../../src/lib/push";
import { useTheme } from "../../src/theme/ThemeContext";

export default function AppLayout() {
  const t = useTheme();
  const { api, me } = useAuth();
  const router = useRouter();
  const { hasShareIntent } = useShareIntentContext();
  const pushDone = useRef<string | null>(null);

  // Files shared into the app from WhatsApp / email (F-008 mobile) open the intake screen once signed in.
  useEffect(() => {
    if (hasShareIntent) router.push("/share-intake");
  }, [hasShareIntent, router]);

  // Register for push once per signed-in user+firm (POST /devices). Failure is non-fatal.
  useEffect(() => {
    const key = me ? `${me.user.id}:${me.firm.id}` : null;
    if (!key || pushDone.current === key || me?.firm.is_demo) return;
    pushDone.current = key;
    registerForPush(api).catch(() => {});
  }, [api, me]);

  // Tapping a notification with data.url (e.g. "/exceptions/<id>") deep-links into the app.
  useEffect(() => {
    const sub = Notifications.addNotificationResponseReceivedListener((r) => {
      const url = (r.notification.request.content.data as { url?: unknown } | undefined)?.url;
      if (typeof url === "string" && url.startsWith("/")) router.push(url as never);
    });
    return () => sub.remove();
  }, [router]);

  return (
    <Stack
      screenOptions={{
        headerStyle: { backgroundColor: t.primary },
        headerTintColor: t.onPrimary,
        contentStyle: { backgroundColor: t.bg },
        headerBackTitle: "Back",
      }}
    >
      <Stack.Screen name="(tabs)" options={{ headerShown: false }} />
      <Stack.Screen name="engagements/[id]/index" options={{ title: "Engagement" }} />
      <Stack.Screen name="engagements/[id]/scan" options={{ title: "Scan & upload" }} />
      <Stack.Screen name="engagements/[id]/checklist" options={{ title: "Document checklist" }} />
      <Stack.Screen name="engagements/[id]/exceptions" options={{ title: "Exceptions" }} />
      <Stack.Screen name="engagements/[id]/workpapers" options={{ title: "Workpapers" }} />
      <Stack.Screen name="engagements/[id]/ask" options={{ title: "Ask your documents" }} />
      <Stack.Screen name="engagements/[id]/coding" options={{ title: "AI coding suggestions" }} />
      <Stack.Screen name="engagements/[id]/tasks" options={{ title: "Tasks" }} />
      <Stack.Screen name="exceptions/[id]" options={{ title: "Exception" }} />
      <Stack.Screen name="workpapers/[id]" options={{ title: "Workpaper" }} />
      <Stack.Screen name="documents/[id]" options={{ title: "Document" }} />
      <Stack.Screen name="evidence" options={{ title: "Evidence" }} />
      <Stack.Screen name="comments" options={{ title: "Comments" }} />
      <Stack.Screen name="share-intake" options={{ title: "Shared files" }} />
    </Stack>
  );
}
