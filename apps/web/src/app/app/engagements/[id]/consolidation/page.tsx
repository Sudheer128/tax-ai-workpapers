"use client";
import { useState } from "react";
import Link from "next/link";
import type { Entity } from "@taxai/shared-ts";
import { api } from "@/lib/api";
import { useAction, useQuery } from "@/lib/hooks";
import { useEngagement } from "@/lib/engagement";
import { useSession } from "@/lib/session";
import { AutoResult } from "@/components/auto-table";
import { Badge, Button, Card, ErrorBox, Loading } from "@/components/ui";

export default function Consolidation() {
  const { engagement: e } = useEngagement();
  const { can } = useSession();
  const entities = useQuery<Entity[]>(() => api.clients.entities(e.client_id), [e.client_id]);
  const [out, setOut] = useState<Record<string, unknown> | null>(null);
  const run = useAction(async () => setOut(await api.workpapers.consolidation(e.id)));
  return (
    <div className="space-y-5">
      <Card title="Consolidated entity / branch workpapers (F-030)" actions={can("write") && <Button onClick={() => run.run()} busy={run.busy}>Build consolidated pack</Button>}>
        <p className="mb-3 text-sm text-slate-700">Combines each entity’s figures, applies intercompany eliminations as explicit rows with evidence, and lists every difference so it can be explained and traced.</p>
        {entities.loading ? <Loading /> : entities.error ? <ErrorBox error={entities.error} /> : (
          <div className="flex flex-wrap gap-2">
            {(entities.data ?? []).map((x) => <Badge key={x.id} tone={x.kind === "primary" ? "blue" : "slate"}>{x.name} · {x.kind}{x.gstin ? ` · ${x.gstin}` : ""}</Badge>)}
            <Link href={`/app/clients/${e.client_id}`} className="text-sm text-brand underline">Manage entities</Link>
          </div>
        )}
        {(entities.data?.length ?? 0) < 2 && <p className="mt-2 text-sm text-amber-900">Add at least one branch or subsidiary to consolidate.</p>}
        <div className="mt-3"><ErrorBox error={run.error} /></div>
      </Card>
      {out && <Card title="Consolidated pack"><AutoResult data={out} engagementId={e.id} /></Card>}
    </div>
  );
}
