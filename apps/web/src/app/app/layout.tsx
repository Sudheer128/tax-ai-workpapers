"use client";
import { useEffect, useState, type ReactNode } from "react";
import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { can as roleCan, type ApiError, type BillingPlan, type Me, type Permission } from "@taxai/shared-ts";
import { API_ERROR_EVENT, api, demoSession } from "@/lib/api";
import { useQuery } from "@/lib/hooks";
import { ROLE_LABEL, SessionProvider } from "@/lib/session";
import { EvidenceProvider } from "@/components/evidence";
import { CommandBarProvider, SearchTrigger } from "@/components/command-bar";
import { ThemeSwitch, ThemeSync } from "@/components/theme";
import { ErrorBox, Loading, cx } from "@/components/ui";

const NAV: { href: string; label: string; perm: Permission; exact?: boolean }[] = [
  { href: "/app", label: "Dashboard", perm: "read", exact: true },
  { href: "/app/clients", label: "Clients", perm: "read" },
  { href: "/app/engagements", label: "Engagements", perm: "read" },
  { href: "/app/tasks", label: "My tasks", perm: "read" },
  { href: "/app/research", label: "Research", perm: "read" },
  { href: "/app/outbox", label: "Outbox", perm: "read" },
  { href: "/app/portal", label: "Requests & uploads", perm: "client_portal" },
  { href: "/app/settings", label: "Settings", perm: "read" },
];

