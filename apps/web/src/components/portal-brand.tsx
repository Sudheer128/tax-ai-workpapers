"use client";
import Link from "next/link";
import { useEffect, useState } from "react";
import { api } from "@/lib/api";
import { Logo } from "./public-shell";

type Theme = { display_name: string | null; logo_url: string | null; primary_color: string | null; accent_color: string | null };

/** Hosts that are ours, never a firm's custom portal domain (F-056). */
const OWN_HOSTS = new Set(["localhost", "127.0.0.1", ...(process.env.NEXT_PUBLIC_APP_HOSTS ?? "").split(",").map((h) => h.trim()).filter(Boolean)]);
const KEY = "portal-brand:";

/** Before login a firm's verified custom domain shows the firm's name, logo and colour instead of ours. */
export function usePortalBranding(): Theme | null {
  const [theme, setTheme] = useState<Theme | null>(null);
  useEffect(() => {
    const host = window.location.hostname.toLowerCase();
    if (OWN_HOSTS.has(host)) return;
    let cancelled = false;
    const apply = (t: Theme | null) => {
      if (cancelled || !t) return;
      if (t.primary_color && /^#[0-9a-f]{3,8}$/i.test(t.primary_color)) document.documentElement.style.setProperty("--brand", t.primary_color);
      setTheme(t);
    };
    try {
      const cached = sessionStorage.getItem(KEY + host);
      if (cached) { apply(cached === "none" ? null : JSON.parse(cached)); return () => { cancelled = true; }; }
    } catch { /* storage blocked: just fetch */ }
    api.firm.publicBranding(host).then((t) => {
      try { sessionStorage.setItem(KEY + host, JSON.stringify(t)); } catch { /* ignore */ }
      apply(t);
    }).catch(() => {
      try { sessionStorage.setItem(KEY + host, "none"); } catch { /* ignore */ }
    });
    return () => { cancelled = true; };
  }, []);
  return theme;
}

export function PortalBrand() {
  const t = usePortalBranding();
  if (!t) return <Link href="/" className="mb-6" aria-label="Evidenced home"><Logo /></Link>;
  return (
    <div className="mb-6 flex items-center gap-3">
      {t.logo_url && <img src={t.logo_url} alt={`${t.display_name ?? "Firm"} logo`} className="h-10 max-w-40 object-contain" />}
      <span className="text-lg font-semibold text-slate-900">{t.display_name}</span>
    </div>
  );
}
