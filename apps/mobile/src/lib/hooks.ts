import { useCallback, useEffect, useRef, useState } from "react";
import { Platform } from "react-native";
import { useFocusEffect } from "expo-router";
import * as ScreenCapture from "expo-screen-capture";
import { ApiError } from "../api/client";

export interface QueryState<T> {
  data: T | undefined;
  error: string | null;
  /** HTTP status of the error, e.g. 404 when a module is not deployed yet. */
  errorStatus: number | null;
  loading: boolean;
  reload: () => Promise<void>;
  setData: (v: T) => void;
}

export function errorMessage(e: unknown): string {
  if (e instanceof ApiError) {
    if (e.status === 404 && /^Not Found$/i.test(e.message)) return "This feature is not available on the server yet.";
    if (e.status === 403) return `Not allowed: ${e.message}`;
    return e.message;
  }
  if (e instanceof Error) return e.message;
  return String(e);
}

/** Minimal data-fetching hook; reloads when the screen regains focus. */
export function useQuery<T>(fn: () => Promise<T>, deps: unknown[] = [], opts: { refetchOnFocus?: boolean } = {}): QueryState<T> {
  const [data, setData] = useState<T | undefined>(undefined);
  const [error, setError] = useState<string | null>(null);
  const [errorStatus, setErrorStatus] = useState<number | null>(null);
  const [loading, setLoading] = useState(true);
  const fnRef = useRef(fn);
  fnRef.current = fn;
  const first = useRef(true);

  const reload = useCallback(async () => {
    setLoading(true);
    try {
      setData(await fnRef.current());
      setError(null);
      setErrorStatus(null);
    } catch (e) {
      setError(errorMessage(e));
      setErrorStatus(e instanceof ApiError ? e.status : null);
    } finally {
      setLoading(false);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, deps);

  useEffect(() => {
    void reload();
  }, [reload]);

  useFocusEffect(
    useCallback(() => {
      if (first.current) {
        first.current = false;
        return;
      }
      if (opts.refetchOnFocus !== false) void reload();
    }, [reload, opts.refetchOnFocus]),
  );

  return { data, error, errorStatus, loading, reload, setData };
}

/**
 * Mark a screen as sensitive: blocks screenshots/recording while it is focused (Android FLAG_SECURE;
 * iOS hides content in recordings). App-switcher blurring is enabled globally in the root layout.
 */
export function useSensitiveScreen(key = "sensitive") {
  useFocusEffect(
    useCallback(() => {
      if (Platform.OS === "web") return;
      void ScreenCapture.preventScreenCaptureAsync(key).catch(() => {});
      return () => {
        void ScreenCapture.allowScreenCaptureAsync(key).catch(() => {});
      };
    }, [key]),
  );
}
