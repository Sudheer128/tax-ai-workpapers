"use client";
import { Fragment, useState } from "react";
import type { AuditEvent } from "@taxai/shared-ts";
import { api } from "@/lib/api";
import { useQuery } from "@/lib/hooks";
import { memberName, useMembers } from "@/components/comments";
import { Button, Card, Empty, ErrorBox, Input, Loading, Table, fmtDateTime, td } from "@/components/ui";

/** Append-only audit log (F-040): actor, time, action, prior value and new value. */
export default function Audit() {
  const [entityType, setEntityType] = useState("");
  const [entityId, setEntityId] = useState("");
  const [applied, setApplied] = useState({ entity_type: "", entity_id: "" });
  const [text, setText] = useState("");
  const [open, setOpen] = useState<number | null>(null);
  const q = useQuery<AuditEvent[]>(() => api.firm.audit({ entity_type: applied.entity_type || undefined, entity_id: applied.entity_id || undefined, limit: 500 }), [applied]);
  const members = useMembers();
  const rows = (q.data ?? []).filter((a) => !text || a.action.includes(text) || a.entity_type.includes(text));
  return (
    <Card title="Audit log (F-040)" actions={<span className="text-xs text-slate-600">Append-only. Shows the latest 500 events.</span>}>
      <form className="mb-3 flex flex-wrap items-end gap-2" onSubmit={(ev) => { ev.preventDefault(); setApplied({ entity_type: entityType, entity_id: entityId }); }}>
        <label className="text-sm">Entity type<Input className="mt-1 w-40" value={entityType} onChange={(ev) => setEntityType(ev.target.value)} placeholder="document" /></label>
        <label className="text-sm">Entity id<Input className="mt-1 w-72" value={entityId} onChange={(ev) => setEntityId(ev.target.value)} /></label>
        <Button type="submit" variant="secondary">Filter</Button>
        <label className="ml-auto text-sm">Search action<Input className="mt-1 w-48" value={text} onChange={(ev) => setText(ev.target.value)} placeholder="workpaper.approved" /></label>
      </form>
      {q.loading ? <Loading /> : q.error ? <ErrorBox error={q.error} /> : rows.length === 0 ? <Empty title="No events" /> : (
        <Table head={["When", "Actor", "Action", "Entity", ""]} caption="Audit events">
          {rows.map((a) => (
            <Fragment key={a.id}>
              <tr>
                <td className={`${td} whitespace-nowrap`}>{fmtDateTime(a.at)}</td>
                <td className={td}>{a.actor_id ? memberName(members.data, a.actor_id) : "system"}</td>
                <td className={`${td} font-mono text-xs`}>{a.action}</td>
                <td className={`${td} text-xs`}>{a.entity_type} <span className="font-mono text-slate-600">{a.entity_id?.slice(0, 8)}</span></td>
                <td className={td}>{(a.before || a.after || Object.keys(a.meta ?? {}).length > 0) && <Button size="sm" variant="ghost" onClick={() => setOpen(open === a.id ? null : a.id)} aria-expanded={open === a.id}>Details</Button>}</td>
              </tr>
              {open === a.id && (
                <tr><td colSpan={5} className="bg-slate-50 px-3 py-2">
                  <div className="grid gap-3 md:grid-cols-3 text-xs">
                    <div><p className="font-semibold">Before</p><pre className="overflow-x-auto whitespace-pre-wrap">{JSON.stringify(a.before, null, 2) ?? "—"}</pre></div>
                    <div><p className="font-semibold">After</p><pre className="overflow-x-auto whitespace-pre-wrap">{JSON.stringify(a.after, null, 2) ?? "—"}</pre></div>
                    <div><p className="font-semibold">Context</p><pre className="overflow-x-auto whitespace-pre-wrap">{JSON.stringify(a.meta, null, 2)}</pre></div>
                  </div>
                </td></tr>
              )}
            </Fragment>
          ))}
        </Table>
      )}
    </Card>
  );
}
