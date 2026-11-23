import React from "react";
import { Text } from "react-native";
import { Tabs } from "expo-router";
import { isStaff, useAuth } from "../../../src/auth/AuthContext";
import { useTheme } from "../../../src/theme/ThemeContext";

const icon = (glyph: string) => ({ color }: { color: string }) => <Text style={{ color, fontSize: 18 }}>{glyph}</Text>;

export default function TabsLayout() {
  const t = useTheme();
  const { me } = useAuth();
  const staff = isStaff(me);
  return (
    <Tabs
      screenOptions={{
        headerStyle: { backgroundColor: t.primary },
        headerTintColor: t.onPrimary,
        tabBarActiveTintColor: t.primary,
        tabBarInactiveTintColor: t.muted,
      }}
    >
      <Tabs.Screen name="index" options={{ title: staff ? "Engagements" : "My engagements", tabBarIcon: icon("▤") }} />
      <Tabs.Screen name="requests" options={{ title: "Requests", href: staff ? null : undefined, tabBarIcon: icon("☑") }} />
      <Tabs.Screen name="tasks" options={{ title: "My tasks", href: staff ? undefined : null, tabBarIcon: icon("✓") }} />
      <Tabs.Screen name="outbox" options={{ title: "Outbox", href: staff ? undefined : null, tabBarIcon: icon("✉") }} />
      <Tabs.Screen name="settings" options={{ title: "Settings", tabBarIcon: icon("⚙") }} />
    </Tabs>
  );
}
