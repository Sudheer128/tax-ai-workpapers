"use client";
/**
 * Search-first navigation (design E): Ctrl/⌘ K (or "/") opens a palette that jumps to any client,
 * engagement or screen, or sends the text to tax research.
 */
import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { useRouter } from "next/navigation";
import type { Client, Engagement } from "@taxai/shared-ts";
import { api } from "@/lib/api";
import { cx } from "./ui";

type Item = { id: string; label: string; hint?: string; group: "Go to" | "Clients" | "Engagements" | "Ask"; href: string };

const SCREENS: Item[] = [
  { id: "s-home", label: "Home", group: "Go to", href: "/app" },
  { id: "s-clients", label: "Clients", group: "Go to", href: "/app/clients" },
  { id: "s-eng", label: "Engagements", group: "Go to", href: "/app/engagements" },
  { id: "s-tasks", label: "My tasks", group: "Go to", href: "/app/tasks" },
  { id: "s-research", label: "Tax research", group: "Go to", href: "/app/research" },
  { id: "s-outbox", label: "Outbox", group: "Go to", href: "/app/outbox" },
  { id: "s-settings", label: "Settings", group: "Go to", href: "/app/settings" },
  { id: "s-billing", label: "Billing & credits", group: "Go to", href: "/app/settings/billing" },
  { id: "a-client", label: "New client", group: "Go to", href: "/app/clients?new=1" },
  { id: "a-eng", label: "New engagement", group: "Go to", href: "/app/engagements?new=1" },
];

const Ctx = createContext<{ open: (q?: string) => void } | null>(null);
export function useCommandBar() {
  const v = useContext(Ctx);
  if (!v) throw new Error("useCommandBar outside CommandBarProvider");
  return v;
}

