"use client";
import { useState } from "react";
import type { Schedule, Template } from "@taxai/shared-ts";
import { api } from "@/lib/api";
import { useQuery } from "@/lib/hooks";
import { useEngagement } from "@/lib/engagement";
import { ScheduleView } from "@/components/schedule-view";
import { Badge, Card, ErrorBox, Loading, cx } from "@/components/ui";

/** Live schedule previews: every workpaper template rendered against the engagement's current data (no export). */
export default function Schedules() {
  const { engagement: e } = useEngagement();
  const templates = useQuery<Template[]>(() => api.workpapers.templates(), []);
  const list = (templates.data ?? []).filter((t) => !t.engagement_types.length || t.engagement_types.includes(e.engagement_type));
  const [picked, setPicked] = useState<string | null>(null);
  const code = picked ?? list[0]?.code ?? null;
  const q = useQuery<Schedule>(() => api.workpapers.schedule(e.id, code!), [e.id, code], !!code);
  const s = q.data;
  return (
    <div className="space-y-4">
      {templates.error ? <ErrorBox error={templates.error} /> : (
        <nav aria-label="Schedules" className="flex flex-wrap gap-2">
          {list.map((t) => <button key={t.code} onClick={() => setPicked(t.code)} aria-pressed={code === t.code} title={t.description}
            className={cx("rounded-full border px-3 py-1 text-sm", code === t.code ? "border-brand bg-brand text-brand-ink" : "border-slate-300 bg-white")}>{t.name}</button>)}
        </nav>
      )}
      <Card title={list.find((t) => t.code === code)?.name ?? "Schedule"} actions={s && <span className="flex flex-wrap gap-2">
        <Badge tone="blue">{s.tax_year_label}</Badge>
        <Badge>{s.regulation}</Badge>
        {s.rule_packs.map((r) => <Badge key={r}>Rule pack {r}</Badge>)}
        <Badge>template {s.template_code} v{s.template_version}</Badge>
        {s.draft && <Badge tone="amber">DRAFT preview</Badge>}
      </span>}>
        {templates.loading || q.loading ? <Loading /> : q.error ? <ErrorBox error={q.error} /> : s && (
          <div className="space-y-4">
            <p className="text-xs text-slate-600">Previewed from the current evidence. Click a figure to open its source; totals are formulas in the exported workbook. Generate a workpaper to freeze and export it.</p>
            <ScheduleView schedule={s} engagementId={e.id} />
            <p className="font-mono text-[11px] text-slate-500">input hash {s.input_hash}</p>
          </div>
        )}
      </Card>
    </div>
  );
}
