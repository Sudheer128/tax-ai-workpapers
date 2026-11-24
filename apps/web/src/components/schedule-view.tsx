"use client";
/**
 * Renders a workpaper schedule preview (GET /engagements/{id}/schedules/{code}) exactly as the workbook lays it out:
 * rows of typed cells. Money and formula values are paise; a cell with `ref` opens the field/transaction evidence.
 */
import { formatINR, type Schedule, type ScheduleCell } from "@taxai/shared-ts";
import { Amount } from "./evidence";
import { cx, fmtDate } from "./ui";

function Cell({ c, engagementId }: { c: ScheduleCell; engagementId: string }) {
  if (c.kind === "blank" || c.value === null || c.value === undefined) return null;
  if (c.kind === "money" || c.kind === "formula") {
    const v = typeof c.value === "number" ? c.value : Number(c.value);
    if (c.ref) return <Amount paise={v} ev={{ refType: c.ref.type, refId: c.ref.id, label: c.name, engagementId }} />;
    return <span className="num font-medium" title={c.kind === "formula" ? "Formula total (recomputed in Excel)" : undefined}>{formatINR(v)}</span>;
  }
  if (c.kind === "date") return <>{fmtDate(String(c.value))}</>;
  return <>{String(c.value)}</>;
}

export function ScheduleView({ schedule, engagementId }: { schedule: Schedule; engagementId: string }) {
  return (
    <div className="space-y-6">
      {schedule.sheets.map((sh) => (
        <section key={sh.name} aria-label={sh.title}>
          <h3 className="mb-2 text-sm font-semibold text-slate-900">{sh.title} <span className="font-normal text-slate-500">· sheet “{sh.name}”</span></h3>
          <div className="overflow-x-auto rounded border border-slate-200">
            <table className="min-w-full text-sm">
              <tbody className="divide-y divide-slate-100">
                {sh.rows.map((row, i) => {
                  const style = row.find((c) => c.style)?.style;
                  if (style === "title") return <tr key={i} className="bg-slate-50"><td colSpan={Math.max(row.length, 2)} className="px-3 py-2 font-semibold">{row.map((c) => (c.value ?? "")).join(" ")}</td></tr>;
                  return (
                    <tr key={i} className={cx(style === "header" && "bg-slate-50 text-xs font-semibold uppercase tracking-wide text-slate-700",
                      (style === "total" || style === "subtotal") && "font-semibold", style === "warn" && "bg-amber-50", style === "stale" && "bg-violet-50")}>
                      {row.map((c, j) => (
                        <td key={j} className={cx("px-3 py-1.5 align-top", (c.kind === "money" || c.kind === "formula" || c.kind === "int") && "text-right")}>
                          <Cell c={c} engagementId={engagementId} />
                        </td>
                      ))}
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        </section>
      ))}
    </div>
  );
}
