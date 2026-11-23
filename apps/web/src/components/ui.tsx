"use client";
import Link from "next/link";
import { useEffect, useId, useRef, type ButtonHTMLAttributes, type InputHTMLAttributes, type ReactNode, type SelectHTMLAttributes, type TextareaHTMLAttributes } from "react";
import { ApiError } from "@taxai/shared-ts";
import { errorMessage } from "@/lib/api";

export function cx(...c: (string | false | null | undefined)[]) { return c.filter(Boolean).join(" "); }

// ─── Buttons ───
type Variant = "primary" | "secondary" | "danger" | "ghost" | "success";
const VARIANTS: Record<Variant, string> = {
  primary: "bg-brand text-brand-ink hover:opacity-90 border border-transparent",
  secondary: "bg-white text-slate-800 border border-slate-300 hover:bg-slate-50",
  danger: "bg-red-700 text-white hover:bg-red-800 border border-transparent",
  success: "bg-emerald-700 text-white hover:bg-emerald-800 border border-transparent",
  ghost: "bg-transparent text-slate-700 hover:bg-slate-100 border border-transparent",
};
export function Button({ variant = "primary", size = "md", busy, className, children, disabled, ...rest }:
  ButtonHTMLAttributes<HTMLButtonElement> & { variant?: Variant; size?: "sm" | "md" | "lg"; busy?: boolean }) {
  const sz = size === "sm" ? "px-2.5 py-1 text-xs" : size === "lg" ? "px-5 py-3 text-base" : "px-3.5 py-2 text-sm";
  return (
    <button {...rest} disabled={disabled || busy} aria-busy={busy || undefined}
      className={cx("inline-flex items-center justify-center gap-1.5 rounded-md font-medium transition disabled:cursor-not-allowed disabled:opacity-50", VARIANTS[variant], sz, className)}>
      {busy && <Spinner className="h-3.5 w-3.5" />}
      {children}
    </button>
  );
}
export function ButtonLink({ href, variant = "primary", className, children, size = "md" }: { href: string; variant?: Variant; className?: string; children: ReactNode; size?: "sm" | "md" | "lg" }) {
  const sz = size === "sm" ? "px-2.5 py-1 text-xs" : size === "lg" ? "px-5 py-3 text-base" : "px-3.5 py-2 text-sm";
  return <Link href={href} className={cx("inline-flex items-center justify-center gap-1.5 rounded-md font-medium transition", VARIANTS[variant], sz, className)}>{children}</Link>;
}

export function Spinner({ className = "h-4 w-4" }: { className?: string }) {
  return <svg className={cx("animate-spin", className)} viewBox="0 0 24 24" fill="none" aria-hidden="true"><circle cx="12" cy="12" r="10" stroke="currentColor" strokeOpacity="0.25" strokeWidth="4" /><path d="M22 12a10 10 0 0 0-10-10" stroke="currentColor" strokeWidth="4" /></svg>;
}

// ─── Layout ───
export function Card({ title, actions, children, className, id }: { title?: ReactNode; actions?: ReactNode; children: ReactNode; className?: string; id?: string }) {
  return (
    <section id={id} className={cx("rounded-lg border border-slate-200 bg-white shadow-sm", className)} aria-label={typeof title === "string" ? title : undefined}>
      {(title || actions) && (
        <header className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-100 px-4 py-3">
          {title && <h2 className="text-sm font-semibold text-slate-900">{title}</h2>}
          {actions && <div className="flex flex-wrap items-center gap-2">{actions}</div>}
        </header>
      )}
      <div className="p-4">{children}</div>
    </section>
  );
}
export function PageHeader({ title, subtitle, actions }: { title: ReactNode; subtitle?: ReactNode; actions?: ReactNode }) {
  return (
    <div className="mb-5 flex flex-wrap items-start justify-between gap-3">
      <div>
        <h1 className="text-xl font-semibold text-slate-900">{title}</h1>
        {subtitle && <p className="mt-1 text-sm text-slate-600">{subtitle}</p>}
      </div>
      {actions && <div className="flex flex-wrap gap-2">{actions}</div>}
    </div>
  );
}

// ─── Badges & status ───
type Tone = "slate" | "blue" | "green" | "amber" | "red" | "violet";
const TONES: Record<Tone, string> = {
  slate: "bg-slate-100 text-slate-800 ring-slate-300",
  blue: "bg-blue-50 text-blue-800 ring-blue-200",
  green: "bg-emerald-50 text-emerald-800 ring-emerald-200",
  amber: "bg-amber-50 text-amber-900 ring-amber-300",
  red: "bg-red-50 text-red-800 ring-red-200",
  violet: "bg-violet-50 text-violet-800 ring-violet-200",
};
export function Badge({ tone = "slate", children, className, title }: { tone?: Tone; children: ReactNode; className?: string; title?: string }) {
  return <span title={title} className={cx("inline-flex items-center gap-1 rounded-full px-2 py-0.5 text-xs font-medium ring-1 ring-inset", TONES[tone], className)}>{children}</span>;
}

