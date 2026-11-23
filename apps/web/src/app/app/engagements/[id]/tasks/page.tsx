"use client";
import { useState, type FormEvent } from "react";
import type { Task } from "@taxai/shared-ts";
import { api } from "@/lib/api";
import { useAction, useQuery } from "@/lib/hooks";
import { useEngagement } from "@/lib/engagement";
import { useSession } from "@/lib/session";
import { TaskTable, isOverdue } from "@/components/app-bits";
import { memberName, useMembers } from "@/components/comments";
import { Button, Card, Empty, ErrorBox, Loading, Select, SelectField, TextField } from "@/components/ui";

export default function Tasks() {
  const { engagement: e } = useEngagement();
  const { can } = useSession();
  const tasks = useQuery<Task[]>(() => api.platform.tasks(e.id), [e.id]);
  const members = useMembers();
  const [filter, setFilter] = useState<"all" | "open" | "overdue" | "mine">("open");
  const { me } = useSession();
  const toggle = useAction(async (t: Task) => { const n = await api.platform.updateTask(t.id, { status: t.status === "done" ? "open" : "done" }); tasks.setData((p) => (p ?? []).map((x) => (x.id === n.id ? { ...x, ...n } : x))); });
  const list = (tasks.data ?? []).filter((t) => filter === "all" ? true : filter === "open" ? t.status !== "done" : filter === "overdue" ? isOverdue(t) : t.assignee_id === me.user.id)
    .sort((a, b) => Number(isOverdue(b)) - Number(isOverdue(a)) || (a.due_date ?? "9").localeCompare(b.due_date ?? "9"));

  return (
    <div className="grid gap-5 xl:grid-cols-[2fr_1fr]">
      <Card title="Tasks (F-041)" actions={<label className="text-sm"><span className="sr-only">Filter tasks</span><Select value={filter} onChange={(ev) => setFilter(ev.target.value as typeof filter)} className="w-36"><option value="open">Open</option><option value="overdue">Overdue</option><option value="mine">Mine</option><option value="all">All</option></Select></label>}>
        <ErrorBox error={toggle.error} />
        {tasks.loading ? <Loading /> : tasks.error ? <ErrorBox error={tasks.error} /> : list.length === 0 ? <Empty title="No tasks match" /> :
          <TaskTable items={list} memberName={(id) => memberName(members.data, id)} onToggle={can("write") ? (t) => void toggle.run(t) : undefined} />}
      </Card>
      <div className="space-y-5">
        {can("write") && <NewTask onCreated={(t) => tasks.setData((p) => [t, ...(p ?? [])])} />}
        <p className="text-xs text-slate-600">Tasks can also be created from an exception. Discussion happens on the item itself (field, exception, workpaper, document) so every comment stays tied to its source.</p>
      </div>
    </div>
  );
}

function NewTask({ onCreated }: { onCreated: (t: Task) => void }) {
  const { engagement: e } = useEngagement();
  const members = useMembers();
  const [title, setTitle] = useState("");
  const [assignee, setAssignee] = useState("");
  const [due, setDue] = useState("");
  const create = useAction(async () => { onCreated(await api.platform.createTask(e.id, { title, assignee_id: assignee || null, due_date: due || null })); setTitle(""); setDue(""); });
  return (
    <Card title="New task">
      <form className="space-y-3" onSubmit={(ev: FormEvent) => { ev.preventDefault(); void create.run(); }}>
        <TextField label="Title" value={title} onChange={(ev) => setTitle(ev.target.value)} required />
        <SelectField label="Assignee" value={assignee} onChange={(ev) => setAssignee(ev.target.value)}><option value="">Unassigned</option>{(members.data ?? []).filter((m) => m.role !== "client").map((m) => <option key={m.user_id} value={m.user_id}>{m.name}</option>)}</SelectField>
        <TextField label="Due date" type="date" value={due} onChange={(ev) => setDue(ev.target.value)} />
        <ErrorBox error={create.error} />
        <Button type="submit" busy={create.busy} disabled={!title.trim()}>Add task</Button>
      </form>
    </Card>
  );
}
