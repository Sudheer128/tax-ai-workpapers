/**
 * Page image with the bbox highlight (F-011). bbox is [x0,y0,x1,y1] in page units (PDF points,
 * origin top-left), scaled to the rendered width. The image is fetched with the bearer token and kept
 * in memory only (data URI), so no document page is cached on disk.
 */
import React, { useEffect, useState } from "react";
import { Image, ScrollView, View, type LayoutChangeEvent } from "react-native";
import { useAuth } from "../auth/AuthContext";
import type { BBox } from "../api/types";
import { loadImageDataUri } from "../lib/files";
import { useTheme } from "../theme/ThemeContext";
import { Button, ErrorBox, Loading } from "./ui";

export function EvidenceImage({
  imageUrl,
  pageWidth,
  pageHeight,
  bbox,
}: {
  imageUrl: string;
  pageWidth: number | null;
  pageHeight: number | null;
  bbox: BBox | null;
}) {
  const { api } = useAuth();
  const t = useTheme();
  const [uri, setUri] = useState<string | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [boxW, setBoxW] = useState(0);
  const [zoom, setZoom] = useState(1);

  useEffect(() => {
    let live = true;
    setUri(null);
    setErr(null);
    loadImageDataUri(api, imageUrl).then(
      (u) => live && setUri(u),
      (e) => live && setErr(e instanceof Error ? e.message : String(e)),
    );
    return () => {
      live = false;
      setUri(null); // drop the in-memory page image when leaving
    };
  }, [api, imageUrl]);

  const onLayout = (e: LayoutChangeEvent) => setBoxW(e.nativeEvent.layout.width);
  const pw = pageWidth && pageWidth > 0 ? pageWidth : 595; // A4 in PDF points when unknown
  const ph = pageHeight && pageHeight > 0 ? pageHeight : 842;
  const w = boxW * zoom;
  const scale = w / pw;
  const h = ph * scale;
  const box = bbox
    ? { left: bbox[0] * scale - 3, top: bbox[1] * scale - 3, width: (bbox[2] - bbox[0]) * scale + 6, height: (bbox[3] - bbox[1]) * scale + 6 }
    : null;
  const viewportH = Math.min(h, (boxW * ph) / pw);
  const offset = box && zoom > 1
    ? { x: Math.max(0, box.left + box.width / 2 - boxW / 2), y: Math.max(0, box.top + box.height / 2 - viewportH / 2) }
    : { x: 0, y: 0 };

  return (
    <View onLayout={onLayout}>
      <ErrorBox message={err} />
      {!uri && !err ? <Loading /> : null}
      {uri && boxW > 0 ? (
        <ScrollView
          key={`z${zoom}`}
          style={{ height: viewportH, borderWidth: 1, borderColor: t.border }}
          contentOffset={offset}
          nestedScrollEnabled
        >
          <ScrollView horizontal contentOffset={{ x: offset.x, y: 0 }} nestedScrollEnabled>
            <View style={{ width: w, height: h }}>
              <Image source={{ uri }} style={{ width: w, height: h }} resizeMode="stretch" accessibilityLabel="Source page" />
              {box ? (
                <View
                  pointerEvents="none"
                  accessibilityLabel="Highlighted source region"
                  style={{
                    position: "absolute",
                    ...box,
                    borderWidth: 3,
                    borderColor: "#F5A623",
                    backgroundColor: "rgba(245,166,35,0.18)",
                    borderRadius: 2,
                  }}
                />
              ) : null}
            </View>
          </ScrollView>
        </ScrollView>
      ) : null}
      {uri && box ? (
        <Button title={zoom > 1 ? "Show whole page" : "Zoom to highlight"} kind="ghost" onPress={() => setZoom(zoom > 1 ? 1 : 3)} />
      ) : null}
    </View>
  );
}
