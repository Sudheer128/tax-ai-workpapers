"use client";
import Link from "next/link";
import type { Client, Engagement, Kpis, OverdueOut, Task } from "@taxai/shared-ts";
import { api } from "@/lib/api";
import { useQuery } from "@/lib/hooks";
import { useSession } from "@/lib/session";
import { EngagementTable, TaskTable, kpiList, kpiValue } from "@/components/app-bits";
import { useMembers, memberName } from "@/components/comments";
import { ButtonLink, Card, Empty, ErrorBox, Loading, PageHeader, Stat } from "@/components/ui";

export default function Dashboard() {
  const { me, can } = useSession();
  const engagements = useQuery<Engagement[]>(() => api.engagements.list(), []);
  const clients = useQuery<Client[]>(() => api.clients.list(), []);
  const overdue = useQuery<OverdueOut>(() => api.platform.overdue(), []);
  const mine = useQuery<Task[]>(() => api.platform.myTasks({ mine: true }), []);
  const kpis = useQuery<Kpis>(() => api.platform.kpis(), [], can("review"));
  const members = useMembers();

  const open = (engagements.data ?? []).filter((e) => e.status !== "closed" && e.status !== "archived");
  const myOpen = (mine.data ?? []).filter((t) => t.status !== "done");
  const overdueList = overdue.data?.tasks ?? [];
  const overdueExceptions = overdue.data?.counts.exceptions ?? 0;

  return (
    <div className="space-y-6">
      <PageHeader title={`Good day, ${me.user.name.split(" ")[0]}`} subtitle={`${me.firm.name} · what needs attention`}
        actions={can("write") && <><ButtonLink href="/app/engagements?new=1">New engagement</ButtonLink><ButtonLink href="/app/clients?new=1" variant="secondary">New client</ButtonLink></>} />

      <div className="grid grid-cols-2 gap-3 md:grid-cols-4">
        <Stat label="Open engagements" value={engagements.loading ? "…" : open.length} href="/app/engagements" />
        <Stat label="Clients" value={clients.loading ? "…" : (clients.data?.length ?? 0)} href="/app/clients" />
        <Stat label="Overdue tasks" value={overdue.loading ? "…" : overdueList.length} href="/app/tasks?overdue=1" tone={overdueList.length ? "red" : "green"} hint={overdueExceptions ? `${overdueExceptions} overdue exceptions` : undefined} />
        <Stat label="My open tasks" value={mine.loading ? "…" : myOpen.length} href="/app/tasks" tone={myOpen.length ? "amber" : undefined} />
      </div>

      <div className="grid gap-6 xl:grid-cols-[2fr_1fr]">
        <Card title="Engagements" actions={<Link className="text-sm text-brand underline" href="/app/engagements">All engagements</Link>}>
          {engagements.loading ? <Loading /> : engagements.error ? <ErrorBox error={engagements.error} /> : open.length === 0 ? (
            <Empty title="No engagements yet">Create a client, then an engagement for a financial year. Or <Link className="underline" href="/#try">run the synthetic sample</Link>.</Empty>
          ) : <EngagementTable items={open.slice(0, 12)} clients={clients.data} />}
        </Card>
        <Card title="Overdue" actions={<Link className="text-sm text-brand underline" href="/app/tasks?overdue=1">View all</Link>}>
          {overdue.loading ? <Loading /> : overdue.error ? <ErrorBox error={overdue.error} /> : overdueList.length === 0 ? <p className="text-sm text-slate-600">Nothing overdue.</p> :
            <TaskTable items={overdueList.slice(0, 8)} memberName={(id) => memberName(members.data, id)} />}
        </Card>
      </div>

      {can("review") && (
        <Card title="Firm KPIs" actions={<Link className="text-sm text-brand underline" href="/app/settings/analytics">Funnel & analytics</Link>}>
          {kpis.loading ? <Loading /> : kpis.error ? <ErrorBox error={kpis.error} /> : (
            <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-3">
              {kpiList(kpis.data).map((k) => <Stat key={k.key} label={k.name} value={kpiValue(k)} hint={`Target: ${k.target} · n=${k.n}`} href="/app/settings/analytics" />)}
              {kpiList(kpis.data).length === 0 && <p className="text-sm text-slate-600">No KPI data yet.</p>}
            </div>
          )}
        </Card>
      )}
    </div>
  );
}