const STATUS_TONE: Record<string, Tone> = {
  uploaded: "blue", processing: "blue", queued: "blue", ready: "green", needs_review: "amber", rejected: "red", failed: "red",
  duplicate: "violet", open: "amber", resolved: "green", waived: "slate", draft: "amber", in_review: "blue", approved: "green",
  stale: "violet", missing: "red", received: "green", done: "green", sent: "green", auto: "slate", confirmed: "green", corrected: "blue",
  critical: "red", high: "red", medium: "amber", low: "slate", submitted: "blue", published: "green",
};
export function StatusChip({ status, label }: { status: string | null | undefined; label?: string }) {
  const s = status ?? "unknown";
  return <Badge tone={STATUS_TONE[s] ?? "slate"}>{(s === "processing" || s === "uploaded") && <Spinner className="h-3 w-3" />}{label ?? s.replace(/_/g, " ")}</Badge>;
}

/** Mandatory label on every piece of AI-generated text (CONVENTIONS: "Label AI text 'AI draft'"). */
export function AiDraft({ className }: { className?: string }) {
  return <span className={cx("inline-flex items-center gap-1 rounded border border-violet-300 bg-violet-50 px-1.5 py-0.5 text-[11px] font-semibold uppercase tracking-wide text-violet-800", className)} title="Generated by AI. Not reviewed or approved. Verify against the cited evidence.">
    <svg viewBox="0 0 16 16" className="h-3 w-3" aria-hidden="true"><path fill="currentColor" d="M8 1l1.6 4.4L14 7l-4.4 1.6L8 13l-1.6-4.4L2 7l4.4-1.6z" /></svg>AI draft
  </span>;
}

/** Prominent Draft / In review / Approved status (F-039, F-034). */
export function ApprovalBanner({ status, detail }: { status: string; detail?: ReactNode }) {
  const approved = status === "approved";
  const review = status === "in_review";
  return (
    <div role="status" className={cx("flex flex-wrap items-center gap-2 rounded-md border px-3 py-2 text-sm font-semibold",
      approved ? "border-emerald-300 bg-emerald-50 text-emerald-900" : review ? "border-blue-300 bg-blue-50 text-blue-900" : "border-amber-300 bg-amber-50 text-amber-900")}>
      <span className="uppercase tracking-wider">{approved ? "Approved" : review ? "In review — not approved" : status === "stale" ? "Stale draft — verify current year" : "Draft — not approved"}</span>
      {detail && <span className="font-normal">{detail}</span>}
    </div>
  );
}

export function SyntheticBanner({ children }: { children?: ReactNode }) {
  return <div role="note" className="rounded-md border border-dashed border-violet-400 bg-violet-50 px-3 py-2 text-sm text-violet-900">
    <strong>Synthetic data.</strong> {children ?? "Every document in this demo is generated test data. No real person or business is represented."}
  </div>;
}

// ─── Forms ───
export function Field({ label, hint, error, children, htmlFor }: { label: ReactNode; hint?: ReactNode; error?: ReactNode; children: ReactNode; htmlFor?: string }) {
  return (
    <div className="flex flex-col gap-1">
      <label htmlFor={htmlFor} className="text-sm font-medium text-slate-800">{label}</label>
      {children}
      {hint && !error && <p className="text-xs text-slate-600">{hint}</p>}
      {error && <p className="text-xs text-red-700" role="alert">{error}</p>}
    </div>
  );
}
const inputCls = "w-full rounded-md border border-slate-300 bg-white px-3 py-2 text-sm text-slate-900 placeholder:text-slate-500 disabled:bg-slate-50";
export function Input(props: InputHTMLAttributes<HTMLInputElement>) { return <input {...props} className={cx(inputCls, props.className)} />; }
export function Select(props: SelectHTMLAttributes<HTMLSelectElement>) { return <select {...props} className={cx(inputCls, props.className)} />; }
export function Textarea(props: TextareaHTMLAttributes<HTMLTextAreaElement>) { return <textarea {...props} className={cx(inputCls, props.className)} />; }

