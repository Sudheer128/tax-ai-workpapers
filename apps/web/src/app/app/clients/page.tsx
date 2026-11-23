"use client";
import { Suspense, useState } from "react";
import Link from "next/link";
import { useSearchParams } from "next/navigation";
import type { Client } from "@taxai/shared-ts";
import { api } from "@/lib/api";
import { useQuery } from "@/lib/hooks";
import { useSession } from "@/lib/session";
import { NewClientForm } from "@/components/forms";
import { Button, Card, Empty, ErrorBox, Input, Loading, PageHeader, Table, td, humanize } from "@/components/ui";

function Clients() {
  const { can } = useSession();
  const sp = useSearchParams();
  const [showNew, setShowNew] = useState(sp.get("new") === "1");
  const [filter, setFilter] = useState("");
  const q = useQuery<Client[]>(() => api.clients.list(), []);
  const list = (q.data ?? []).filter((c) => !filter || c.name.toLowerCase().includes(filter.toLowerCase()) || (c.pan ?? "").includes(filter.toUpperCase()));
  return (
    <div className="space-y-5">
      <PageHeader title="Clients" subtitle="Clients, their entities (branches, subsidiaries) and engagements." actions={can("write") && <Button onClick={() => setShowNew(!showNew)}>{showNew ? "Close" : "New client"}</Button>} />
      {showNew && <Card title="New client"><NewClientForm onCreated={(c) => { q.setData((p) => [...(p ?? []), c]); setShowNew(false); }} /></Card>}
      <Card title={`All clients (${q.data?.length ?? 0})`} actions={<label className="text-sm"><span className="sr-only">Filter clients</span><Input placeholder="Filter by name or PAN" value={filter} onChange={(e) => setFilter(e.target.value)} className="w-56" /></label>}>
        {q.loading ? <Loading /> : q.error ? <ErrorBox error={q.error} /> : list.length === 0 ? <Empty title="No clients">Add your first client to start an engagement.</Empty> : (
          <Table head={["Name", "PAN", "Type"]} caption="Clients">
            {list.map((c) => <tr key={c.id}><td className={td}><Link className="font-medium text-brand hover:underline" href={`/app/clients/${c.id}`}>{c.name}</Link></td><td className={`${td} font-mono`}>{c.pan ?? "—"}</td><td className={td}>{humanize(c.client_type)}</td></tr>)}
          </Table>
        )}
      </Card>
    </div>
  );
}
export default function Page() { return <Suspense><Clients /></Suspense>; }
