/**
 * Camera document scan (client + staff): multi-page capture, crop (system editor on capture) and
 * rotate, on-device quality check with the reason shown (AI-09), optional combine-to-PDF, then upload
 * with progress and retry (F-003, F-005) using source="mobile".
 */
import React, { useState } from "react";
import { Alert, Image, Platform, Switch, View } from "react-native";
import { useLocalSearchParams } from "expo-router";
import * as ImagePicker from "expo-image-picker";
import * as DocumentPicker from "expo-document-picker";
import { manipulateAsync, SaveFormat } from "expo-image-manipulator";
import * as Print from "expo-print";
import { Badge, Button, Card, ErrorBox, H2, P, Screen } from "../../../../src/components/ui";
import { LanguagePicker, useCaptureLanguage } from "../../../../src/components/LanguagePicker";
import { UploadQueueView, useUploadQueue } from "../../../../src/components/UploadQueue";
import { checkImageQuality, type QualityReport } from "../../../../src/lib/quality";
import { safeDelete } from "../../../../src/lib/tempfiles";
import { useSensitiveScreen } from "../../../../src/lib/hooks";
import { useTheme } from "../../../../src/theme/ThemeContext";

interface PageShot {
  key: string;
  uri: string;
  width: number;
  height: number;
  quality?: QualityReport;
  checking: boolean;
  checkError?: string;
}

const stamp = () => {
  const d = new Date();
  const p = (n: number) => String(n).padStart(2, "0");
  return `${d.getFullYear()}${p(d.getMonth() + 1)}${p(d.getDate())}_${p(d.getHours())}${p(d.getMinutes())}${p(d.getSeconds())}`;
};

