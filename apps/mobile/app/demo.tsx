/**
 * 3-step instant trial on synthetic data (F-001, F-004): 1) load sample pack, 2) analyse, 3) export.
 * POST /demo/start creates an anonymous demo firm (no MFA, clearly synthetic) and returns a token;
 * POST /demo/{engagement_id}/run-sample runs the pipeline on the sample pack.
 */
import React, { useEffect, useRef, useState } from "react";
import { View } from "react-native";
import { useRouter } from "expo-router";
import { useAuth } from "../src/auth/AuthContext";
import { Badge, Button, Card, ErrorBox, H1, H2, P, Screen } from "../src/components/ui";
import { errorMessage } from "../src/lib/hooks";
import { downloadAndShare } from "../src/lib/files";
import type { TaxDocument, Workpaper } from "../src/api/types";

type Step = 1 | 2 | 3;
const BUSY = new Set(["uploaded", "processing"]);

export default function Demo() {
  const auth = useAuth();
  const api = auth.api;
  const router = useRouter();
  const [step, setStep] = useState<Step>(1);
  const [engagementId, setEngagementId] = useState<string | null>(null);
  const [docs, setDocs] = useState<TaxDocument[]>([]);
  const [wps, setWps] = useState<Workpaper[]>([]);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const alive = useRef(true);
  useEffect(() => () => void (alive.current = false), []);

  async function start() {
    setBusy(true);
    setErr(null);
    try {
      const eid = await auth.startDemo();
      setEngagementId(eid);
      setDocs(await api.documents.list(eid));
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
      await api.demo.runSample(engagementId);
      // Processing runs in workers; poll until no document is still in flight (max ~2 min).
      for (let i = 0; i < 60 && alive.current; i++) {
        const d = await api.documents.list(engagementId);
        setDocs(d);
        if (d.length && !d.some((x) => BUSY.has(x.status))) break;
        await new Promise((r) => setTimeout(r, 2000));
      }
      setWps(await api.workpapers.list(engagementId).catch(() => []));
      setStep(3);
    } catch (e) {
      setErr(errorMessage(e));
    } finally {
      setBusy(false);
    }
  }

  async function download(wp: Workpaper) {
    try {
      await downloadAndShare(api.http, api.workpapers.xlsxPath(wp.id), `demo-workpaper-${wp.template_code}.xlsx`,
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet");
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
        <H2>1. Load sample documents</H2>
        <P muted>A synthetic pack (bank statement, ledger, AIS, Form 16). Nothing personal is uploaded.</P>
        <Button title={step > 1 ? "Loaded" : "Start demo"} onPress={start} busy={busy && step === 1} disabled={step > 1} />
      </Card>

      <Card>
        <H2>2. Analyse</H2>
        <P muted>Classify, extract with evidence, reconcile.</P>
        {docs.map((d) => (
          <View key={d.id} style={{ flexDirection: "row", alignItems: "center", marginVertical: 2 }}>
            <P style={{ flex: 1 }}>{d.generated_name || d.original_filename}</P>
            <Badge label={d.status} />
          </View>
        ))}
        <Button title={step > 2 ? "Analysed" : "Analyse sample"} onPress={analyse} busy={busy && step === 2} disabled={step !== 2} />
      </Card>

      <Card>
        <H2>3. Export</H2>
        <P muted>Download the evidenced Excel workpaper, or open the engagement to tap any number and see its source.</P>
        {step === 3 && wps.length === 0 ? <P muted>No workpaper was generated yet. Open the engagement to continue.</P> : null}
        {wps.map((w) => (
          <Button key={w.id} title={`Download ${w.template_code} (.xlsx)`} kind="secondary" onPress={() => download(w)} />
        ))}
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
