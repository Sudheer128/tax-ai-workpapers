"use client";
/**
 * Light / dark / auto theme for the signed-in app (design E).
 * The choice is kept per browser in localStorage. "system" follows the OS setting.
 * Public pages (landing, login, share links) stay light: the theme only applies under /app.
 */
import { useCallback, useEffect, useSyncExternalStore } from "react";
import { THEME_KEY } from "@/lib/theme-boot";
import { cx } from "./ui";

export type ThemePref = "light" | "dark" | "system";
const KEY = THEME_KEY;
const EVENT = "taxai-theme-change";

function readPref(): ThemePref {
  try {
    const v = localStorage.getItem(KEY);
    return v === "light" || v === "dark" ? v : "system";
  } catch { return "system"; }
}
function systemDark() { return typeof window !== "undefined" && window.matchMedia("(prefers-color-scheme: dark)").matches; }
function apply(pref: ThemePref) {
  const dark = pref === "dark" || (pref === "system" && systemDark());
  if (dark) document.documentElement.setAttribute("data-theme", "dark");
  else document.documentElement.removeAttribute("data-theme");
}

function subscribe(cb: () => void) {
  window.addEventListener(EVENT, cb);
  window.addEventListener("storage", cb);
  return () => { window.removeEventListener(EVENT, cb); window.removeEventListener("storage", cb); };
}

export function useTheme(): [ThemePref, (p: ThemePref) => void] {
  const pref = useSyncExternalStore(subscribe, readPref, () => "system" as ThemePref);
  const set = useCallback((p: ThemePref) => {
    try { localStorage.setItem(KEY, p); } catch { /* private mode: still applies for this page */ }
    apply(p);
    window.dispatchEvent(new Event(EVENT));
  }, []);
  return [pref, set];
}

/** Mount once inside the app shell: applies the theme, follows OS changes in "system" mode, resets on leaving /app. */
export function ThemeSync() {
  const [pref] = useTheme();
  useEffect(() => {
    apply(pref);
    if (pref !== "system") return;
    const mq = window.matchMedia("(prefers-color-scheme: dark)");
    const on = () => apply("system");
    mq.addEventListener("change", on);
    return () => mq.removeEventListener("change", on);
  }, [pref]);
  useEffect(() => () => document.documentElement.removeAttribute("data-theme"), []);
  return null;
}

const ICONS: Record<ThemePref, string> = {
  light: "M12 17a5 5 0 1 0 0-10 5 5 0 0 0 0 10zM12 1v2M12 21v2M4.2 4.2l1.4 1.4M18.4 18.4l1.4 1.4M1 12h2M21 12h2M4.2 19.8l1.4-1.4M18.4 5.6l1.4-1.4",
  dark: "M21 12.8A9 9 0 1 1 11.2 3a7 7 0 0 0 9.8 9.8z",
  system: "M3 4h18v12H3zM8 20h8M12 16v4",
};
const LABELS: Record<ThemePref, string> = { light: "Light theme", dark: "Dark theme", system: "Match system theme" };

/** Segmented Light / Dark / Auto switch, drawn for the navy header band. */
export function ThemeSwitch({ className }: { className?: string }) {
  const [pref, set] = useTheme();
  return (
    <div role="group" aria-label="Theme" className={cx("inline-flex gap-0.5 rounded-[10px] border border-band-line bg-band p-[3px]", className)}>
      {(["light", "dark", "system"] as ThemePref[]).map((p) => (
        <button key={p} type="button" aria-label={LABELS[p]} title={LABELS[p]} aria-pressed={pref === p} onClick={() => set(p)}
          className={cx("inline-flex h-7 w-8 items-center justify-center rounded-[7px] transition",
            pref === p ? "bg-[#ffffff] text-[#0a1f44] dark:bg-band-line dark:text-[#ffffff]" : "text-band-muted hover:text-[#ffffff]")}>
          <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><path d={ICONS[p]} /></svg>
        </button>
      ))}
    </div>
  );
}
