"use client";
import { useState, type FormEvent } from "react";
import { ROLES, ROLE_PERMS, type Client, type Member, type Role } from "@taxai/shared-ts";
import { api } from "@/lib/api";
import { useAction, useQuery } from "@/lib/hooks";
import { ROLE_LABEL, useSession } from "@/lib/session";
import { Badge, Button, Card, ErrorBox, Loading, SelectField, Table, TextField, td } from "@/components/ui";

export default function Members() {
  const { can } = useSession();
  const members = useQuery<Member[]>(() => api.firm.members(), []);
  const clients = useQuery<Client[]>(() => api.clients.list(), []);
  return (
    <>
      <Card title="Members & roles (F-051)">
        {members.loading ? <Loading /> : members.error ? <ErrorBox error={members.error} /> : (
          <Table head={["Name", "Email", "Role", "Client"]} caption="Members">
            {(members.data ?? []).map((m) => <tr key={m.user_id}><td className={td}>{m.name}</td><td className={td}>{m.email}</td><td className={td}><Badge tone="blue">{ROLE_LABEL[m.role]}</Badge></td><td className={td}>{m.client_id ? clients.data?.find((c) => c.id === m.client_id)?.name ?? "—" : "—"}</td></tr>)}
          </Table>
        )}
      </Card>
      {can("admin") && <Invite clients={clients.data ?? []} />}
      <Card title="What each role can do">
        <Table head={["Role", "Permissions"]}>
          {ROLES.map((r) => <tr key={r}><td className={td}>{ROLE_LABEL[r]}</td><td className={td}>{ROLE_PERMS[r].map((p) => <Badge key={p} className="mr-1">{p.replace("_", " ")}</Badge>)}</td></tr>)}
        </Table>
      </Card>
    </>
  );
}

function Invite({ clients }: { clients: Client[] }) {
  const [email, setEmail] = useState("");
  const [role, setRole] = useState<Role>("preparer");
  const [clientId, setClientId] = useState("");
  const [sent, setSent] = useState<{ email: string; link: string }[]>([]);
  const inv = useAction(async () => {
    const r = await api.auth.invite({ email, role, client_id: role === "client" ? clientId : null });
    setSent((p) => [{ email, link: `${window.location.origin}/accept-invite?token=${encodeURIComponent(r.token)}` }, ...p]);
    setEmail("");
  });
  return (
    <Card title="Invite a member or client">
      <form className="grid gap-3 sm:grid-cols-[2fr_1fr_1fr_auto] sm:items-end" onSubmit={(ev: FormEvent) => { ev.preventDefault(); void inv.run(); }}>
        <TextField label="Email" type="email" value={email} onChange={(ev) => setEmail(ev.target.value)} required />
        <SelectField label="Role" value={role} onChange={(ev) => setRole(ev.target.value as Role)}>{ROLES.map((r) => <option key={r} value={r}>{ROLE_LABEL[r]}</option>)}</SelectField>
        {role === "client" ? <SelectField label="Client" value={clientId} onChange={(ev) => setClientId(ev.target.value)} required><option value="">Choose…</option>{clients.map((c) => <option key={c.id} value={c.id}>{c.name}</option>)}</SelectField> : <div />}
        <Button type="submit" busy={inv.busy} disabled={!email || (role === "client" && !clientId)}>Send invitation</Button>
      </form>
      <ErrorBox error={inv.error} />
      {sent.length > 0 && (
        <ul className="mt-3 space-y-2 text-sm">
          {sent.map((s) => <li key={s.link} className="rounded border border-slate-200 p-2"><p>Invitation for <strong>{s.email}</strong> (expires in 7 days). In production it is emailed; you can also copy the link:</p><div className="mt-1 flex gap-2"><code className="flex-1 break-all text-xs">{s.link}</code><Button size="sm" variant="secondary" onClick={() => navigator.clipboard?.writeText(s.link)}>Copy</Button></div></li>)}
        </ul>
      )}
    </Card>
  );
}
