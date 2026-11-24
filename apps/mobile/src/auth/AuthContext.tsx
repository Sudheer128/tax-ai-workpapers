/**
 * Session state for the mobile app (F-051 on mobile).
 *  - Bearer token only, stored in expo-secure-store; no cookies (credentials: "omit").
 *  - Login returns {token, mfa_passed, firm_id, mfa_required, mfa_enroll_required}: verify (TOTP)
 *    when MFA is enabled, or enrol (setup → enable) when the firm requires it.
 *  - Biometric unlock (expo-local-authentication) gates a stored session at app start and after
 *    LOCK_AFTER_BACKGROUND_MS in the background.
 *  - Remote logout: any 401 (session revoked/expired on the server) clears the token and returns to
 *    login with a notice. "mfa required" 401s (ApiError.needsMfa) route to the MFA screen instead.
 */
import React, { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState } from "react";
import { AppState, Platform } from "react-native";
import * as LocalAuthentication from "expo-local-authentication";
import { can } from "@taxai/shared-ts";
import { API_URL, LOCK_AFTER_BACKGROUND_MS } from "../config";
import { createMobileApi, type Api, type ApiError } from "../api/client";
import type { Me, MfaSetupOut } from "../api/types";
import { deleteSecret, getSecret, KEYS, setSecret, tokenStore } from "../lib/secure";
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
  enrollStart(): Promise<MfaSetupOut>;
  enrollFinish(code: string): Promise<void>;
  /** Starts the anonymous demo (POST /demo/start) and returns its engagement id. */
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
  const [status, setStatus] = useState<AuthStatus>("loading");
  const [mfaMode, setMfaMode] = useState<MfaMode>("verify");
  const [me, setMe] = useState<Me | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [biometricEnabled, setBiometricEnabled] = useState(false);
  const statusRef = useRef<AuthStatus>("loading");
  statusRef.current = status;
  const unauthorizedRef = useRef<(err: ApiError) => void>(() => {});

  const api = useMemo(
    () =>
      createMobileApi({
        baseUrl: API_URL,
        getToken: () => tokenStore.get(),
        onUnauthorized: (e) => unauthorizedRef.current(e),
      }),
    [],
  );

  const clearLocal = useCallback(async () => {
    setMe(null);
    await tokenStore.clear();
    purgeTemp();
  }, []);

  const loadMe = useCallback(async () => {
    const m = await api.auth.me();
    setMe(m);
    setStatus("signedIn");
  }, [api]);

  unauthorizedRef.current = (err: ApiError) => {
    if (!tokenStore.peek()) return;
    if (err.needsMfa) {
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
      const [tok, bio] = await Promise.all([tokenStore.get(), getSecret(KEYS.biometric)]);
      const bioOn = bio === "1";
      setBiometricEnabled(bioOn);
      if (!tok) return setStatus("signedOut");
      if (bioOn && (await biometricAvailable())) return setStatus("locked");
      try {
        await loadMe();
      } catch (e) {
        // 401s are handled by the unauthorized hook; anything else is a connectivity problem.
        if (statusRef.current === "loading") {
          setNotice(`Could not reach the server at ${API_URL}. ${e instanceof Error ? e.message : ""}`);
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
      const r = await api.auth.login({ email: email.trim(), password });
      await tokenStore.set(r.token);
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
      const r = await api.platform.demoStart();
      await tokenStore.set(r.token);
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
        if (tokenStore.peek()) await api.auth.logout();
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

/** Role checks mirror taxai.deps.ROLE_PERMS (via @taxai/shared-ts `can`). */
export function isStaff(me: Me | null): boolean {
  return !!me && me.role !== "client";
}
export function canWrite(me: Me | null): boolean {
  return can(me?.role, "write");
}
export function canReview(me: Me | null): boolean {
  return can(me?.role, "review");
}
export function canApprove(me: Me | null): boolean {
  return can(me?.role, "approve");
}