/** Input + label pair with an auto id. */
export function TextField({ label, hint, error, ...rest }: InputHTMLAttributes<HTMLInputElement> & { label: ReactNode; hint?: ReactNode; error?: ReactNode }) {
  const id = useId();
  return <Field label={label} hint={hint} error={error} htmlFor={id}><Input id={id} aria-invalid={!!error || undefined} {...rest} /></Field>;
}
export function SelectField({ label, hint, children, ...rest }: SelectHTMLAttributes<HTMLSelectElement> & { label: ReactNode; hint?: ReactNode }) {
  const id = useId();
  return <Field label={label} hint={hint} htmlFor={id}><Select id={id} {...rest}>{children}</Select></Field>;
}
export function Toggle({ checked, onChange, label, description, disabled }: { checked: boolean; onChange: (v: boolean) => void; label: ReactNode; description?: ReactNode; disabled?: boolean }) {
  const id = useId();
  return (
    <div className="flex items-start justify-between gap-4 py-2">
      <div>
        <label htmlFor={id} className="text-sm font-medium text-slate-900">{label}</label>
        {description && <p className="text-xs text-slate-600">{description}</p>}
      </div>
      <button id={id} role="switch" aria-checked={checked} disabled={disabled} onClick={() => onChange(!checked)}
        className={cx("relative inline-flex h-6 w-11 shrink-0 rounded-full transition disabled:opacity-50", checked ? "bg-brand" : "bg-slate-300")}>
        <span className={cx("absolute top-0.5 h-5 w-5 rounded-full bg-white shadow transition", checked ? "left-5" : "left-0.5")} />
      </button>
    </div>
  );
}

// ─── Feedback ───
export function Loading({ label = "Loading…" }: { label?: string }) {
  return <div role="status" className="flex items-center gap-2 py-6 text-sm text-slate-600"><Spinner />{label}</div>;
}
export function Empty({ title, children }: { title: ReactNode; children?: ReactNode }) {
  return <div className="rounded-md border border-dashed border-slate-300 px-4 py-8 text-center"><p className="text-sm font-medium text-slate-800">{title}</p>{children && <div className="mt-1 text-sm text-slate-600">{children}</div>}</div>;
}

/** Error display aware of 402 (credits), 403 (role), 409 (blocked reasons). */
export function ErrorBox({ error, title }: { error: unknown; title?: string }) {
  if (!error) return null;
  const e = error instanceof ApiError ? error : null;
  if (e?.status === 409 && e.reasons.length) {
    return (
      <div role="alert" className="rounded-md border border-amber-300 bg-amber-50 p-3 text-sm text-amber-950">
        <p className="font-semibold">{title ?? "Blocked"} — resolve these first:</p>
        <ul className="mt-1 list-disc pl-5">{e.reasons.map((r, i) => <li key={i}>{r}</li>)}</ul>
      </div>
    );
  }
  if (e?.status === 402) {
    return <div role="alert" className="rounded-md border border-amber-300 bg-amber-50 p-3 text-sm text-amber-950">
      <p className="font-semibold">Not enough credits</p><p>{e.message}</p>
      <Link className="mt-1 inline-block font-medium text-brand underline" href="/app/settings/billing">View usage and top up</Link>
    </div>;
  }
  return <div role="alert" className={cx("rounded-md border p-3 text-sm", e?.status === 403 ? "border-slate-300 bg-slate-50 text-slate-800" : "border-red-200 bg-red-50 text-red-900")}>
    {title && <p className="font-semibold">{title}</p>}
    <p>{errorMessage(error)}</p>
  </div>;
}

export function Progress({ value, label }: { value: number; label: string }) {
  const pct = Math.max(0, Math.min(100, Math.round(value * 100)));
  return <div className="h-1.5 w-full overflow-hidden rounded bg-slate-200" role="progressbar" aria-label={label} aria-valuenow={pct} aria-valuemin={0} aria-valuemax={100}>
    <div className="h-full bg-brand transition-all" style={{ width: `${pct}%` }} />
  </div>;
}

/** KPI tile; `href` makes the number open the list it is computed from (every number links to its source). */
export function Stat({ label, value, href, tone, hint }: { label: string; value: ReactNode; href?: string; tone?: "red" | "amber" | "green"; hint?: ReactNode }) {
  const color = tone === "red" ? "text-red-700" : tone === "amber" ? "text-amber-800" : tone === "green" ? "text-emerald-700" : "text-slate-900";
  const inner = <><p className="text-xs font-medium uppercase tracking-wide text-slate-600">{label}</p><p className={cx("num mt-1 text-2xl font-semibold", color)}>{value}</p>{hint && <p className="mt-0.5 text-xs text-slate-600">{hint}</p>}</>;
  return href
    ? <Link href={href} className="block rounded-lg border border-slate-200 bg-white p-4 shadow-sm hover:border-brand" title={`Open the items behind “${label}”`}>{inner}</Link>
    : <div className="rounded-lg border border-slate-200 bg-white p-4 shadow-sm">{inner}</div>;
}

