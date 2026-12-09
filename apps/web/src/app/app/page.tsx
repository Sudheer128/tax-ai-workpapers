"use client";
import Link from "next/link";
import type { Client, Engagement, Kpis, OverdueOut, Task } from "@taxai/shared-ts";
import { api } from "@/lib/api";
import { useQuery } from "@/lib/hooks";
import { nextStep, usePulses, type Pulse } from "@/lib/pulse";
import { useSession } from "@/lib/session";
import { TaskTable, kpiList, kpiValue } from "@/components/app-bits";
import { SearchTrigger } from "@/components/command-bar";
import { useMembers, memberName } from "@/components/comments";
import { Card, Empty, ErrorBox, Loading, Stat, cx } from "@/components/ui";

const TONE_TEXT = { red: "text-red-700", amber: "text-amber-700", blue: "text-blue-700", green: "text-emerald-700", slate: "text-slate-600" } as const;

export default function Home() {
  const { me, can } = useSession();
  const engagements = useQuery<Engagement[]>(() => api.engagements.list(), []);
  const clients = useQuery<Client[]>(() => api.clients.list(), []);
  const overdue = useQuery<OverdueOut>(() => api.platform.overdue(), []);
  const mine = useQuery<Task[]>(() => api.platform.myTasks({ mine: true }), []);
  const kpis = useQuery<Kpis>(() => api.platform.kpis(), [], can("review"));
  const members = useMembers();

  const open = (engagements.data ?? []).filter((e) => e.status !== "closed" && e.status !== "archived");
  const { pulses, loading: pulsing } = usePulses(engagements.data ? open : undefined);
  const myOpen = (mine.data ?? []).filter((t) => t.status !== "done");
  const overdueList = overdue.data?.tasks ?? [];
  const clientName = (id: string) => clients.data?.find((c) => c.id === id)?.name;

  const ps = open.map((e) => pulses[e.id]).filter(Boolean) as Pulse[];
  const sum = (f: (p: Pulse) => number) => ps.reduce((a, p) => a + f(p), 0);
  const firstWith = (f: (p: Pulse) => number, tail: string) => {
    const e = open.find((x) => pulses[x.id] && f(pulses[x.id]) > 0);
    return e ? `/app/engagements/${e.id}/${tail}` : "/app/engagements";
  };
  // Riskiest first: critical exceptions, then fields to review, then everything else.
  const ranked = [...open].sort((a, b) => risk(pulses[b.id]) - risk(pulses[a.id]));
  const busy = engagements.loading || pulsing;
  const first = me.user.name.split(" ")[0];

  return (
    <div>
      <section className="bg-band px-4 pb-24 pt-10 text-[#ffffff] sm:px-6">
        <div className="mx-auto flex max-w-[820px] flex-col gap-5">
          <p className="text-center text-sm text-band-muted">Hi {first} · {me.firm.name}</p>
          <h1 className="text-balance text-center font-display text-3xl font-bold leading-tight tracking-tight sm:text-[44px]">What do you want to get done?</h1>
          <SearchTrigger big placeholder="Jump to a client or engagement, or ask a tax question…" />
          <div className="flex flex-wrap justify-center gap-2">
            {[["/app/tasks", "My tasks"], ["/app/tasks?overdue=1", "Overdue"], ["/app/engagements?new=1", "New engagement"], ["/app/clients?new=1", "New client"], ["/app/research", "Tax research"]]
              .filter(([h]) => can("write") || !h.includes("new=1"))
              .map(([href, label]) => (
                <Link key={href} href={href} className="inline-flex h-9 items-center rounded-full border border-band-line px-4 text-[13px] font-medium text-[#dce6f7] hover:bg-band-2">{label}</Link>
              ))}
          </div>
        </div>
      </section>

      <div className="mx-auto -mt-14 flex max-w-[1180px] flex-col gap-7 px-4 pb-14 sm:px-6">
        <div className="grid grid-cols-2 gap-4 lg:grid-cols-4">
          <Tile n={busy ? "…" : sum((p) => p.review)} label="Fields to review" sub={busy ? "" : `${sum((p) => p.criticalReview)} critical`} tone="text-amber-700" href={firstWith((p) => p.review, "review")} />
          <Tile n={busy ? "…" : sum((p) => p.exceptions)} label="Open exceptions" sub={busy ? "" : `${sum((p) => p.criticalExceptions)} critical · ${overdue.data?.counts.exceptions ?? 0} overdue`} tone="text-red-700" href={firstWith((p) => p.exceptions, "exceptions")} />
          <Tile n={busy ? "…" : sum((p) => p.inReview)} label="Waiting for sign-off" sub="Four-eyes approvals" tone="text-blue-700" href={firstWith((p) => p.inReview, "workpapers")} />
          <Tile n={engagements.loading ? "…" : open.length} label="Open engagements" sub={`${clients.data?.length ?? 0} clients · ${myOpen.length} tasks for you`} tone="text-slate-900" href="/app/engagements" />
        </div>

        <div className="flex flex-wrap items-start gap-5">
          <section className="min-w-0 flex-[2_1_520px] overflow-hidden rounded-2xl border border-slate-200 bg-white" aria-labelledby="pick-up">
            <div className="flex items-center justify-between border-b border-slate-200 px-5 py-4">
              <h2 id="pick-up" className="font-display text-lg font-bold">Pick up where you left off</h2>
              <Link href="/app/engagements" className="text-sm font-semibold text-brand">All engagements</Link>
            </div>
            {engagements.loading ? <div className="px-5"><Loading /></div> : engagements.error ? <div className="p-5"><ErrorBox error={engagements.error} /></div> : ranked.length === 0 ? (
              <div className="p-5"><Empty title="No engagements yet">Create a client, then an engagement for a financial year. Or <Link className="underline" href="/#try">run the synthetic sample</Link>.</Empty></div>
            ) : ranked.slice(0, 8).map((e) => {
              const base = `/app/engagements/${e.id}`;
              const p = pulses[e.id];
              const step = nextStep(p, base);
              const name = clientName(e.client_id) ?? e.name;
              return (
                <div key={e.id} className="flex items-center gap-4 border-b border-slate-100 px-5 py-3.5 last:border-b-0">
                  <span className="flex h-10 w-10 shrink-0 items-center justify-center rounded-xl bg-blue-100 font-display font-bold text-blue-700" aria-hidden="true">{name.slice(0, 1).toUpperCase()}</span>
                  <div className="flex min-w-0 flex-1 flex-col gap-0.5">
                    <Link href={base} className="truncate text-[15px] font-semibold hover:underline">{name} — {e.financial_year}</Link>
                    <Link href={step.href} className={cx("truncate text-[13px] font-medium hover:underline", TONE_TEXT[step.tone])}>{step.text}</Link>
                  </div>
                  {p?.score != null && <Score value={p.score} />}
                </div>
              );
            })}
          </section>

          <aside className="flex min-w-0 flex-[1_1_300px] flex-col gap-5">
            <section className="flex flex-col gap-3 rounded-2xl border border-slate-200 bg-white p-5" aria-labelledby="quick">
              <h2 id="quick" className="font-display text-lg font-bold">Quick actions</h2>
              {[
                { href: "/app/engagements?new=1", label: "New engagement", write: true },
                { href: "/app/clients?new=1", label: "New client", write: true },
                { href: "/app/tasks", label: "My tasks" },
                { href: "/app/research", label: "Ask tax research" },
                { href: "/app/outbox", label: "Outbox" },
              ].filter((a) => !a.write || can("write")).map((a) => (
                <Link key={a.href} href={a.href} className="flex h-12 items-center justify-between rounded-xl border border-slate-200 px-3.5 text-sm font-semibold hover:border-brand">
                  {a.label}<span aria-hidden="true" className="text-slate-500">→</span>
                </Link>
              ))}
            </section>
            <section className="rounded-2xl border border-slate-200 bg-white p-5" aria-labelledby="overdue">
              <div className="mb-2 flex items-center justify-between">
                <h2 id="overdue" className="font-display text-lg font-bold">Overdue</h2>
                <Link className="text-sm font-semibold text-brand" href="/app/tasks?overdue=1">View all</Link>
              </div>
              {overdue.loading ? <Loading /> : overdue.error ? <ErrorBox error={overdue.error} /> : overdueList.length === 0 ? <p className="text-sm text-slate-600">Nothing overdue.</p> :
                <TaskTable items={overdueList.slice(0, 5)} memberName={(id) => memberName(members.data, id)} />}
            </section>
          </aside>
        </div>

        {can("review") && (
          <Card title="Firm KPIs" actions={<Link className="text-sm font-semibold text-brand" href="/app/settings/analytics">Funnel & analytics</Link>}>
            {kpis.loading ? <Loading /> : kpis.error ? <ErrorBox error={kpis.error} /> : (
              <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-3">
                {kpiList(kpis.data).map((k) => <Stat key={k.key} label={k.name} value={kpiValue(k)} hint={`Target: ${k.target} · n=${k.n}`} href="/app/settings/analytics" />)}
                {kpiList(kpis.data).length === 0 && <p className="text-sm text-slate-600">No KPI data yet.</p>}
              </div>
            )}
          </Card>
        )}
      </div>
    </div>
  );
}

