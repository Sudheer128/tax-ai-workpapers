/**
 * Session state for the mobile app (F-051 on mobile).
 *  - Bearer token only, stored in expo-secure-store; no cookies (credentials: "omit").
 *  - MFA: verify (TOTP) when enabled, or enrol (setup → enable) when the firm requires it.
 *  - Biometric unlock (expo-local-authentication) gates a stored session at app start and after
 *    LOCK_AFTER_BACKGROUND_MS in the background.
 *  - Remote logout: any 401 (session revoked/expired on the server) clears the token and returns to
 *    login with a notice. "mfa required" 401s route to the MFA screen instead.
 */
import React, { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState } from "react";
import { AppState, Platform } from "react-native";
import * as LocalAuthentication from "expo-local-authentication";
import { API_BASE, LOCK_AFTER_BACKGROUND_MS } from "../config";
import { createApi, createHttp, type Api } from "../api/client";
import type { Me } from "../api/types";
import { deleteSecret, getSecret, KEYS, setSecret } from "../lib/secure";
import { purgeTemp } from "../lib/tempfiles";

export type AuthStatus = "loading" | "signedOut" | "locked" | "mfa" | "signedIn";
export type MfaMode = "verify" | "enroll";

interface AuthState {
  status: AuthStatus;
  mfaMode: MfaMode;
  me: Me | null;
  notice: string | null;
  biometricEnabled: boolean;
  api: Api;
  login(email: string, password: string): Promise<void>;
  verifyMfa(code: string): Promise<void>;
  enrollStart(): Promise<{ secret: string; otpauth_uri: string }>;
  enrollFinish(code: string): Promise<void>;
  startDemo(): Promise<string>;
  unlock(): Promise<boolean>;
  setBiometric(enabled: boolean): Promise<string | null>;
  refreshMe(): Promise<void>;
  switchFirm(firmId: string): Promise<void>;
  logout(notice?: string): Promise<void>;
  clearNotice(): void;
}

const Ctx = createContext<AuthState | null>(null);

export async function biometricAvailable(): Promise<boolean> {
  if (Platform.OS === "web") return false;
  return (await LocalAuthentication.hasHardwareAsync()) && (await LocalAuthentication.isEnrolledAsync());
}

