/** Register this device's Expo push token with POST /devices {expo_push_token, platform}. */
import { Platform } from "react-native";
import Constants from "expo-constants";
import * as Device from "expo-device";
import * as Notifications from "expo-notifications";
import type { Api } from "../api/client";

Notifications.setNotificationHandler({
  handleNotification: async () => ({
    shouldShowBanner: true,
    shouldShowList: true,
    shouldPlaySound: false,
    shouldSetBadge: false,
  }),
});

export type PushResult = { ok: true; token: string } | { ok: false; reason: string };

export async function registerForPush(api: Api): Promise<PushResult> {
  if (Platform.OS === "web") return { ok: false, reason: "Push is not available on web." };
  if (!Device.isDevice) return { ok: false, reason: "Push needs a physical device." };
  if (Platform.OS === "android") {
    await Notifications.setNotificationChannelAsync("default", {
      name: "Default",
      importance: Notifications.AndroidImportance.DEFAULT,
    });
  }
  let { status } = await Notifications.getPermissionsAsync();
  if (status !== "granted") status = (await Notifications.requestPermissionsAsync()).status;
  if (status !== "granted") return { ok: false, reason: "Notification permission was not granted." };
  const projectId =
    (Constants.expoConfig?.extra as { eas?: { projectId?: string } } | undefined)?.eas?.projectId ??
    Constants.easConfig?.projectId;
  if (!projectId) return { ok: false, reason: "No EAS projectId configured (run `eas init`)." };
  const token = (await Notifications.getExpoPushTokenAsync({ projectId })).data;
  await api.platform.registerDevice({ expo_push_token: token, platform: Platform.OS });
  return { ok: true, token };
}