function risk(p: Pulse | undefined) {
  if (!p) return -1;
  return p.criticalExceptions * 1000 + p.review * 10 + p.exceptions + p.inReview * 5;
}

function Tile({ n, label, sub, tone, href }: { n: number | string; label: string; sub?: string; tone: string; href: string }) {
  return (
    <Link href={href} className="flex flex-col gap-1.5 rounded-2xl border border-slate-200 bg-white p-5 shadow-[0_10px_30px_rgba(10,31,68,0.08)] transition hover:border-brand">
      <span className={cx("font-display text-[44px] font-bold leading-none", tone)}>{n}</span>
      <span className="text-[15px] font-semibold">{label}</span>
      {sub && <span className="text-[13px] text-slate-600">{sub}</span>}
    </Link>
  );
}

function Score({ value }: { value: number }) {
  const c = 2 * Math.PI * 16;
  return (
    <span className="relative inline-flex h-11 w-11 shrink-0 items-center justify-center" title={`${value}% complete`}>
      <svg width="44" height="44" viewBox="0 0 44 44" aria-hidden="true">
        <circle cx="22" cy="22" r="16" fill="none" strokeWidth="5" className="stroke-slate-200" />
        <circle cx="22" cy="22" r="16" fill="none" strokeWidth="5" strokeLinecap="round" className="stroke-brand" strokeDasharray={`${(c * value) / 100} ${c}`} transform="rotate(-90 22 22)" />
      </svg>
      <span className="absolute text-[11px] font-bold">{value}%</span>
    </span>
  );
}
