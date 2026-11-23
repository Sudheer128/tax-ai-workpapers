/**
 * On-device capture quality check (AI-09: "Reason displayed to user").
 *
 * Heuristics (documented, deterministic, run before anything leaves the phone):
 *  - Resolution: the short edge of the captured image must be >= MIN_SHORT_EDGE px
 *    (~A4 at ~100 dpi, enough for OCR of statement text).
 *  - Blur: variance of the 4-neighbour Laplacian over the luma channel of a copy downscaled to
 *    ANALYSIS_WIDTH px wide. Sharp text gives strong edges (high variance); a soft image gives
 *    low variance. Below BLUR_VARIANCE_MIN is flagged "blurry".
 *  - Darkness / glare: mean luma below DARK_MEAN_MAX is "too dark"; above BRIGHT_MEAN_MIN with low
 *    contrast is "washed out / glare".
 *  - Contrast: luma standard deviation below LOW_CONTRAST_STD is "low contrast" (blank page or fog).
 * The server runs its own AI-09 quality stage as well; this is a fast first gate so users can
 * retake before uploading. Users may still upload a flagged page (e.g. a genuinely faint receipt).
 */

export const MIN_SHORT_EDGE = 900;
export const ANALYSIS_WIDTH = 320;
/**
 * Calibrated on synthetic text pages at ANALYSIS_WIDTH: sharp ≈ 8,000–17,000; a 3×3 box blur
 * ≈ 650–2,250; a 5×5 box blur (≈ 12 px blur at 2,000 px width, unreadable small print) ≈ 140–420.
 * Re-calibrate on the AI-09 eval set of real captures.
 */
export const BLUR_VARIANCE_MIN = 150;
/** Below this luma std-dev the page is effectively blank, so blur cannot be judged. */
export const BLANK_STD = 8;
export const DARK_MEAN_MAX = 60;
export const BRIGHT_MEAN_MIN = 235;
export const LOW_CONTRAST_STD = 18;

export type QualityIssue = "low_resolution" | "blurry" | "too_dark" | "washed_out" | "low_contrast";

export interface QualityReport {
  ok: boolean;
  issues: { code: QualityIssue; message: string }[];
  metrics: { width: number; height: number; laplacianVariance: number; meanLuma: number; stdLuma: number };
}

export const ISSUE_MESSAGES: Record<QualityIssue, string> = {
  low_resolution: "Image resolution is too low for reliable reading. Move closer or use a higher camera quality.",
  blurry: "The page looks blurry. Hold the phone steady, tap to focus and retake.",
  too_dark: "The page is too dark. Move to better light or turn on the flash.",
  washed_out: "The page looks washed out or has glare. Avoid direct light on the page.",
  low_contrast: "Very little contrast detected. Check that the whole page is in frame and in focus.",
};

/** Pure analysis on RGBA pixels (exported for unit testing). */
export function analysePixels(rgba: Uint8Array, w: number, h: number) {
  const n = w * h;
  const luma = new Float32Array(n);
  let sum = 0;
  for (let i = 0, p = 0; i < n; i++, p += 4) {
    const y = 0.299 * rgba[p] + 0.587 * rgba[p + 1] + 0.114 * rgba[p + 2];
    luma[i] = y;
    sum += y;
  }
  const mean = sum / n;
  let sq = 0;
  for (let i = 0; i < n; i++) sq += (luma[i] - mean) ** 2;
  const std = Math.sqrt(sq / n);

  let lSum = 0;
  let lSq = 0;
  let count = 0;
  for (let y = 1; y < h - 1; y++) {
    for (let x = 1; x < w - 1; x++) {
      const i = y * w + x;
      const lap = luma[i - 1] + luma[i + 1] + luma[i - w] + luma[i + w] - 4 * luma[i];
      lSum += lap;
      lSq += lap * lap;
      count++;
    }
  }
  const lMean = count ? lSum / count : 0;
  const variance = count ? lSq / count - lMean * lMean : 0;
  return { laplacianVariance: variance, meanLuma: mean, stdLuma: std };
}

export function judge(metrics: QualityReport["metrics"]): QualityReport {
  const issues: QualityReport["issues"] = [];
  const add = (code: QualityIssue) => issues.push({ code, message: ISSUE_MESSAGES[code] });
  if (Math.min(metrics.width, metrics.height) < MIN_SHORT_EDGE) add("low_resolution");
  if (metrics.meanLuma < DARK_MEAN_MAX) add("too_dark");
  else if (metrics.meanLuma > BRIGHT_MEAN_MIN && metrics.stdLuma < LOW_CONTRAST_STD * 2) add("washed_out");
  // Dark or completely blank images also have low Laplacian variance; only call it blur when the
  // page is exposed well enough and has some content.
  if (metrics.laplacianVariance < BLUR_VARIANCE_MIN && metrics.meanLuma >= DARK_MEAN_MAX && metrics.stdLuma >= BLANK_STD) add("blurry");
  if (metrics.stdLuma < LOW_CONTRAST_STD) add("low_contrast");
  return { ok: issues.length === 0, issues, metrics };
}