export function CommandBarProvider({ children }: { children: ReactNode }) {
  const [shown, setShown] = useState(false);
  const [seed, setSeed] = useState("");
  const open = useCallback((q?: string) => { setSeed(q ?? ""); setShown(true); }, []);

  useEffect(() => {
    function onKey(e: KeyboardEvent) {
      const t = e.target as HTMLElement | null;
      const typing = !!t && (t.tagName === "INPUT" || t.tagName === "TEXTAREA" || t.tagName === "SELECT" || t.isContentEditable);
      if ((e.key === "k" || e.key === "K") && (e.ctrlKey || e.metaKey)) { e.preventDefault(); open(); }
      else if (e.key === "/" && !typing && !e.ctrlKey && !e.metaKey && !e.altKey) { e.preventDefault(); open(); }
    }
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [open]);

  return <Ctx.Provider value={{ open }}>{children}{shown && <Palette seed={seed} onClose={() => setShown(false)} />}</Ctx.Provider>;
}

function Palette({ seed, onClose }: { seed: string; onClose: () => void }) {
  const router = useRouter();
  const [q, setQ] = useState(seed);
  const [active, setActive] = useState(0);
  const [clients, setClients] = useState<Client[]>([]);
  const [engs, setEngs] = useState<Engagement[]>([]);
  const input = useRef<HTMLInputElement>(null);

  useEffect(() => {
    input.current?.focus();
    api.clients.list().then(setClients).catch(() => {});
    api.engagements.list().then(setEngs).catch(() => {});
  }, []);

  const items = useMemo<Item[]>(() => {
    const needle = q.trim().toLowerCase();
    const clientName = (id: string) => clients.find((c) => c.id === id)?.name ?? "";
    const all: Item[] = [
      ...SCREENS,
      ...clients.map((c) => ({ id: `c-${c.id}`, label: c.name, hint: c.pan ?? undefined, group: "Clients" as const, href: `/app/clients/${c.id}` })),
      ...engs.map((e) => ({ id: `e-${e.id}`, label: `${clientName(e.client_id) || e.name} — ${e.financial_year}`, hint: e.name, group: "Engagements" as const, href: `/app/engagements/${e.id}` })),
    ];
    const hits = needle
      ? all.filter((i) => `${i.label} ${i.hint ?? ""}`.toLowerCase().includes(needle))
      : [...engs.slice(0, 5).map((e) => all.find((i) => i.id === `e-${e.id}`)!), ...SCREENS.slice(0, 6)];
    if (needle.length > 2) hits.push({ id: "ask", label: `Ask tax research: “${q.trim()}”`, group: "Ask", href: `/app/research?q=${encodeURIComponent(q.trim())}` });
    return hits.slice(0, 12);
  }, [q, clients, engs]);

  useEffect(() => { setActive(0); }, [q]);

  function go(i: Item | undefined) {
    if (!i) return;
    onClose();
    router.push(i.href);
  }
  function onKey(e: React.KeyboardEvent) {
    if (e.key === "Escape") { e.preventDefault(); onClose(); }
    else if (e.key === "ArrowDown") { e.preventDefault(); setActive((a) => Math.min(items.length - 1, a + 1)); }
    else if (e.key === "ArrowUp") { e.preventDefault(); setActive((a) => Math.max(0, a - 1)); }
    else if (e.key === "Enter") { e.preventDefault(); go(items[active]); }
  }

  let lastGroup = "";
  return (
    <div className="fixed inset-0 z-50 flex items-start justify-center bg-[#0a1f44]/50 px-4 pt-[12vh] backdrop-blur-sm" onMouseDown={onClose}>
      <div role="dialog" aria-modal="true" aria-label="Search and jump" onMouseDown={(e) => e.stopPropagation()}
        className="w-full max-w-xl overflow-hidden rounded-2xl border border-slate-200 bg-white shadow-2xl">
        <div className="flex items-center gap-3 border-b border-slate-200 px-4">
          <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" className="text-slate-500" aria-hidden="true"><path d="M11 18a7 7 0 1 0 0-14 7 7 0 0 0 0 14zM21 21l-4.3-4.3" /></svg>
          <input ref={input} value={q} onChange={(e) => setQ(e.target.value)} onKeyDown={onKey} aria-label="Search clients, engagements and screens, or ask a tax question"
            role="combobox" aria-expanded="true" aria-controls="cmd-list" aria-activedescendant={items[active] ? `cmd-${items[active].id}` : undefined}
            placeholder="Jump to a client, engagement or screen — or ask a question" className="h-14 flex-1 bg-transparent text-base text-slate-900 outline-none placeholder:text-slate-500 focus-visible:outline-none" />
          <kbd className="rounded border border-slate-300 px-1.5 py-0.5 text-[11px] text-slate-600">Esc</kbd>
        </div>
        <ul id="cmd-list" role="listbox" className="max-h-[50vh] overflow-y-auto p-2">
          {items.length === 0 && <li className="px-3 py-6 text-center text-sm text-slate-600">No matches.</li>}
          {items.map((i, n) => {
            const header = i.group !== lastGroup ? i.group : null;
            lastGroup = i.group;
            return (
              <li key={i.id} role="presentation">
                {header && <p className="px-3 pb-1 pt-2 text-[11px] font-semibold uppercase tracking-wider text-slate-600">{header}</p>}
                <button id={`cmd-${i.id}`} role="option" aria-selected={n === active} onMouseEnter={() => setActive(n)} onClick={() => go(i)}
                  className={cx("flex w-full items-center justify-between gap-3 rounded-lg px-3 py-2.5 text-left text-sm", n === active ? "bg-blue-50 text-slate-900" : "text-slate-800")}>
                  <span className="truncate font-medium">{i.label}</span>
                  {i.hint && <span className="truncate text-xs text-slate-600">{i.hint}</span>}
                </button>
              </li>
            );
          })}
        </ul>
        <div className="flex gap-4 border-t border-slate-200 px-4 py-2 text-[11px] text-slate-600">
          <span>↑ ↓ to move</span><span>Enter to open</span><span>Ctrl K or / from anywhere</span>
        </div>
      </div>
    </div>
  );
}

/** The search box as drawn in the navy band; clicking it opens the palette. */
export function SearchTrigger({ big, placeholder, className }: { big?: boolean; placeholder?: string; className?: string }) {
  const { open } = useCommandBar();
  return (
    <button type="button" onClick={() => open()}
      className={cx("flex w-full items-center gap-3 text-left transition",
        big ? "h-16 rounded-2xl bg-white pl-5 pr-2.5 text-[17px] text-slate-600 shadow-[0_12px_40px_rgba(0,0,0,0.25)] dark:border dark:border-band-line dark:bg-band-2"
          : "h-10 rounded-[10px] border border-band-line bg-band-2 px-3.5 text-sm text-band-muted hover:text-[#ffffff]", className)}>
      <svg width={big ? 22 : 16} height={big ? 22 : 16} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" aria-hidden="true"><path d="M11 18a7 7 0 1 0 0-14 7 7 0 0 0 0 14zM21 21l-4.3-4.3" /></svg>
      <span className="flex-1 truncate">{placeholder ?? "Search or jump to…"}</span>
      {big ? <span className="inline-flex h-11 items-center rounded-xl bg-[#2563eb] px-[18px] text-sm font-bold text-[#ffffff]">Go</span>
        : <kbd className="rounded border border-band-line px-1.5 py-0.5 text-[11px]">Ctrl K</kbd>}
    </button>
  );
}
