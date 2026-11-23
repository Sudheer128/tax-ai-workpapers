/**
 * Secrets live only in the OS keystore via expo-secure-store (iOS Keychain, Android Keystore).
 * On web (smoke builds only) there is no keystore, so values are kept in memory for the tab's life.
 */
import { Platform } from "react-native";
import * as SecureStore from "expo-secure-store";

const mem = new Map<string, string>();
const OPTS: SecureStore.SecureStoreOptions = { keychainAccessible: SecureStore.WHEN_UNLOCKED_THIS_DEVICE_ONLY };

export const KEYS = {
  token: "taxai.session_token",
  biometric: "taxai.biometric_enabled",
  language: "taxai.capture_language",
} as const;

export async function getSecret(key: string): Promise<string | null> {
  if (Platform.OS === "web") return mem.get(key) ?? null;
  return SecureStore.getItemAsync(key, OPTS);
}

export async function setSecret(key: string, value: string): Promise<void> {
  if (Platform.OS === "web") {
    mem.set(key, value);
    return;
  }
  await SecureStore.setItemAsync(key, value, OPTS);
}

export async function deleteSecret(key: string): Promise<void> {
  if (Platform.OS === "web") {
    mem.delete(key);
    return;
  }
  await SecureStore.deleteItemAsync(key, OPTS);
}