export default function Scan() {
  useSensitiveScreen("scan");
  const { id } = useLocalSearchParams<{ id: string }>();
  const t = useTheme();
  const [lang, setLang] = useCaptureLanguage();
  const queue = useUploadQueue(id, "mobile", lang || undefined);
  const [pages, setPages] = useState<PageShot[]>([]);
  const [combine, setCombine] = useState(Platform.OS !== "web");
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);

  async function runCheck(shot: PageShot) {
    try {
      const q = await checkImageQuality(shot.uri, shot.width, shot.height);
      setPages((ps) => ps.map((p) => (p.key === shot.key ? { ...p, quality: q, checking: false } : p)));
    } catch (e) {
      setPages((ps) =>
        ps.map((p) => (p.key === shot.key ? { ...p, checking: false, checkError: e instanceof Error ? e.message : String(e) } : p)),
      );
    }
  }

  function addAssets(assets: ImagePicker.ImagePickerAsset[]) {
    const shots = assets.map((a, i) => ({
      key: `${Date.now()}_${i}_${Math.random().toString(36).slice(2, 6)}`,
      uri: a.uri,
      width: a.width,
      height: a.height,
      checking: true,
    }));
    setPages((ps) => [...ps, ...shots]);
    shots.forEach((s) => void runCheck(s));
  }

  async function capture() {
    setErr(null);
    const perm = await ImagePicker.requestCameraPermissionsAsync();
    if (!perm.granted) return setErr("Camera permission is needed to scan documents.");
    const r = await ImagePicker.launchCameraAsync({
      mediaTypes: ["images"],
      allowsEditing: true, // system crop UI
      quality: 0.9,
      exif: false,
    });
    if (!r.canceled) addAssets(r.assets);
  }

  async function pickPhotos() {
    setErr(null);
    const r = await ImagePicker.launchImageLibraryAsync({
      mediaTypes: ["images"],
      allowsMultipleSelection: true,
      quality: 0.9,
      exif: false,
    });
    if (!r.canceled) addAssets(r.assets);
  }

  async function pickFiles() {
    setErr(null);
    const r = await DocumentPicker.getDocumentAsync({
      multiple: true,
      copyToCacheDirectory: true,
      type: [
        "application/pdf",
        "image/jpeg",
        "image/png",
        "text/csv",
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        "application/vnd.ms-excel",
      ],
    });
    if (r.canceled) return;
    queue.enqueue(
      r.assets.map((a, i) => ({
        key: `f_${Date.now()}_${i}`,
        file: { uri: a.uri, name: a.name, mime: a.mimeType ?? "application/octet-stream" },
        cleanup: [a.uri],
      })),
    );
  }

  async function rotate(shot: PageShot) {
    const r = await manipulateAsync(shot.uri, [{ rotate: 90 }], { compress: 0.9, format: SaveFormat.JPEG });
    safeDelete(shot.uri);
    const next = { ...shot, uri: r.uri, width: r.width, height: r.height, checking: true, quality: undefined };
    setPages((ps) => ps.map((p) => (p.key === shot.key ? next : p)));
    void runCheck(next);
  }

  function remove(shot: PageShot) {
    safeDelete(shot.uri);
    setPages((ps) => ps.filter((p) => p.key !== shot.key));
  }

  async function toPdf(shots: PageShot[]): Promise<string> {
    const imgs: string[] = [];
    for (const s of shots) {
      const r = await manipulateAsync(s.uri, [{ resize: { width: Math.min(s.width, 1800) } }], {
        compress: 0.8,
        format: SaveFormat.JPEG,
        base64: true,
      });
      safeDelete(r.uri);
      imgs.push(r.base64 ?? "");
    }
    const html = `<html><head><style>@page{margin:0}body{margin:0}img{width:100%;display:block;page-break-after:always}</style></head><body>${imgs
      .map((b) => `<img src="data:image/jpeg;base64,${b}"/>`)
      .join("")}</body></html>`;
    const out = await Print.printToFileAsync({ html, width: 595, height: 842 });
    return out.uri;
  }

  async function doUpload() {
    setBusy(true);
    setErr(null);
    try {
      const name = `scan_${stamp()}`;
      if (combine && pages.length > 0) {
        const pdf = await toPdf(pages);
        queue.enqueue([
          { key: `pdf_${name}`, file: { uri: pdf, name: `${name}.pdf`, mime: "application/pdf" }, cleanup: [pdf, ...pages.map((p) => p.uri)] },
        ]);
      } else {
        queue.enqueue(
          pages.map((p, i) => ({
            key: `img_${name}_${i}`,
            file: { uri: p.uri, name: `${name}_p${i + 1}.jpg`, mime: "image/jpeg" },
            cleanup: [p.uri],
          })),
        );
      }
      setPages([]);
    } catch (e) {
      setErr(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  }

  function confirmUpload() {
    const flagged = pages.filter((p) => p.quality && !p.quality.ok).length;
    if (!flagged) return void doUpload();
    const msg = `${flagged} page(s) have quality warnings. Retaking usually gives better results.`;
    if (Platform.OS === "web") return void doUpload();
    Alert.alert("Quality warnings", msg, [
      { text: "Retake", style: "cancel" },
      { text: "Upload anyway", onPress: () => void doUpload() },
    ]);
  }

  const checking = pages.some((p) => p.checking);

  return (
    <Screen>
      <Card>
        <LanguagePicker value={lang} onChange={setLang} />
        <View style={{ flexDirection: "row", flexWrap: "wrap", gap: 8 }}>
          {Platform.OS !== "web" ? <Button title="Capture page" onPress={capture} /> : null}
          <Button title="Choose photos" kind="secondary" onPress={pickPhotos} />
          <Button title="Choose files (PDF, Excel, CSV)" kind="secondary" onPress={pickFiles} />
        </View>
        <P muted style={{ fontSize: 13, marginTop: 6 }}>
          Tip: flat page, good light, fill the frame. Each page is checked on the phone for blur, darkness and resolution before upload.
        </P>
      </Card>

      <ErrorBox message={err} />

      {pages.length ? (
        <>
          <H2>
            {pages.length} page{pages.length > 1 ? "s" : ""} captured
          </H2>
          {pages.map((p, i) => (
            <Card key={p.key}>
              <View style={{ flexDirection: "row" }}>
                <Image source={{ uri: p.uri }} style={{ width: 84, height: 112, borderRadius: 4, backgroundColor: t.border }} />
                <View style={{ flex: 1, marginLeft: 12 }}>
                  <P>
                    Page {i + 1} · {p.width}×{p.height}
                  </P>
                  {p.checking ? <Badge label="checking quality…" tone="muted" /> : null}
                  {p.quality?.ok ? <Badge label="quality ok" tone="success" /> : null}
                  {p.quality?.issues.map((q) => (
                    <P key={q.code} style={{ color: t.warning, fontSize: 13 }}>
                      ⚠ {q.message}
                    </P>
                  ))}
                  {p.checkError ? <P muted>Quality check unavailable: {p.checkError}</P> : null}
                  <View style={{ flexDirection: "row", flexWrap: "wrap" }}>
                    <Button title="Rotate" kind="ghost" onPress={() => rotate(p)} />
                    {Platform.OS !== "web" ? (
                      <Button
                        title="Retake"
                        kind="ghost"
                        onPress={async () => {
                          remove(p);
                          await capture();
                        }}
                      />
                    ) : null}
                    <Button title="Remove" kind="ghost" onPress={() => remove(p)} />
                  </View>
                </View>
              </View>
            </Card>
          ))}
          <Card>
            {Platform.OS !== "web" ? (
              <View style={{ flexDirection: "row", alignItems: "center", justifyContent: "space-between" }}>
                <P>Combine pages into one PDF</P>
                <Switch value={combine} onValueChange={setCombine} accessibilityLabel="Combine pages into one PDF" />
              </View>
            ) : null}
            <Button title="Upload" onPress={confirmUpload} busy={busy} disabled={checking} />
          </Card>
        </>
      ) : null}

      <UploadQueueView items={queue.items} onRetry={queue.retryFailed} />
    </Screen>
  );
}
