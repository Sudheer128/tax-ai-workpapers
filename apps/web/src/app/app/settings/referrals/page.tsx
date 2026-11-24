"use client";
import type { Referral } from "@taxai/shared-ts";
import { api } from "@/lib/api";
import { useAction, useQuery } from "@/lib/hooks";
import { Button, Card, Empty, ErrorBox, Loading, Table, fmtDate, td } from "@/components/ui";

/** Referral / partner attribution (F-065). Rewards depend only on sign-ups, never on client data. */
export default function Referrals() {
  const q = useQuery<Referral[]>(() => api.platform.referrals(), []);
  const create = useAction(async () => { const r = await api.platform.createReferral({}); q.setData((p) => [r, ...(p ?? [])]); });
  return (
    <Card title="Invite other firms (F-065)" actions={<Button onClick={() => create.run()} busy={create.busy}>New invite link</Button>}>
      <p className="mb-3 text-sm text-slate-700">Share a link with accountants you know. We count sign-ups and activated firms only — nothing about your clients or their documents is ever used.</p>
      <ErrorBox error={create.error} />
      {q.loading ? <Loading /> : q.error ? <ErrorBox error={q.error} /> : (q.data ?? []).length === 0 ? <Empty title="No invite links yet" /> : (
        <Table head={["Link", "Clicks", "Sign-ups", "Reward credits", "Created", ""]} caption="Referral links">
          {q.data!.map((r) => {
            const url = r.invite_url;
            return <tr key={r.code}><td className={`${td} break-all font-mono text-xs`}>{url}{r.label && <span className="block font-sans text-slate-600">{r.label}</span>}{!r.active && <span className="block font-sans text-red-700">inactive</span>}</td><td className={`${td} num`}>{r.clicks}</td><td className={`${td} num`}>{r.signups}</td><td className={`${td} num`}>{r.reward_credits}</td><td className={td}>{fmtDate(r.created_at)}</td><td className={td}><Button size="sm" variant="secondary" onClick={() => navigator.clipboard?.writeText(url)}>Copy</Button></td></tr>;
          })}
        </Table>
      )}
    </Card>
  );
}
