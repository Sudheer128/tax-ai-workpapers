import React, { useState } from "react";
import { Switch, View } from "react-native";
import { useAuth } from "../../../src/auth/AuthContext";
import { ErrorBox, Loading, P, Screen } from "../../../src/components/ui";
import { TaskList } from "../../../src/components/TaskList";
import { useQuery } from "../../../src/lib/hooks";

export default function MyTasks() {
  const { api } = useAuth();
  const [overdueOnly, setOverdueOnly] = useState(false);
  const q = useQuery(() => api.platform.myTasks({ mine: true, overdue: overdueOnly || undefined }), [api, overdueOnly]);
  return (
    <Screen refreshing={q.loading} onRefresh={q.reload}>
      <View style={{ flexDirection: "row", alignItems: "center", justifyContent: "space-between", marginBottom: 8 }}>
        <P>Overdue only</P>
        <Switch value={overdueOnly} onValueChange={setOverdueOnly} accessibilityLabel="Show overdue tasks only" />
      </View>
      <ErrorBox message={q.error} onRetry={q.reload} />
      {q.loading && !q.data ? <Loading /> : null}
      {q.data ? <TaskList tasks={q.data} onChanged={q.reload} /> : null}
    </Screen>
  );
}
