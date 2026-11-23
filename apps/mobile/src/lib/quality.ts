/** Device side of the AI-09 quality check. The heuristics are in qualityCore.ts (pure, unit-tested). */
import { manipulateAsync, SaveFormat } from "expo-image-manipulator";
import { decode } from "jpeg-js";
import { base64ToBytes } from "./base64";
import { safeDelete } from "./tempfiles";
import { analysePixels, ANALYSIS_WIDTH, judge, type QualityReport } from "./qualityCore";

export * from "./qualityCore";

/** Analyse a local image URI. Works fully on device; nothing is uploaded. */
export async function checkImageQuality(uri: string, width: number, height: number): Promise<QualityReport> {
  const small = await manipulateAsync(uri, [{ resize: { width: ANALYSIS_WIDTH } }], {
    format: SaveFormat.JPEG,
    compress: 0.95,
    base64: true,
  });
  safeDelete(small.uri); // the analysis copy is never kept
  if (!small.base64) throw new Error("could not read image for quality check");
  const img = decode(base64ToBytes(small.base64), { useTArray: true, formatAsRGBA: true });
  const m = analysePixels(img.data, img.width, img.height);
  return judge({ width, height, ...m });
}
