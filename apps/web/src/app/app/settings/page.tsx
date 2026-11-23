"use client";
import { useState } from "react";
import Link from "next/link";
import type { FeatureFlags, FirmSettings } from "@taxai/shared-ts";
import { api } from "@/lib/api";
import { useAction, useQuery } from "@/lib/hooks";
import { useSession } from "@/lib/session";
import { Badge, Button, Card, ErrorBox, Input, Loading, Toggle } from "@/components/ui";

export default function SecuritySettings() {
  const { me, can, reload } = useSession();
  const admin = can("admin");
  const [settings, setSettings] = useState<FirmSettings>(me.firm.settings);
  const [retention, setRetention] = useState(String(me.firm.settings.retention_days ?? ""));
  const save = useAction(async (patch: Partial<FirmSettings>) => { setSettings(await api.firm.updateSettings(patch)); await reload(); });
  const flags = useQuery<FeatureFlags>(() => api.firm.flags(), []);
  const setFlag = useAction(async (k: string, v: boolean) => { await api.firm.setFlag(k, v); flags.setData((p) => ({ ...(p ?? {}), [k]: v })); });

  return (
    <>
      <Card title="Your account">
        <div className="flex flex-wrap items-center gap-3 text-sm">
          <span>{me.user.name} · {me.user.email}</span>
          {me.user.mfa_enabled ? <Badge tone="green">Two-factor authentication on</Badge> : <><Badge tone="red">Two-factor authentication off</Badge><Link className="font-medium text-brand underline" href="/mfa?mode=enroll&next=/app/settings">Set up now</Link></>}
        </div>
      </Card>
      <Card title="Firm security (F-039, F-050, F-051)">
        {!admin && <p className="mb-2 text-sm text-slate-600">Only a firm admin can change these.</p>}
        <div className="divide-y divide-slate-100">
          <Toggle label="Require two-factor authentication for everyone" description="Members must enrol an authenticator app before using the workspace." checked={settings.require_mfa !== false} disabled={!admin || save.busy} onChange={(v) => save.run({ require_mfa: v })} />
          <Toggle label="Four-eyes review (maker-checker)" description="The person who prepared a workpaper cannot approve it." checked={settings.four_eyes !== false} disabled={!admin || save.busy} onChange={(v) => save.run({ four_eyes: v })} />
          <Toggle label="AI features" description="Master switch for every AI call (extraction fallback, explanations, copilot). See AI controls for routes." checked={settings.ai_enabled !== false} disabled={!admin || save.busy} onChange={(v) => save.run({ ai_enabled: v })} />
          <form className="flex flex-wrap items-end gap-2 py-2" onSubmit={(ev) => { ev.preventDefault(); void save.run({ retention_days: Number(retention) }); }}>
            <label className="text-sm font-medium">Document retention (days)
              <Input type="number" min={30} max={3650} value={retention} onChange={(ev) => setRetention(ev.target.value)} className="mt-1 w-32" disabled={!admin} />
            </label>
            <Button type="submit" variant="secondary" disabled={!admin || !retention} busy={save.busy}>Save</Button>
            <span className="text-xs text-slate-600">30–3650 days. Documents older than this are deleted under the firm’s deletion policy.</span>
          </form>
        </div>
        <ErrorBox error={save.error} />
      </Card>
      <Card title="Feature flags" actions={<span className="text-xs text-slate-600">Per-firm rollout of new waves</span>}>
        {flags.loading ? <Loading /> : flags.error ? <ErrorBox error={flags.error} /> : Object.keys(flags.data ?? {}).length === 0 ? <p className="text-sm text-slate-600">No flags set.</p> : (
          <div className="divide-y divide-slate-100">{Object.entries(flags.data!).map(([k, v]) => <Toggle key={k} label={<span className="font-mono">{k}</span>} checked={v} disabled={!admin} onChange={(nv) => setFlag.run(k, nv)} />)}</div>
        )}
        <ErrorBox error={setFlag.error} />
      </Card>
    </>
  );
}
