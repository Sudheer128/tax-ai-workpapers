import React from "react";
import { useLocalSearchParams } from "expo-router";
import { useAuth } from "../../../../src/auth/AuthContext";
import { ErrorBox, Loading, Screen } from "../../../../src/components/ui";
import { TaskList } from "../../../../src/components/TaskList";
import { useQuery } from "../../../../src/lib/hooks";

export default function EngagementTasks() {
  const { id } = useLocalSearchParams<{ id: string }>();
  const { api } = useAuth();
  const q = useQuery(() => api.tasks.forEngagement(id), [id]);
  return (
    <Screen refreshing={q.loading} onRefresh={q.reload}>
      <ErrorBox message={q.error} onRetry={q.reload} />
      {q.loading && !q.data ? <Loading /> : null}
      {q.data ? <TaskList tasks={q.data} onChanged={q.reload} /> : null}
    </Screen>
  );
}
