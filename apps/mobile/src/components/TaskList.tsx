/** Tasks with due dates; overdue surfaced first and highlighted (F-041). */
import React from "react";
import { View } from "react-native";
import { useRouter } from "expo-router";
import { useAuth } from "../auth/AuthContext";
import type { Task } from "../api/types";
import { formatDate, isOverdue } from "../lib/money";
import { useTheme } from "../theme/ThemeContext";
import { Badge, Button, Card, Empty, P } from "./ui";

export function sortTasks(tasks: Task[]): Task[] {
  const key = (t: Task) => (t.status === "done" ? 2 : t.overdue || isOverdue(t.due_date) ? 0 : 1);
  return [...tasks].sort((a, b) => key(a) - key(b) || (a.due_date ?? "9999").localeCompare(b.due_date ?? "9999"));
}

export function TaskList({ tasks, onChanged }: { tasks: Task[]; onChanged: () => void }) {
  const { api } = useAuth();
  const t = useTheme();
  const router = useRouter();
  if (!tasks.length) return <Empty text="No tasks." />;
  return (
    <>
      {sortTasks(tasks).map((task) => {
        const overdue = task.status !== "done" && (task.overdue || isOverdue(task.due_date));
        const open = () => {
          if (task.ref_type === "exception" && task.ref_id) router.push({ pathname: "/exceptions/[id]", params: { id: task.ref_id } });
          else if (task.ref_type === "workpaper" && task.ref_id) router.push({ pathname: "/workpapers/[id]", params: { id: task.ref_id } });
          else if (task.engagement_id) router.push({ pathname: "/engagements/[id]", params: { id: task.engagement_id } });
        };
        return (
          <Card key={task.id} onPress={open} style={overdue ? { borderColor: t.danger } : undefined}>
            <View style={{ flexDirection: "row", alignItems: "flex-start" }}>
              <View style={{ flex: 1 }}>
                <P>{task.title}</P>
                {task.description ? <P muted>{task.description}</P> : null}
                <P style={{ color: overdue ? t.danger : t.muted, fontSize: 13 }}>
                  {task.due_date ? `Due ${formatDate(task.due_date)}` : "No due date"}
                  {overdue ? " · overdue" : ""}
                </P>
              </View>
              <Badge label={overdue ? "overdue" : task.status} />
            </View>
            {task.status !== "done" ? (
              <Button
                title="Mark done"
                kind="ghost"
                onPress={async () => {
                  await api.tasks.update(task.id, { status: "done" }).catch(() => {});
                  onChanged();
                }}
              />
            ) : null}
          </Card>
        );
      })}
    </>
  );
}
