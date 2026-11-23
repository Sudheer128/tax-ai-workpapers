"use client";
import { useEffect, useState, type FormEvent } from "react";
import type { Branding } from "@taxai/shared-ts";
import { api } from "@/lib/api";
import { useAction, useQuery } from "@/lib/hooks";
import { useSession } from "@/lib/session";
import { Badge, Button, Card, ErrorBox, Loading, TextField } from "@/components/ui";

/** Firm-branded client portal and custom domain (F-056). */
export default function BrandingSettings() {
  const { can, reload } = useSession();
  const admin = can("admin");
  const q = useQuery<Branding>(() => api.firm.branding(), []);
  const [f, setF] = useState<Branding>({ logo_url: "", primary_color: "#1f4f8a", custom_domain: "" });
  useEffect(() => { if (q.data) setF({ logo_url: q.data.logo_url ?? "", primary_color: q.data.primary_color ?? "#1f4f8a", custom_domain: q.data.custom_domain ?? "", domain_status: q.data.domain_status }); }, [q.data]);
  const save = useAction(async () => { q.setData(await api.firm.setBranding({ logo_url: f.logo_url || null, primary_color: f.primary_color || null, custom_domain: f.custom_domain || null })); await reload(); });
  const colorOk = !f.primary_color || /^#[0-9a-f]{6}$/i.test(f.primary_color);
  const logoOk = !f.logo_url || /^https:\/\//.test(f.logo_url);
  const domainOk = !f.custom_domain || /^(?!-)[a-z0-9-]+(\.[a-z0-9-]+)+$/i.test(f.custom_domain);

  return (
    <Card title="Branding & custom domain (F-056)">
      {q.loading ? <Loading /> : q.error ? <ErrorBox error={q.error} /> : (
        <div className="grid gap-6 lg:grid-cols-2">
          <form className="space-y-3" onSubmit={(ev: FormEvent) => { ev.preventDefault(); void save.run(); }}>
            <TextField label="Logo URL (https)" value={f.logo_url ?? ""} onChange={(ev) => setF({ ...f, logo_url: ev.target.value })} disabled={!admin} error={logoOk ? undefined : "Use an https:// URL"} />
            <div className="flex items-end gap-2">
              <TextField label="Primary colour" value={f.primary_color ?? ""} onChange={(ev) => setF({ ...f, primary_color: ev.target.value })} disabled={!admin} error={colorOk ? undefined : "Use a hex colour like #1f4f8a"} />
              <label className="sr-only" htmlFor="cpick">Pick colour</label>
              <input id="cpick" type="color" value={colorOk && f.primary_color ? f.primary_color : "#1f4f8a"} onChange={(ev) => setF({ ...f, primary_color: ev.target.value })} disabled={!admin} className="h-10 w-12 rounded border border-slate-300" />
            </div>
            <TextField label="Custom portal domain" placeholder="portal.yourfirm.in" value={f.custom_domain ?? ""} onChange={(ev) => setF({ ...f, custom_domain: ev.target.value.toLowerCase() })} disabled={!admin} error={domainOk ? undefined : "Enter a domain like portal.yourfirm.in"} />
            {f.custom_domain && domainOk && <p className="text-xs text-slate-700">Create a <strong>CNAME</strong> record for <code>{f.custom_domain}</code> pointing to the portal host shown by your administrator; TLS is issued automatically once DNS resolves. {q.data?.domain_status && <Badge tone={q.data.domain_status === "active" ? "green" : "amber"}>{q.data.domain_status}</Badge>}</p>}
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
