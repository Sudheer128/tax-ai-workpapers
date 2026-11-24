"use client";
/** Comments tied to an exact item (field / exception / workpaper / document / transaction) and version, with @mentions (F-042). */
import { useMemo, useRef, useState } from "react";
import type { Comment, Member } from "@taxai/shared-ts";
import { api } from "@/lib/api";
import { useQuery } from "@/lib/hooks";
import { Button, ErrorBox, Loading, cx, fmtDateTime } from "./ui";

let membersPromise: Promise<Member[]> | null = null;
export function loadMembers(): Promise<Member[]> {
  if (!membersPromise) membersPromise = api.firm.members().catch((e) => { membersPromise = null; throw e; });
  return membersPromise;
}
export function useMembers() {
  return useQuery<Member[]>(() => loadMembers().catch(() => []), []);
}
export function memberName(members: Member[] | undefined, id: string | null | undefined): string {
  if (!id) return "Unassigned";
  return members?.find((m) => m.user_id === id)?.name ?? "Unknown user";
}

export function CommentThread({ refType, refId, refVersion, documentId, pageNo, compact }:
  { engagementId?: string; refType: string; refId: string; refVersion?: string | null; documentId?: string | null; pageNo?: number | null; compact?: boolean }) {
  const comments = useQuery<Comment[]>(() => api.platform.comments({ ref_type: refType, ref_id: refId }), [refType, refId]);
  const members = useMembers();
  const [body, setBody] = useState("");
  const [mentions, setMentions] = useState<Member[]>([]);
  const [query, setQuery] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<unknown>(null);
  const ta = useRef<HTMLTextAreaElement>(null);

  const suggestions = useMemo(() => {
    if (query === null) return [];
    const q = query.toLowerCase();
    return (members.data ?? []).filter((m) => m.role !== "client" && (m.name.toLowerCase().includes(q) || m.email.toLowerCase().includes(q))).slice(0, 6);
  }, [query, members.data]);

  function onChange(v: string) {
    setBody(v);
    const caret = ta.current?.selectionStart ?? v.length;
    const m = /(^|\s)@([\w.-]*)$/.exec(v.slice(0, caret));
    setQuery(m ? m[2] : null);
    setMentions((prev) => prev.filter((p) => v.includes(`@${p.name}`)));
  }
  function pick(m: Member) {
    const caret = ta.current?.selectionStart ?? body.length;
    const before = body.slice(0, caret).replace(/@([\w.-]*)$/, `@${m.name} `);
    setBody(before + body.slice(caret));
    setMentions((prev) => (prev.some((p) => p.user_id === m.user_id) ? prev : [...prev, m]));
    setQuery(null);
    ta.current?.focus();
  }
  async function submit() {
    if (!body.trim()) return;
    setBusy(true); setErr(null);
    try {
      const c = await api.platform.addComment({ ref_type: refType, ref_id: refId, ref_version: refVersion ?? null,
        document_id: documentId ?? null, page_no: pageNo ?? null, body: body.trim(), mentions: mentions.map((m) => m.user_id) });
      comments.setData((prev) => [...(prev ?? []), c]);
      setBody(""); setMentions([]);
    } catch (e) { setErr(e); } finally { setBusy(false); }
  }

  return (
    <div className="space-y-2">
      <h3 className="text-xs font-semibold uppercase tracking-wide text-slate-600">Discussion{refVersion ? ` · v${refVersion}` : ""}</h3>
      {comments.loading ? <Loading label="Loading comments…" /> : comments.error ? <ErrorBox error={comments.error} /> : (
        <ul className={cx("space-y-2", compact ? "max-h-48 overflow-y-auto" : "")}>
          {(comments.data ?? []).length === 0 && <li className="text-sm text-slate-600">No comments yet.</li>}
          {(comments.data ?? []).map((c) => (
            <li key={c.id} className="rounded border border-slate-200 bg-slate-50 p-2 text-sm">
              <p className="text-xs text-slate-600"><strong className="text-slate-800">{memberName(members.data, c.author_id)}</strong> · {fmtDateTime(c.created_at)}{c.page_no ? ` · page ${c.page_no}` : ""}{c.ref_version ? ` · v${c.ref_version}` : ""}{c.stale && <span className="ml-1 rounded bg-violet-100 px-1 text-violet-800" title={`Made on an earlier version; current is ${c.current_version ?? "newer"}`}>earlier version</span>}</p>
              <p className="whitespace-pre-wrap text-slate-900">{highlightMentions(c.body)}</p>
            </li>
          ))}
        </ul>
      )}
      <div className="relative">
        <label htmlFor={`c-${refId}`} className="sr-only">Add a comment (type @ to mention a colleague)</label>
        <textarea id={`c-${refId}`} ref={ta} value={body} onChange={(e) => onChange(e.target.value)} rows={compact ? 2 : 3}
          placeholder="Add a comment… type @ to mention" className="w-full rounded-md border border-slate-300 px-3 py-2 text-sm"
          onKeyDown={(e) => { if (e.key === "Escape") setQuery(null); if (e.key === "Enter" && (e.metaKey || e.ctrlKey)) void submit(); }} />
        {suggestions.length > 0 && (
          <ul role="listbox" aria-label="Mention a colleague" className="absolute z-10 mt-1 w-64 rounded-md border border-slate-200 bg-white shadow-lg">
            {suggestions.map((m) => (
              <li key={m.user_id}><button type="button" role="option" aria-selected="false" onClick={() => pick(m)} className="block w-full px-3 py-1.5 text-left text-sm hover:bg-slate-100 focus:bg-slate-100">{m.name} <span className="text-xs text-slate-600">· {m.role.replace("_", " ")}</span></button></li>
            ))}
          </ul>
        )}
      </div>
      {mentions.length > 0 && <p className="text-xs text-slate-600">Will notify: {mentions.map((m) => m.name).join(", ")}</p>}
      <ErrorBox error={err} />
      <Button size="sm" onClick={submit} busy={busy} disabled={!body.trim()}>Comment</Button>
    </div>
  );
}

function highlightMentions(text: string) {
  return text.split(/(@[\w.-]+(?: [A-Z][\w.-]*)?)/g).map((part, i) => part.startsWith("@") ? <mark key={i} className="rounded bg-blue-100 px-0.5 text-blue-900">{part}</mark> : part);
}
