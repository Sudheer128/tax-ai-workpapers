/**
 * 3-step instant trial on synthetic data (F-001, F-004): 1) start, 2) analyse the sample pack,
 * 3) download the evidenced workbook.
 *  - POST /demo/start creates an anonymous demo firm (no MFA, clearly synthetic) and returns a token.
 *  - POST /demo/{engagement_id}/run-sample uploads + analyses the sample pack and returns
 *    {steps: [{step: upload|analyze|download, status, ...}], documents, workpaper_id, download_url}.
 *  - GET download_url (/demo/{id}/download) returns the xlsx.
 */
import React, { useState } from "react";
import { View } from "react-native";
import { useRouter } from "expo-router";
import { useAuth } from "../src/auth/AuthContext";
import { Badge, Button, Card, ErrorBox, H1, H2, P, Screen } from "../src/components/ui";
import { errorMessage } from "../src/lib/hooks";
import { downloadAndShare, XLSX_MIME } from "../src/lib/files";
import type { DemoRunOut, DemoStep } from "../src/api/types";

type Step = 1 | 2 | 3;

function StepRow({ s }: { s: DemoStep }) {
  const detail =
    s.step === "upload" && s.files
      ? `${s.files.filter((f) => f.ok).length} of ${s.files.length} file(s)`
      : s.step === "analyze" && s.runs
        ? `${s.runs.filter((r) => r.ok).length} of ${s.runs.length} reconciliation(s)`
        : "";
  return (
    <View style={{ marginVertical: 2 }}>
      <View style={{ flexDirection: "row", alignItems: "center" }}>
        <P style={{ flex: 1 }}>
          {s.step}
          {detail ? ` · ${detail}` : ""}
        </P>
        <Badge label={s.status} />
      </View>
      {s.error ? <P muted>{s.error}</P> : null}
      {(s.reasons ?? []).map((r, i) => (
        <P key={i} muted>
          • {r}
        </P>
      ))}
    </View>
  );
}

export default function Demo() {
  const auth = useAuth();
  const api = auth.api;
  const router = useRouter();
  const [step, setStep] = useState<Step>(1);
  const [engagementId, setEngagementId] = useState<string | null>(null);
  const [run, setRun] = useState<DemoRunOut | null>(null);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);

  async function start() {
    setBusy(true);
    setErr(null);
    try {
      setEngagementId(await auth.startDemo());
      setStep(2);
    } catch (e) {
      setErr(errorMessage(e));
    } finally {
      setBusy(false);
    }
  }

  async function analyse() {
    if (!engagementId) return;
    setBusy(true);
    setErr(null);
    try {
      setRun(await api.platform.demoRunSample(engagementId));
      setStep(3);
    } catch (e) {
      setErr(errorMessage(e));
    } finally {
      setBusy(false);
    }
  }

  async function download() {
    if (!run) return;
    setErr(null);
    try {
      await downloadAndShare(api, run.download_url, "demo-workpaper.xlsx", XLSX_MIME);
    } catch (e) {
      setErr(errorMessage(e));
    }
  }

  return (
    <Screen>
      <H1>3-step demo</H1>
      <View style={{ flexDirection: "row", marginBottom: 12 }}>
        <Badge label="synthetic sample data" tone="accent" />
        <Badge label={`step ${step} of 3`} tone="muted" />
      </View>
      <ErrorBox message={err} />

      <Card>
        <H2>1. Start</H2>
        <P muted>Creates a temporary demo workspace with a synthetic client. Nothing personal is uploaded.</P>
        <Button title={step > 1 ? "Started" : "Start demo"} onPress={start} busy={busy && step === 1} disabled={step > 1} />
      </Card>

      <Card>
        <H2>2. Analyse</H2>
        <P muted>Uploads the synthetic sample pack, then classifies, extracts with evidence and reconciles.</P>
        {(run?.steps ?? []).map((s) => (
          <StepRow key={s.step} s={s} />
        ))}
        {(run?.documents ?? []).map((d) => (
          <View key={d.id} style={{ flexDirection: "row", alignItems: "center", marginVertical: 2 }}>
            <P style={{ flex: 1 }}>{d.filename}</P>
            <Badge label={d.status} />
          </View>
        ))}
        <Button title={step > 2 ? "Analysed" : "Analyse sample"} onPress={analyse} busy={busy && step === 2} disabled={step !== 2} />
      </Card>

      <Card>
        <H2>3. Export</H2>
        <P muted>Download the evidenced Excel workpaper, or open the engagement to tap any number and see its source.</P>
        {step === 3 && run && !run.workpaper_id ? <P muted>No workpaper was generated yet. Open the engagement to continue.</P> : null}
        {run?.workpaper_id ? <Button title="Download workpaper (.xlsx)" kind="secondary" onPress={download} /> : null}
        <Button
          title="Open the engagement"
          disabled={step !== 3 || !engagementId}
          onPress={() => router.replace({ pathname: "/engagements/[id]", params: { id: engagementId! } })}
        />
      </Card>
      {step === 1 ? <Button title="Back to sign in" kind="ghost" onPress={() => router.back()} /> : null}
    </Screen>
  );
}
