"use client";
import { Suspense, useState } from "react";
import { useSearchParams } from "next/navigation";
import type { Task } from "@taxai/shared-ts";
import { api } from "@/lib/api";
import { useAction, useQuery } from "@/lib/hooks";
import { TaskTable } from "@/components/app-bits";
import { memberName, useMembers } from "@/components/comments";
import { Card, Empty, ErrorBox, Loading, PageHeader, Toggle } from "@/components/ui";

function MyTasks() {
  const sp = useSearchParams();
  const [overdue, setOverdue] = useState(sp.get("overdue") === "1");
  const [mine, setMine] = useState(sp.get("overdue") !== "1");
  const q = useQuery<Task[]>(() => api.platform.myTasks({ mine: mine || undefined, overdue: overdue || undefined }), [mine, overdue]);
  const members = useMembers();
  const toggle = useAction(async (t: Task) => { const n = await api.platform.updateTask(t.id, { status: t.status === "done" ? "open" : "done" }); q.setData((p) => (p ?? []).map((x) => (x.id === n.id ? { ...x, ...n } : x))); });
  return (
    <div className="space-y-5">
      <PageHeader title="Tasks" subtitle="Across all engagements. Overdue items are listed first." />
      <Card title={`${q.data?.length ?? 0} tasks`} actions={<div className="flex gap-6"><Toggle label="Only mine" checked={mine} onChange={setMine} /><Toggle label="Only overdue" checked={overdue} onChange={setOverdue} /></div>}>
        <ErrorBox error={toggle.error} />
        {q.loading ? <Loading /> : q.error ? <ErrorBox error={q.error} /> : (q.data ?? []).length === 0 ? <Empty title="No tasks match" /> :
          <TaskTable items={q.data!} memberName={(id) => memberName(members.data, id)} onToggle={(t) => void toggle.run(t)} />}
      </Card>
    </div>
  );
}
export default function Page() { return <Suspense><MyTasks /></Suspense>; }
