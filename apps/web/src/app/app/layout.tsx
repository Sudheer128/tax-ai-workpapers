"use client";
import { useEffect, useState, type ReactNode } from "react";
import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { can as roleCan, type ApiError, type Me, type Permission } from "@taxai/shared-ts";
import { API_ERROR_EVENT, api, demoSession } from "@/lib/api";
import { useQuery } from "@/lib/hooks";
import { ROLE_LABEL, SessionProvider } from "@/lib/session";
import { EvidenceProvider } from "@/components/evidence";
import { Logo } from "@/components/public-shell";
import { Badge, Button, ErrorBox, Loading, cx } from "@/components/ui";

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
        <div className="min-h-screen">
          <header className="sticky top-0 z-30 border-b border-slate-200 bg-white">
            <div className="mx-auto flex max-w-[1400px] items-center gap-4 px-4 py-2.5">
              <Link href={m.role === "client" ? "/app/portal" : "/app"} aria-label="Home">
                {/* eslint-disable-next-line @next/next/no-img-element */}
                {logo ? <img src={logo} alt={`${m.firm.name} logo`} className="h-7 max-w-32 object-contain" /> : <Logo />}
              </Link>
              <button className="ml-auto rounded px-2 py-1 text-sm lg:hidden" aria-expanded={menu} aria-controls="appnav" onClick={() => setMenu(!menu)}>Menu</button>
              <nav id="appnav" aria-label="App" className={cx(menu ? "flex" : "hidden", "absolute left-0 right-0 top-full flex-col gap-1 border-b border-slate-200 bg-white p-3 lg:static lg:flex lg:flex-row lg:items-center lg:gap-1 lg:border-0 lg:p-0")}>
                {nav.map((n) => {
                  const active = n.exact ? path === n.href : path.startsWith(n.href);
                  return <Link key={n.href} href={n.href} onClick={() => setMenu(false)} aria-current={active ? "page" : undefined}
                    className={cx("rounded-md px-3 py-1.5 text-sm", active ? "bg-slate-100 font-semibold text-slate-900" : "text-slate-700 hover:bg-slate-50")}>{n.label}</Link>;
                })}
              </nav>
              <div className="hidden items-center gap-3 lg:ml-auto lg:flex">
                {m.firms.length > 1 ? (
                  <label className="text-sm"><span className="sr-only">Switch firm</span>
                    <select className="rounded border border-slate-300 px-2 py-1 text-sm" value={m.firm.id} onChange={(e) => switchFirm(e.target.value)}>
                      {m.firms.map((f) => <option key={f.id} value={f.id}>{f.name}</option>)}
                    </select>
                  </label>
                ) : <span className="text-sm font-medium text-slate-800">{m.firm.name}</span>}
                <Badge tone="blue">{ROLE_LABEL[m.role] ?? m.role}</Badge>
                <span className="text-sm text-slate-700">{m.user.name}</span>
                <Button variant="ghost" size="sm" onClick={logout}>{m.firm.is_demo ? "Exit demo" : "Log out"}</Button>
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
              <button onClick={() => setCreditsBanner(null)} aria-label="Dismiss" className="px-1">✕</button>
            </div>
          )}
          <main id="main" className="mx-auto max-w-[1400px] px-4 py-6">{children}</main>
        </div>
      </EvidenceProvider>
    </SessionProvider>
  );
}