export function AuthProvider({ children }: { children: React.ReactNode }) {
  const tokenRef = useRef<string | null>(null);
  const [status, setStatus] = useState<AuthStatus>("loading");
  const [mfaMode, setMfaMode] = useState<MfaMode>("verify");
  const [me, setMe] = useState<Me | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [biometricEnabled, setBiometricEnabled] = useState(false);
  const statusRef = useRef<AuthStatus>("loading");
  statusRef.current = status;
  const unauthorizedRef = useRef<(detail: string) => void>(() => {});

  const api = useMemo(
    () =>
      createApi(
        createHttp({
          baseUrl: API_BASE,
          getToken: () => tokenRef.current,
          onUnauthorized: (d) => unauthorizedRef.current(d),
        }),
      ),
    [],
  );

  const clearLocal = useCallback(async () => {
    tokenRef.current = null;
    setMe(null);
    await deleteSecret(KEYS.token);
    purgeTemp();
  }, []);

  const loadMe = useCallback(async () => {
    const m = await api.auth.me();
    setMe(m);
    setStatus("signedIn");
  }, [api]);

  unauthorizedRef.current = (detail: string) => {
    if (!tokenRef.current) return;
    if (detail === "mfa required") {
      setMfaMode("verify");
      setStatus("mfa");
      return;
    }
    if (statusRef.current === "signedOut") return;
    void clearLocal().then(() => {
      setNotice("Your session ended (signed out on another device, revoked by an admin, or expired). Please sign in again.");
      setStatus("signedOut");
    });
  };

  // Boot: purge leftovers, restore the token, gate with biometrics if enabled.
  useEffect(() => {
    (async () => {
      purgeTemp();
      const [tok, bio] = await Promise.all([getSecret(KEYS.token), getSecret(KEYS.biometric)]);
      const bioOn = bio === "1";
      setBiometricEnabled(bioOn);
      if (!tok) return setStatus("signedOut");
      tokenRef.current = tok;
      if (bioOn && (await biometricAvailable())) return setStatus("locked");
      try {
        await loadMe();
      } catch (e) {
        // 401s are handled by the unauthorized hook; anything else is a connectivity problem.
        if (statusRef.current === "loading") {
          setNotice(`Could not reach the server at ${API_BASE}. ${e instanceof Error ? e.message : ""}`);
          setStatus("signedOut");
        }
      }
    })();
  }, [loadMe]);

  // Re-lock after time in the background.
  useEffect(() => {
    let backgroundedAt = 0;
    const sub = AppState.addEventListener("change", (s) => {
      if (s === "background") backgroundedAt = Date.now();
      if (s === "active" && backgroundedAt && statusRef.current === "signedIn") {
        const away = Date.now() - backgroundedAt;
        backgroundedAt = 0;
        if (away > LOCK_AFTER_BACKGROUND_MS) {
          getSecret(KEYS.biometric).then((b) => {
            if (b === "1") setStatus("locked");
          });
        }
      }
    });
    return () => sub.remove();
  }, []);

  const value: AuthState = {
    status,
    mfaMode,
    me,
    notice,
    biometricEnabled,
    api,
    async login(email, password) {
      setNotice(null);
      const r = await api.auth.login(email.trim(), password);
      tokenRef.current = r.token;
      await setSecret(KEYS.token, r.token);
      if (r.mfa_required) {
        setMfaMode("verify");
        setStatus("mfa");
      } else if (r.mfa_enroll_required) {
        setMfaMode("enroll");
        setStatus("mfa");
      } else {
        await loadMe();
      }
    },
    async verifyMfa(code) {
      await api.auth.mfaVerify(code.trim());
      await loadMe();
    },
    enrollStart: () => api.auth.mfaSetup(),
    async enrollFinish(code) {
      await api.auth.mfaEnable(code.trim());
      await loadMe();
    },
    async startDemo() {
      setNotice(null);
      const r = await api.demo.start();
      tokenRef.current = r.token;
      await setSecret(KEYS.token, r.token);
      await loadMe();
      return r.engagement_id;
    },
    async unlock() {
      const res = await LocalAuthentication.authenticateAsync({
        promptMessage: "Unlock Tax Workpapers",
        cancelLabel: "Use password",
        disableDeviceFallback: false,
      });
      if (!res.success) return false;
      try {
        await loadMe();
      } catch {
        /* 401 handler moves to signedOut */
      }
      return true;
    },
    async setBiometric(enabled) {
      if (enabled) {
        if (!(await biometricAvailable())) return "No biometrics enrolled on this device.";
        const res = await LocalAuthentication.authenticateAsync({ promptMessage: "Confirm to enable biometric unlock" });
        if (!res.success) return "Biometric check was cancelled.";
        await setSecret(KEYS.biometric, "1");
      } else {
        await deleteSecret(KEYS.biometric);
      }
      setBiometricEnabled(enabled);
      return null;
    },
    refreshMe: loadMe,
    async switchFirm(firmId) {
      await api.auth.switchFirm(firmId);
      await loadMe();
    },
    async logout(msg) {
      try {
        if (tokenRef.current) await api.auth.logout();
      } catch {
        /* already invalid server-side */
      }
      await clearLocal();
      setNotice(msg ?? null);
      setStatus("signedOut");
    },
    clearNotice: () => setNotice(null),
  };

  return <Ctx.Provider value={value}>{children}</Ctx.Provider>;
}

export function useAuth(): AuthState {
  const v = useContext(Ctx);
  if (!v) throw new Error("useAuth outside AuthProvider");
  return v;
}

export function useApi(): Api {
  return useAuth().api;
}

export const STAFF_ROLES = ["firm_admin", "preparer", "reviewer"] as const;
export function isStaff(me: Me | null): boolean {
  return !!me && me.role !== "client";
}
export function canReview(me: Me | null): boolean {
  return !!me && (me.role === "reviewer" || me.role === "firm_admin");
}
export function canWrite(me: Me | null): boolean {
  return !!me && me.role !== "client";
}
