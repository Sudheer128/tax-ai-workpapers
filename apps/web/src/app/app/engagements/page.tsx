"use client";
import { Suspense, useState } from "react";
import { useSearchParams } from "next/navigation";
import type { Client, Engagement } from "@taxai/shared-ts";
import { api } from "@/lib/api";
import { useQuery } from "@/lib/hooks";
import { useSession } from "@/lib/session";
import { EngagementTable } from "@/components/app-bits";
import { NewEngagementForm } from "@/components/forms";
import { Button, Card, Empty, ErrorBox, Loading, PageHeader, Select } from "@/components/ui";

function Engagements() {
  const { can } = useSession();
  const sp = useSearchParams();
  const [showNew, setShowNew] = useState(sp.get("new") === "1");
  const [fy, setFy] = useState("");
  const clients = useQuery<Client[]>(() => api.clients.list(), []);
  const q = useQuery<Engagement[]>(() => api.engagements.list(), []);
  const years = Array.from(new Set((q.data ?? []).map((e) => e.financial_year))).sort().reverse();
  const list = (q.data ?? []).filter((e) => !fy || e.financial_year === fy);
  return (
    <div className="space-y-5">
      <PageHeader title="Engagements" subtitle="Every document, reconciliation and workpaper belongs to a client, year and engagement."
        actions={can("write") && <Button onClick={() => setShowNew(!showNew)}>{showNew ? "Close" : "New engagement"}</Button>} />
      {showNew && <Card title="New engagement">{clients.loading ? <Loading /> : <NewEngagementForm clients={clients.data ?? []} engagements={q.data} />}</Card>}
      <Card title={`Engagements (${list.length})`} actions={<label className="text-sm">
        <span className="sr-only">Filter by year</span>
        <Select value={fy} onChange={(e) => setFy(e.target.value)} className="w-40"><option value="">All years</option>{years.map((y) => <option key={y}>{y}</option>)}</Select>
      </label>}>
        {q.loading ? <Loading /> : q.error ? <ErrorBox error={q.error} /> : list.length === 0 ? <Empty title="No engagements" /> : <EngagementTable items={list} clients={clients.data} />}
      </Card>
    </div>
  );
}
export default function Page() { return <Suspense><Engagements /></Suspense>; }