// ─── Table ───
export function Table({ head, children, caption }: { head: ReactNode[]; children: ReactNode; caption?: string }) {
  return (
    <div className="overflow-x-auto">
      <table className="min-w-full divide-y divide-slate-200 text-sm">
        {caption && <caption className="sr-only">{caption}</caption>}
        <thead className="bg-slate-50"><tr>{head.map((h, i) => <th key={i} scope="col" className="whitespace-nowrap px-3 py-2 text-left text-xs font-semibold uppercase tracking-wide text-slate-700">{h}</th>)}</tr></thead>
        <tbody className="divide-y divide-slate-100 bg-white">{children}</tbody>
      </table>
    </div>
  );
}
export const td = "px-3 py-2 align-top text-slate-800";

// ─── Modal ───
export function Modal({ open, onClose, title, children, wide }: { open: boolean; onClose: () => void; title: string; children: ReactNode; wide?: boolean }) {
  const ref = useRef<HTMLDialogElement>(null);
  useEffect(() => {
    const d = ref.current;
    if (!d) return;
    if (open && !d.open) d.showModal();
    if (!open && d.open) d.close();
  }, [open]);
  return (
    <dialog ref={ref} onClose={onClose} aria-label={title}
      className={cx("m-auto w-[min(96vw,var(--w))] rounded-lg border border-slate-200 p-0 shadow-xl backdrop:bg-slate-900/50")}
      style={{ ["--w" as string]: wide ? "1100px" : "560px" }}>
      {open && (
        <div>
          <div className="flex items-center justify-between border-b border-slate-200 px-4 py-3">
            <h2 className="text-base font-semibold text-slate-900">{title}</h2>
            <button onClick={onClose} className="rounded p-1 text-slate-600 hover:bg-slate-100" aria-label="Close dialog">✕</button>
          </div>
          <div className="max-h-[80vh] overflow-y-auto p-4">{children}</div>
        </div>
      )}
    </dialog>
  );
}

/** Renders an object whose exact keys the contract does not fix. Money keys (`*_paise`) are formatted. */
export function KeyValues({ data, format }: { data: Record<string, unknown> | null | undefined; format?: (k: string, v: unknown) => ReactNode }) {
  if (!data || typeof data !== "object") return <p className="text-sm text-slate-600">No data.</p>;
  const entries = Object.entries(data);
  if (!entries.length) return <p className="text-sm text-slate-600">No data.</p>;
  return (
    <dl className="grid grid-cols-1 gap-x-6 gap-y-1 text-sm sm:grid-cols-2">
      {entries.map(([k, v]) => (
        <div key={k} className="flex justify-between gap-3 border-b border-slate-100 py-1">
          <dt className="text-slate-600">{k.replace(/_paise$/, "").replace(/_/g, " ")}</dt>
          <dd className="num text-right font-medium text-slate-900">{format ? format(k, v) : renderValue(v)}</dd>
        </div>
      ))}
    </dl>
  );
}
export function renderValue(v: unknown): ReactNode {
  if (v === null || v === undefined) return "—";
  if (typeof v === "boolean") return v ? "Yes" : "No";
  if (typeof v === "object") return <code className="text-xs">{JSON.stringify(v)}</code>;
  return String(v);
}

export function fmtDate(d: string | null | undefined): string {
  if (!d) return "—";
  const dt = new Date(d.length === 10 ? d + "T00:00:00" : d);
  if (Number.isNaN(dt.getTime())) return d;
  return dt.toLocaleDateString("en-IN", { day: "2-digit", month: "short", year: "numeric" });
}
export function fmtDateTime(d: string | null | undefined): string {
  if (!d) return "—";
  const dt = new Date(d);
  return Number.isNaN(dt.getTime()) ? d : dt.toLocaleString("en-IN", { day: "2-digit", month: "short", year: "numeric", hour: "2-digit", minute: "2-digit" });
}
export function fmtBytes(n: number): string {
  if (n < 1024) return `${n} B`;
  if (n < 1024 * 1024) return `${(n / 1024).toFixed(1)} KB`;
  return `${(n / 1024 / 1024).toFixed(1)} MB`;
}
export function humanize(s: string | null | undefined): string { return s ? s.replace(/_/g, " ") : "—"; }
