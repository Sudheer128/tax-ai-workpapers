"use client";
import { useState, type FormEvent } from "react";
import type { ComposeOut, Template } from "@taxai/shared-ts";
import { api } from "@/lib/api";
import { useAction, useQuery } from "@/lib/hooks";
import { AiDraft, Badge, Button, Card, ErrorBox, Loading, SelectField, Table, Textarea, td } from "@/components/ui";

/** Natural-language workpaper builder (F-038): description → template DSL draft → validation before use. */
export default function Templates() {
  const templates = useQuery<Template[]>(() => api.workpapers.templates(), []);
  const [desc, setDesc] = useState("");
  const [out, setOut] = useState<ComposeOut | null>(null);
  const [visibility, setVisibility] = useState("private");
  const [submitted, setSubmitted] = useState<string | null>(null);
  const compose = useAction(async () => setOut(await api.workpapers.compose(desc)));
  const publish = useAction(async () => {
    if (!out?.draft) return;
    const t = await api.workpapers.submitToMarketplace({ dsl: out.draft, visibility, origin: "ai_draft" });
    setSubmitted(t.status);
  });
  const v = out?.validation;

  return (
    <>
      <Card title="Describe a schedule">
        <form className="space-y-2" onSubmit={(ev: FormEvent) => { ev.preventDefault(); void compose.run(); }}>
          <label htmlFor="desc" className="text-sm font-medium">What should the workpaper contain?</label>
          <Textarea id="desc" rows={4} value={desc} onChange={(ev) => setDesc(ev.target.value)} placeholder="e.g. A TDS schedule by section with deductor TAN, amount paid, TDS deducted from 26AS, and the difference versus books, totalled per section." />
          <Button type="submit" busy={compose.busy} disabled={!desc.trim()}>Draft template</Button>
        </form>
        <ErrorBox error={compose.error} />
        {out && (
          <div className="mt-4 space-y-3">
            <div className="flex items-center gap-2"><AiDraft />{v?.ok ? <Badge tone="green">Validation passed</Badge> : <Badge tone="red">Validation failed — cannot be used for export</Badge>}</div>
            {!!v?.errors.length && <ul className="list-disc pl-5 text-sm text-red-800">{v.errors.map((x, i) => <li key={i}><span className="font-mono text-xs">{x.path}</span> {x.message} <span className="text-xs">({x.check})</span></li>)}</ul>}
            {!!v?.warnings.length && <ul className="list-disc pl-5 text-sm text-amber-900">{v.warnings.map((x, i) => <li key={i}>{typeof x === "string" ? x : JSON.stringify(x)}</li>)}</ul>}
            {out.preview && <p className="text-sm text-slate-700">Preview on live data: {out.preview.sheets.map((s) => `${s.name} (${s.rows} rows)`).join(", ")} · {out.preview.linked_figures} figures linked to evidence.</p>}
            <p className="text-xs text-slate-600">{out.label} by {out.model} via {out.route}. {out.next_step}</p>
            {out.fallback && <p className="rounded bg-amber-50 px-2 py-1 text-xs text-amber-900">The {out.fallback.rejected_route} draft failed validation ({out.fallback.errors.length} problem{out.fallback.errors.length === 1 ? "" : "s"}), so a draft built from the keywords in your description is shown instead. Edit the description to be more specific if it is not what you need.</p>}
            <p className="text-xs text-slate-600">Checked: every field exists in the canonical schema, formulas compile, and every source resolves. Templates are declarative (no code), so they are sandboxed by design.</p>
            <pre className="max-h-96 overflow-auto rounded bg-slate-900 p-3 text-xs text-slate-100">{JSON.stringify(out.draft, null, 2)}</pre>
            {v?.ok && (
              <form className="flex flex-wrap items-end gap-2 border-t border-slate-100 pt-3" onSubmit={(ev: FormEvent) => { ev.preventDefault(); void publish.run(); }}>
                <SelectField label="Save as" value={visibility} onChange={(ev) => setVisibility(ev.target.value)}><option value="private">Private firm template (usable now)</option><option value="public">Marketplace submission (reviewed before publishing)</option></SelectField>
                <Button type="submit" variant="secondary" busy={publish.busy}>Save template</Button>
                {submitted && <Badge tone="blue">Submitted · {submitted}</Badge>}
              </form>
            )}
            <ErrorBox error={publish.error} />
          </div>
        )}
      </Card>
      <Card title="Available templates">
        {templates.loading ? <Loading /> : templates.error ? <ErrorBox error={templates.error} /> : (
          <Table head={["Name", "Code", "Version", "Source"]}>{(templates.data ?? []).map((t) => <tr key={t.code}><td className={td}>{t.name}{t.description && <span className="block text-xs text-slate-600">{t.description}</span>}</td><td className={`${td} font-mono text-xs`}>{t.code}</td><td className={td}>v{t.version}</td><td className={td}><Badge>{t.source}</Badge> {t.reviewed ? <Badge tone="green">reviewed</Badge> : <Badge tone="amber">{t.status}</Badge>}</td></tr>)}</Table>
        )}
      </Card>
    </>
  );
}
