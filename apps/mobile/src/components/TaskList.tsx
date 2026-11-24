/**
 * Tasks with due dates; overdue surfaced first and highlighted (F-041). `overdue`, `days_overdue`
 * and `sla_state` are computed by the server.
 */
import React from "react";
import { View } from "react-native";
import { useRouter } from "expo-router";
import { useAuth } from "../auth/AuthContext";
import type { Task } from "../api/types";
import { formatDate } from "../lib/money";
import { errorMessage } from "../lib/hooks";
import { useTheme } from "../theme/ThemeContext";
import { Badge, Button, Card, Empty, ErrorBox, P } from "./ui";

export function sortTasks(tasks: Task[]): Task[] {
  const key = (t: Task) => (t.status === "done" ? 2 : t.overdue ? 0 : 1);
  return [...tasks].sort((a, b) => key(a) - key(b) || (a.due_date ?? "9999").localeCompare(b.due_date ?? "9999"));
}

const SLA_LABEL: Record<string, string> = { on_track: "on track", due_soon: "due soon", overdue: "overdue", done: "done" };

export function TaskList({ tasks, onChanged }: { tasks: Task[]; onChanged: () => void }) {
  const { api } = useAuth();
  const t = useTheme();
  const router = useRouter();
  const [err, setErr] = React.useState<string | null>(null);
  if (!tasks.length) return <Empty text="No tasks." />;
  return (
    <>
      <ErrorBox message={err} />
      {sortTasks(tasks).map((task) => {
        const overdue = task.status !== "done" && task.overdue;
        const open = () => {
          if (task.ref_type === "exception" && task.ref_id) router.push({ pathname: "/exceptions/[id]", params: { id: task.ref_id } });
          else if (task.ref_type === "workpaper" && task.ref_id) router.push({ pathname: "/workpapers/[id]", params: { id: task.ref_id } });
          else router.push({ pathname: "/engagements/[id]", params: { id: task.engagement_id } });
        };
        return (
          <Card key={task.id} onPress={open} style={overdue ? { borderColor: t.danger } : undefined}>
            <View style={{ flexDirection: "row", alignItems: "flex-start" }}>
              <View style={{ flex: 1 }}>
                <P>{task.title}</P>
                <P style={{ color: overdue ? t.danger : t.muted, fontSize: 13 }}>
                  {task.due_date ? `Due ${formatDate(task.due_date)}` : "No due date"}
                  {overdue && task.days_overdue > 0 ? ` · ${task.days_overdue} day(s) overdue` : ""}
                </P>
              </View>
              <Badge
                label={SLA_LABEL[task.sla_state] ?? task.sla_state}
                tone={overdue ? "danger" : task.sla_state === "due_soon" ? "warning" : task.status === "done" ? "success" : "muted"}
              />
            </View>
            {task.status !== "done" ? (
              <Button
                title="Mark done"
                kind="ghost"
                onPress={async () => {
                  setErr(null);
                  try {
                    await api.platform.updateTask(task.id, { status: "done" });
                    onChanged();
                  } catch (e) {
                    setErr(errorMessage(e));
                  }
                }}
              />
            ) : null}
          </Card>
        );
      })}
    </>
  );
}
