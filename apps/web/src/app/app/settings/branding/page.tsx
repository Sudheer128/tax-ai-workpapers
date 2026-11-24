"use client";
import { useEffect, useState, type FormEvent } from "react";
import type { Branding, DomainVerifyOut } from "@taxai/shared-ts";
import { api } from "@/lib/api";
import { useAction, useQuery } from "@/lib/hooks";
import { useSession } from "@/lib/session";
import { Badge, Button, Card, ErrorBox, Loading, TextField } from "@/components/ui";

/** Firm-branded client portal and custom domain (F-056). */
export default function BrandingSettings() {
  const { can, reload } = useSession();
  const admin = can("admin");
  const q = useQuery<Branding>(() => api.firm.branding(), []);
  const [f, setF] = useState({ display_name: "", logo_url: "", primary_color: "#1f4f8a", accent_color: "", custom_domain: "" });
  useEffect(() => { if (q.data) setF({ display_name: q.data.display_name ?? "", logo_url: q.data.logo_url ?? "", primary_color: q.data.primary_color ?? "#1f4f8a", accent_color: q.data.accent_color ?? "", custom_domain: q.data.custom_domain ?? "" }); }, [q.data]);
  const save = useAction(async () => { q.setData(await api.firm.setBranding({ display_name: f.display_name || null, logo_url: f.logo_url || null, primary_color: f.primary_color || null, accent_color: f.accent_color || null, custom_domain: f.custom_domain || null })); await reload(); });
  const [verify, setVerify] = useState<DomainVerifyOut | null>(null);
  const check = useAction(async () => { const r = await api.firm.verifyDomain(); setVerify(r); q.setData(r); });
  const colorOk = !f.primary_color || /^#[0-9a-f]{6}$/i.test(f.primary_color);
  const logoOk = !f.logo_url || /^https:\/\//.test(f.logo_url);
  const domainOk = !f.custom_domain || /^(?!-)[a-z0-9-]+(\.[a-z0-9-]+)+$/i.test(f.custom_domain);

  return (
    <Card title="Branding & custom domain (F-056)">
      {q.loading ? <Loading /> : q.error ? <ErrorBox error={q.error} /> : (
        <div className="grid gap-6 lg:grid-cols-2">
          <form className="space-y-3" onSubmit={(ev: FormEvent) => { ev.preventDefault(); void save.run(); }}>
            <TextField label="Display name" value={f.display_name} onChange={(ev) => setF({ ...f, display_name: ev.target.value })} disabled={!admin} />
            <TextField label="Logo URL (https)" value={f.logo_url ?? ""} onChange={(ev) => setF({ ...f, logo_url: ev.target.value })} disabled={!admin} error={logoOk ? undefined : "Use an https:// URL"} />
            <div className="flex items-end gap-2">
              <TextField label="Primary colour" value={f.primary_color ?? ""} onChange={(ev) => setF({ ...f, primary_color: ev.target.value })} disabled={!admin} error={colorOk ? undefined : "Use a hex colour like #1f4f8a"} />
              <label className="sr-only" htmlFor="cpick">Pick colour</label>
              <input id="cpick" type="color" value={colorOk && f.primary_color ? f.primary_color : "#1f4f8a"} onChange={(ev) => setF({ ...f, primary_color: ev.target.value })} disabled={!admin} className="h-10 w-12 rounded border border-slate-300" />
            </div>
            <TextField label="Custom portal domain" placeholder="portal.yourfirm.in" value={f.custom_domain ?? ""} onChange={(ev) => setF({ ...f, custom_domain: ev.target.value.toLowerCase() })} disabled={!admin} error={domainOk ? undefined : "Enter a domain like portal.yourfirm.in"} />
            {q.data?.custom_domain && (q.data.domain_verified ? <p className="text-xs"><Badge tone="green">verified</Badge> {q.data.custom_domain}</p> : q.data.verification && (
              <div className="rounded border border-amber-300 bg-amber-50 p-2 text-xs text-amber-950">
                <p>To verify <strong>{q.data.custom_domain}</strong>, add this DNS <strong>{q.data.verification.type}</strong> record, then CNAME the domain to the portal host:</p>
                <p className="mt-1 break-all font-mono">{q.data.verification.name} = {q.data.verification.value}</p>
                {admin && <Button className="mt-2" size="sm" variant="secondary" type="button" onClick={() => check.run()} busy={check.busy}>Check DNS now</Button>}
                {verify && !verify.verified && <p className="mt-1 text-red-800">{verify.detail}</p>}
              </div>
            ))}
            <ErrorBox error={check.error} />
            <ErrorBox error={save.error} />
            {admin && <Button type="submit" busy={save.busy} disabled={!colorOk || !logoOk || !domainOk}>Save branding</Button>}
          </form>
          <div>
            <p className="mb-2 text-sm font-medium">Client portal preview</p>
            <div className="overflow-hidden rounded-lg border border-slate-200">
              <div className="flex items-center gap-2 border-b border-slate-200 bg-white p-3">
                {/* eslint-disable-next-line @next/next/no-img-element */}
                {f.logo_url && logoOk ? <img src={f.logo_url} alt="Logo preview" className="h-7" /> : <span className="font-semibold">Your firm</span>}
              </div>
              <div className="space-y-2 bg-slate-50 p-4 text-sm">
                <p>Documents needed for your return</p>
                <button type="button" className="rounded-md px-3 py-1.5 text-white" style={{ background: colorOk && f.primary_color ? f.primary_color : "#1f4f8a" }}>Upload documents</button>
              </div>
            </div>
            <p className="mt-2 text-xs text-slate-600">Branding is per firm. No data is shared between firms on the same platform.</p>
          </div>
        </div>
      )}
    </Card>
  );
}