export default function AppLayout({ children }: { children: ReactNode }) {
  const router = useRouter();
  const path = usePathname();
  const me = useQuery<Me>(() => api.auth.me(), []);
  const [creditsBanner, setCreditsBanner] = useState<string | null>(null);
  const [menu, setMenu] = useState(false);
  const staff = !!me.data && me.data.role !== "client";
  const credits = useQuery<BillingPlan>(() => api.platform.billingPlan(), [staff], staff);
  // Home and engagement screens draw their own full-width navy band under the header.
  const fullBleed = path === "/app" || /^\/app\/engagements\/[^/]+(\/|$)/.test(path);

  // Global 401 / 402 handling. 403 and 409 are shown inline where they happen.
  useEffect(() => {
    function onErr(ev: Event) {
      const err = (ev as CustomEvent<ApiError>).detail;
      const here = window.location.pathname + window.location.search;
      if (err.status === 401) {
        if (demoSession.get() && !err.needsMfa) { demoSession.clear(); router.replace("/?demo_expired=1#try"); return; }
        router.replace(err.needsMfa ? `/mfa?mode=verify&next=${encodeURIComponent(here)}` : `/login?expired=1&next=${encodeURIComponent(here)}`);
      } else if (err.status === 402) setCreditsBanner(err.message);
    }
    window.addEventListener(API_ERROR_EVENT, onErr);
    return () => window.removeEventListener(API_ERROR_EVENT, onErr);
  }, [router]);

  // Tenant theme (F-056).
  useEffect(() => {
    const c = me.data?.firm.theme?.primary_color;
    if (c && /^#[0-9a-f]{3,8}$/i.test(c)) document.documentElement.style.setProperty("--brand", c);
  }, [me.data]);

  // Client-role users only use the portal.
  useEffect(() => {
    if (me.data?.role === "client" && !path.startsWith("/app/portal")) router.replace("/app/portal");
  }, [me.data, path, router]);

  if (me.loading && !me.data) return <div className="p-8"><Loading label="Loading your workspace…" /></div>;
  if (me.error && !me.data) return <div className="mx-auto max-w-lg p-8"><ErrorBox error={me.error} title="Could not load your session" /><Link className="mt-3 inline-block underline" href="/login">Log in</Link></div>;
  const m = me.data!;
  // Staff see the firm workspace; client-role users see only the portal (admins can preview the portal from Settings).
  const nav = NAV.filter((n) => (m.role === "client" ? n.perm === "client_portal" : n.perm !== "client_portal" && roleCan(m.role, n.perm)));
  const logo = m.firm.theme?.logo_url;
  const can = (p: Permission) => roleCan(m.role, p);

  async function logout() {
    demoSession.clear();
    await api.auth.logout().catch(() => {});
    router.replace("/login");
  }
  async function switchFirm(id: string) {
    await api.auth.switchFirm(id);
    window.location.assign("/app");
  }

  return (
    <SessionProvider me={m} reload={me.reload}>
      <EvidenceProvider>
        <CommandBarProvider>
          <ThemeSync />
          <div className="min-h-screen">
            <header className="sticky top-0 z-30 border-b border-band-line bg-band text-[#ffffff]">
              <div className="mx-auto flex max-w-[1400px] items-center gap-4 px-4 py-2.5 sm:px-6">
                <Link href={m.role === "client" ? "/app/portal" : "/app"} aria-label="Home" className="shrink-0">
                  {/* eslint-disable-next-line @next/next/no-img-element */}
                  {logo ? <img src={logo} alt={`${m.firm.name} logo`} className="h-7 max-w-32 rounded bg-[#ffffff] object-contain p-0.5" /> : <Wordmark />}
                </Link>
                <button className="ml-auto inline-flex h-10 w-10 items-center justify-center rounded-lg border border-band-line lg:hidden" aria-label="Menu" aria-expanded={menu} aria-controls="appnav" onClick={() => setMenu(!menu)}>
                  <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" aria-hidden="true"><path d="M4 7h16M4 12h16M4 17h16" /></svg>
                </button>
                <nav id="appnav" aria-label="App" className={cx(menu ? "flex" : "hidden", "absolute left-0 right-0 top-full flex-col gap-1 border-b border-band-line bg-band p-3 lg:static lg:flex lg:flex-row lg:items-center lg:gap-0.5 lg:border-0 lg:p-0")}>
                  {nav.map((n) => {
                    const active = n.exact ? path === n.href : path.startsWith(n.href);
                    return <Link key={n.href} href={n.href} onClick={() => setMenu(false)} aria-current={active ? "page" : undefined}
                      className={cx("rounded-lg px-3 py-2 text-sm font-medium transition", active ? "bg-band-2 text-[#ffffff]" : "text-band-muted hover:text-[#ffffff]")}>{n.label}</Link>;
                  })}
                  {menu && (
                    <div className="mt-2 flex flex-wrap items-center gap-3 border-t border-band-line pt-3 lg:hidden">
                      <ThemeSwitch />
                      <span className="text-sm text-band-muted">{m.user.name} · {ROLE_LABEL[m.role] ?? m.role}</span>
                      <button onClick={logout} className="ml-auto rounded-lg border border-band-line px-3 py-1.5 text-sm">{m.firm.is_demo ? "Exit demo" : "Log out"}</button>
                    </div>
                  )}
                </nav>
                <div className="hidden min-w-0 flex-1 justify-center xl:flex">
                  {m.role !== "client" && <SearchTrigger className="max-w-sm" />}
                </div>
                <div className="hidden items-center gap-3 lg:ml-auto lg:flex xl:ml-0">
                  {credits.data && m.role !== "client" && can("read") && (
                    <Link href="/app/settings/billing" title="Credits left this period"
                      className={cx("rounded-full border border-band-line px-3 py-1 text-xs font-semibold", credits.data.remaining_credits <= 0 ? "text-[#fca5a5]" : "text-band-muted hover:text-[#ffffff]")}>
                      {credits.data.remaining_credits} credits
                    </Link>
                  )}
                  <ThemeSwitch />
                  {m.firms.length > 1 && (
                    <label className="text-sm"><span className="sr-only">Switch firm</span>
                      <select className="rounded-lg border border-band-line bg-band-2 px-2 py-1.5 text-sm text-[#ffffff]" value={m.firm.id} onChange={(e) => switchFirm(e.target.value)}>
                        {m.firms.map((f) => <option key={f.id} value={f.id}>{f.name}</option>)}
                      </select>
                    </label>
                  )}
                  <details className="relative">
                    <summary className="flex cursor-pointer list-none items-center rounded-lg p-1 hover:bg-band-2" aria-label="Account menu">
                      <span className="flex h-8 w-8 items-center justify-center rounded-full bg-[#2563eb] font-display text-sm font-bold text-[#ffffff]">{initials(m.user.name)}</span>
                    </summary>
                    <div className="absolute right-0 top-full mt-2 w-64 rounded-xl border border-slate-200 bg-white p-3 text-slate-900 shadow-xl">
                      <p className="truncate text-sm font-semibold">{m.user.name}</p>
                      <p className="truncate text-xs text-slate-600">{m.firm.name} · {ROLE_LABEL[m.role] ?? m.role}</p>
                      <div className="mt-3 border-t border-slate-200 pt-2">
                        <Link href="/app/settings" className="block rounded-md px-2 py-1.5 text-sm hover:bg-slate-100">Settings</Link>
                        <button onClick={logout} className="block w-full rounded-md px-2 py-1.5 text-left text-sm hover:bg-slate-100">{m.firm.is_demo ? "Exit demo" : "Log out"}</button>
                      </div>
                    </div>
                  </details>
                </div>
              </div>
            </header>
            {m.firm.is_demo && (
              <div role="note" className="border-b border-violet-300 bg-violet-50 px-4 py-2 text-center text-sm text-violet-900">
                <strong>Demo workspace with synthetic data.</strong> Nothing here is real client data. <Link href="/signup" className="font-medium underline">Create a firm account</Link> to work with your own documents.
              </div>
            )}
            {!m.user.mfa_enabled && !m.firm.is_demo && (
              <div role="note" className="border-b border-amber-300 bg-amber-50 px-4 py-2 text-center text-sm text-amber-950">
                Two-factor authentication is not enabled on your account. <Link className="font-medium underline" href="/mfa?mode=enroll&next=/app">Set it up now</Link>.
              </div>
            )}
            {creditsBanner && (
              <div role="alert" className="flex items-center justify-center gap-3 border-b border-amber-300 bg-amber-100 px-4 py-2 text-sm text-amber-950">
                <span><strong>Out of credits:</strong> {creditsBanner}</span>
                <Link href="/app/settings/billing" className="font-medium underline">Top up</Link>
                <button onClick={() => setCreditsBanner(null)} aria-label="Dismiss" className="rounded p-1 hover:bg-amber-200">
                  <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.4" strokeLinecap="round" aria-hidden="true"><path d="M6 6l12 12M18 6L6 18" /></svg>
                </button>
              </div>
            )}
            <main id="main" className={fullBleed ? "" : "mx-auto max-w-[1400px] px-4 py-6 sm:px-6"}>{children}</main>
          </div>
        </CommandBarProvider>
      </EvidenceProvider>
    </SessionProvider>
  );
}

function initials(name: string) {
  const p = name.trim().split(/\s+/);
  return ((p[0]?.[0] ?? "") + (p.length > 1 ? p[p.length - 1][0] : "")).toUpperCase() || "?";
}

/** Product wordmark for the navy band (firms with a logo see theirs instead). */
function Wordmark() {
  return (
    <span className="inline-flex items-center gap-2 font-display text-lg font-bold tracking-tight text-[#ffffff]">
      <svg viewBox="0 0 24 24" className="h-6 w-6" aria-hidden="true"><rect x="3" y="3" width="18" height="18" rx="5" fill="#2563eb" /><path d="M7 12.5l3 3 7-7" stroke="#fff" strokeWidth="2.2" fill="none" strokeLinecap="round" strokeLinejoin="round" /></svg>
      Evidenced<span className="text-[#60a5fa]">.</span>
    </span>
  );
}
