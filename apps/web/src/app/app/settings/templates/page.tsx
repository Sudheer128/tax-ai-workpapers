"use client";
import { useState, type FormEvent } from "react";
import type { ComposeOut, Template } from "@taxai/shared-ts";
import { api } from "@/lib/api";
import { useAction, useQuery } from "@/lib/hooks";
import { AiDraft, Badge, Button, Card, ErrorBox, Loading, Table, TextField, Textarea, td } from "@/components/ui";

/** Natural-language workpaper builder (F-038): description → template DSL draft → validation before use. */
export default function Templates() {
  const templates = useQuery<Template[]>(() => api.workpapers.templates(), []);
  const [desc, setDesc] = useState("");
  const [out, setOut] = useState<ComposeOut | null>(null);
  const [mpName, setMpName] = useState("");
  const [submitted, setSubmitted] = useState<string | null>(null);
  const compose = useAction(async () => setOut(await api.workpapers.compose(desc)));
  const publish = useAction(async () => {
    const t = await api.workpapers.submitToMarketplace({ name: mpName, description: desc, dsl: out?.dsl });
    setSubmitted(t.status);
  });
  const v = out?.validation;

  return (
    <>
      <Card title="Describe a schedule (F-038)">
        <form className="space-y-2" onSubmit={(ev: FormEvent) => { ev.preventDefault(); void compose.run(); }}>
          <label htmlFor="desc" className="text-sm font-medium">What should the workpaper contain?</label>
          <Textarea id="desc" rows={4} value={desc} onChange={(ev) => setDesc(ev.target.value)} placeholder="e.g. A TDS schedule by section with deductor TAN, amount paid, TDS deducted from 26AS, and the difference versus books, totalled per section." />
          <Button type="submit" busy={compose.busy} disabled={!desc.trim()}>Draft template</Button>
        </form>
        <ErrorBox error={compose.error} />
        {out && (
          <div className="mt-4 space-y-3">
            <div className="flex items-center gap-2"><AiDraft />{v?.ok ? <Badge tone="green">Validation passed</Badge> : <Badge tone="red">Validation failed — cannot be used for export</Badge>}</div>
            {!!v?.errors?.length && <ul className="list-disc pl-5 text-sm text-red-800">{v.errors.map((x, i) => <li key={i}>{x}</li>)}</ul>}
            {!!v?.warnings?.length && <ul className="list-disc pl-5 text-sm text-amber-900">{v.warnings.map((x, i) => <li key={i}>{x}</li>)}</ul>}
            <p className="text-xs text-slate-600">Checked: every field exists in the canonical schema, formulas compile, and every source resolves. Templates are declarative (no code), so they are sandboxed by design.</p>
            <pre className="max-h-96 overflow-auto rounded bg-slate-900 p-3 text-xs text-slate-100">{JSON.stringify(out.dsl, null, 2)}</pre>
            {v?.ok && (
              <form className="flex flex-wrap items-end gap-2 border-t border-slate-100 pt-3" onSubmit={(ev: FormEvent) => { ev.preventDefault(); void publish.run(); }}>
                <TextField label="Template name" value={mpName} onChange={(ev) => setMpName(ev.target.value)} required />
                <Button type="submit" variant="secondary" busy={publish.busy} disabled={!mpName}>Submit for review</Button>
                {submitted && <Badge tone="blue">Submitted · {submitted}</Badge>}
              </form>
            )}
            <ErrorBox error={publish.error} />
          </div>
        )}
      </Card>
      <Card title="Available templates">
        {templates.loading ? <Loading /> : templates.error ? <ErrorBox error={templates.error} /> : (
          <Table head={["Name", "Code", "Version", "Source"]}>{(templates.data ?? []).map((t) => <tr key={t.code}><td className={td}>{t.name}{t.description && <span className="block text-xs text-slate-600">{t.description}</span>}</td><td className={`${td} font-mono text-xs`}>{t.code}</td><td className={td}>v{t.version}</td><td className={td}><Badge>{t.source ?? "builtin"}</Badge></td></tr>)}</Table>
        )}
      </Card>
    </>
  );
}
