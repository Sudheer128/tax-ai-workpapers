"use client";
import { useState } from "react";
import Link from "next/link";
import { formatINR, type Entity, type Workpaper } from "@taxai/shared-ts";
import { api, saveDownload } from "@/lib/api";
import { useAction, useQuery } from "@/lib/hooks";
import { useEngagement } from "@/lib/engagement";
import { useSession } from "@/lib/session";
import { Amount } from "@/components/evidence";
import { ApprovalBanner, Badge, Button, Card, ErrorBox, Loading, Table, td } from "@/components/ui";

interface ConsolidationSummary {
  entities: { id: string; name: string; kind: string; parent_id: string | null }[];
  eliminations: { entry: string; basis: string; left_txn_id: string; right_txn_id: string; amount_paise: number }[];
  differences: { entity: string; difference_paise: number; explanation: string; txn_ids: string[] }[];
  consolidated_total_paise: number;
}

export default function Consolidation() {
  const { engagement: e } = useEngagement();
  const { can } = useSession();
  const entities = useQuery<Entity[]>(() => api.clients.entities(e.client_id), [e.client_id]);
  const [wp, setWp] = useState<Workpaper | null>(null);
  const run = useAction(async () => setWp(await api.workpapers.consolidation(e.id, { auto_match: true })));
  const dl = useAction(async () => { if (wp) saveDownload(await api.workpapers.xlsx(wp.id), `consolidation-v${wp.version}.xlsx`); });
  const sum = wp?.summary as ConsolidationSummary | null | undefined;
  const base = `/app/engagements/${e.id}`;
  return (
    <div className="space-y-5">
      <Card title="Consolidated entity / branch workpapers (F-030)" actions={can("write") && <Button onClick={() => run.run()} busy={run.busy}>Build consolidated pack</Button>}>
        <p className="mb-3 text-sm text-slate-700">Combines each entity’s ledger, applies intercompany eliminations as explicit rows with evidence, and lists every difference so it can be explained and traced. The result is a workpaper version (Draft until approved).</p>
        {entities.loading ? <Loading /> : entities.error ? <ErrorBox error={entities.error} /> : (
          <div className="flex flex-wrap gap-2">
            {(entities.data ?? []).map((x) => <Badge key={x.id} tone={x.kind === "primary" ? "blue" : "slate"}>{x.name} · {x.kind}{x.gstin ? ` · ${x.gstin}` : ""}</Badge>)}
            <Link href={`/app/clients/${e.client_id}`} className="text-sm text-brand underline">Manage entities</Link>
          </div>
        )}
        {(entities.data?.length ?? 0) < 2 && <p className="mt-2 text-sm text-amber-900">Add at least one branch or subsidiary to consolidate.</p>}
        <div className="mt-3"><ErrorBox error={run.error ?? dl.error} /></div>
      </Card>
      {wp && sum && (
        <Card title={`Consolidated pack · workpaper v${wp.version}`} actions={<><Button size="sm" onClick={() => dl.run()} busy={dl.busy}>Excel ({wp.label})</Button><Link className="text-sm text-brand underline" href={`${base}/workpapers`}>Review &amp; approve in Workpapers</Link></>}>
          <div className="space-y-4">
            <ApprovalBanner status={wp.status} />
            <p className="text-sm">Consolidated balance: <span className="num text-lg font-semibold">{formatINR(sum.consolidated_total_paise)}</span> across {sum.entities.length} entities.</p>
            <div><h3 className="mb-1 text-sm font-semibold">Eliminations ({sum.eliminations.length})</h3>
              {sum.eliminations.length === 0 ? <p className="text-sm text-slate-600">No intercompany pairs found.</p> : (
                <Table head={["Entry", "Basis", "Amount"]}>{sum.eliminations.map((x) => <tr key={x.entry}><td className={td}>{x.entry}</td><td className={td}>{x.basis}</td><td className={`${td} text-right`}><Amount paise={x.amount_paise} ev={{ refType: "transaction", refId: x.left_txn_id, label: x.entry, engagementId: e.id }} /></td></tr>)}</Table>
              )}
            </div>
            <div><h3 className="mb-1 text-sm font-semibold">Intercompany differences ({sum.differences.length})</h3>
              {sum.differences.length === 0 ? <p className="text-sm text-slate-600">No differences.</p> : (
                <Table head={["Entity", "Explanation", "Difference"]}>{sum.differences.map((x, i) => <tr key={i}><td className={td}>{x.entity}</td><td className={`${td} text-xs`}>{x.explanation}</td><td className={`${td} text-right`}><Amount paise={x.difference_paise} ev={x.txn_ids[0] ? { refType: "transaction", refId: x.txn_ids[0], label: x.entity, engagementId: e.id } : null} /></td></tr>)}</Table>
              )}
            </div>
          </div>
        </Card>
      )}
    </div>
  );
}

