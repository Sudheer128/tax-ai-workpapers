/**
 * Runtime configuration. EXPO_PUBLIC_* variables are inlined at build time by Expo.
 * Android emulator: use http://10.0.2.2:8000. Physical device: use your machine's LAN IP.
 */
const raw = process.env.EXPO_PUBLIC_API_URL || "http://localhost:8000";

/** Server origin; the shared client appends "/v1". */
export const API_URL = raw.replace(/\/+$/, "");

/** Lock the app (biometric re-unlock) after it has been in the background this long. */
export const LOCK_AFTER_BACKGROUND_MS = 60_000;

/** Max upload size hint shown before upload; the server enforces the real limit. */
export const MAX_UPLOAD_MB_HINT = 25;
