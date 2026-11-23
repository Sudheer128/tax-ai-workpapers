// Pure-logic unit tests. Run with: npm test  (Node >= 22.6 strips TypeScript types natively.)
import { test } from "node:test";
import assert from "node:assert/strict";
import { formatPaise, groupIndian, isOverdue } from "../src/lib/money.ts";
import { base64ToBytes } from "../src/lib/base64.ts";
import { analysePixels, judge } from "../src/lib/qualityCore.ts";
import { asList, ApiError } from "../src/api/client.ts";
import { onColor, themeFrom, DEFAULT_THEME } from "../src/theme/themeCore.ts";

test("money: Indian grouping from integer paise", () => {
  assert.equal(formatPaise(12345678), "₹1,23,456.78");
  assert.equal(formatPaise(100), "₹1.00");
  assert.equal(formatPaise(5), "₹0.05");
  assert.equal(formatPaise(-1234567890), "-₹1,23,45,678.90");
  assert.equal(formatPaise(null), "—");
  assert.equal(groupIndian("1000000000"), "1,00,00,00,000");
  assert.equal(formatPaise(99999, { symbol: false }), "999.99");
});

test("dates: overdue is strictly before today", () => {
  const now = new Date("2026-11-23T10:00:00Z");
  assert.equal(isOverdue("2026-11-22", now), true);
  assert.equal(isOverdue("2026-11-23", now), false);
  assert.equal(isOverdue(null, now), false);
});

test("base64 decode", () => {
  assert.deepEqual([...base64ToBytes("SGVsbG8=")], [72, 101, 108, 108, 111]);
  assert.deepEqual([...base64ToBytes("AAEC")], [0, 1, 2]);
});

function image(w, h, f) {
  const px = new Uint8Array(w * h * 4);
  for (let y = 0; y < h; y++)
    for (let x = 0; x < w; x++) {
      const v = f(x, y);
      const i = (y * w + x) * 4;
      px[i] = px[i + 1] = px[i + 2] = v;
      px[i + 3] = 255;
    }
  return px;
}
function boxBlur(px, w, h, r) {
  const out = new Uint8Array(px.length);
  for (let y = 0; y < h; y++)
    for (let x = 0; x < w; x++) {
      let s = 0, n = 0;
      for (let dy = -r; dy <= r; dy++)
        for (let dx = -r; dx <= r; dx++) {
          const xx = Math.min(w - 1, Math.max(0, x + dx)), yy = Math.min(h - 1, Math.max(0, y + dy));
          s += px[(yy * w + xx) * 4];
          n++;
        }
      const i = (y * w + x) * 4;
      out[i] = out[i + 1] = out[i + 2] = Math.round(s / n);
      out[i + 3] = 255;
    }
  return out;
}
// "Text-like" page: white paper with dark strokes.
const W = 160, H = 220;
const page = image(W, H, (x, y) => ((y % 12 < 3 && x % 9 < 6) ? 30 : 235));

test("AI-09 quality: sharp, well-lit, high-res page passes", () => {
  const r = judge({ width: 2000, height: 2800, ...analysePixels(page, W, H) });
  assert.equal(r.ok, true, JSON.stringify(r));
});

test("AI-09 quality: blurred page is flagged with a reason", () => {
  const r = judge({ width: 2000, height: 2800, ...analysePixels(boxBlur(page, W, H, 4), W, H) });
  assert.ok(r.issues.some((i) => i.code === "blurry"), JSON.stringify(r.metrics));
  assert.match(r.issues[0].message, /blurry/);
});

test("AI-09 quality: dark page is flagged too_dark (not blurry)", () => {
  const dark = image(W, H, (x, y) => ((y % 12 < 3 && x % 9 < 6) ? 5 : 40));
  const r = judge({ width: 2000, height: 2800, ...analysePixels(dark, W, H) });
  assert.ok(r.issues.some((i) => i.code === "too_dark"));
  assert.ok(!r.issues.some((i) => i.code === "blurry"));
});

test("AI-09 quality: low resolution flagged", () => {
  const r = judge({ width: 640, height: 480, ...analysePixels(page, W, H) });
  assert.ok(r.issues.some((i) => i.code === "low_resolution"));
});

test("AI-09 quality: blank page flagged low contrast", () => {
  const blank = image(W, H, () => 200);
  const r = judge({ width: 2000, height: 2800, ...analysePixels(blank, W, H) });
  assert.ok(r.issues.some((i) => i.code === "low_contrast"));
});

test("api: lists accept bare arrays or wrapped lists", () => {
  assert.deepEqual(asList([1, 2]), [1, 2]);
  assert.deepEqual(asList({ items: [3] }), [3]);
  assert.deepEqual(asList({ suggestions: [4] }), [4]);
  assert.deepEqual(asList(null), []);
});

test("api: error detail shapes (string, validation list, blocked reasons)", () => {
  assert.equal(new ApiError(403, "self-approval blocked (four-eyes)").message, "self-approval blocked (four-eyes)");
  assert.equal(new ApiError(422, [{ loc: ["body"], msg: "field required" }]).message, "field required");
  const e = new ApiError(409, { reasons: ["2 critical fields unresolved", "1 open exception"] });
  assert.deepEqual(e.reasons, ["2 critical fields unresolved", "1 open exception"]);
  assert.match(e.message, /critical fields/);
});

test("F-056 theme: firm colour applied, invalid values ignored, readable text colour", () => {
  const t = themeFrom("Acme & Co", { primary_color: "#FFD700", logo_url: "https://cdn.example/logo.png" });
  assert.equal(t.primary, "#FFD700");
  assert.equal(t.onPrimary, "#14202B");
  assert.equal(t.firmName, "Acme & Co");
  const bad = themeFrom("X", { primary_color: "red;background:url(x)", logo_url: "http://insecure" });
  assert.equal(bad.primary, DEFAULT_THEME.primary);
  assert.equal(bad.logoUrl, null);
  assert.equal(onColor("#1F4E79"), "#FFFFFF");
});
