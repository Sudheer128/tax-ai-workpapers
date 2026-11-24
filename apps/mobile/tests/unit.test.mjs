// Pure-logic unit tests. Run with: npm test  (Node >= 22.6 strips TypeScript types natively.)
// The shared package's index re-exports without file extensions (fine for Metro/TS, not for Node's
// type stripping), so the shared modules are imported by file here.
import { test } from "node:test";
import assert from "node:assert/strict";
import { formatINR, groupIndian } from "@taxai/shared-ts/src/money.ts";
import { ApiError } from "@taxai/shared-ts/src/client.ts";
import { formatDate, isOverdue } from "../src/lib/format.ts";
import { base64ToBytes } from "../src/lib/base64.ts";
import { analysePixels, judge } from "../src/lib/qualityCore.ts";
import { createRetryingFetch } from "../src/api/retryFetch.ts";
import { onColor, themeFrom, DEFAULT_THEME } from "../src/theme/themeCore.ts";

test("money (shared formatINR): Indian grouping from integer paise", () => {
  assert.equal(formatINR(12345678), "₹1,23,456.78");
  assert.equal(formatINR(100), "₹1.00");
  assert.equal(formatINR(5), "₹0.05");
  assert.equal(formatINR(-1234567890), "-₹1,23,45,678.90");
  assert.equal(formatINR(null), "—");
  assert.equal(groupIndian("1000000000"), "1,00,00,00,000");
  assert.equal(formatINR(99999, { symbol: false }), "999.99");
});

test("dates: ISO date shown as d Mon yyyy", () => {
  assert.equal(formatDate("2026-03-31"), "31 Mar 2026");
  assert.equal(formatDate("2026-11-24T05:23:24.621198+00:00"), "24 Nov 2026");
  assert.equal(formatDate(null), "—");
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

test("api: real error shapes (four-eyes 403, 409 export block, 422 list, mfa 401)", () => {
  const fe = new ApiError(403, "four-eyes is enabled: the preparer cannot approve their own workpaper");
  assert.match(fe.message, /four-eyes/);
  assert.equal(fe.isForbidden, true);
  // 409 body is {detail, reasons: [...]}: the client passes detail and the whole body.
  const body = { detail: "export blocked", reasons: ["2 critical fields unresolved", "1 open exception"] };
  const blocked = new ApiError(409, body.detail, body);
  assert.equal(blocked.message, "export blocked");
  assert.deepEqual(blocked.reasons, ["2 critical fields unresolved", "1 open exception"]);
  assert.equal(new ApiError(422, [{ loc: ["body", "reason"], msg: "field required" }]).message, "reason: field required");
  assert.equal(new ApiError(401, "mfa required").needsMfa, true);
  assert.equal(new ApiError(401, "session expired").needsMfa, false);
});

function fakeFetch(statuses) {
  const calls = [];
  const fn = async (url, init) => {
    calls.push(init);
    return new Response(null, { status: statuses[Math.min(calls.length - 1, statuses.length - 1)] });
  };
  return { fn, calls };
}

test("api: one retry of an authenticated 401 (login race), never for uploads or anonymous calls", async () => {
  const a = fakeFetch([401, 200]);
  const res = await createRetryingFetch(a.fn, 1)("/x", { headers: { Authorization: "Bearer t" } });
  assert.equal(res.status, 200);
  assert.equal(a.calls.length, 2);

  const b = fakeFetch([401, 401]);
  assert.equal((await createRetryingFetch(b.fn, 1)("/x", { headers: { Authorization: "Bearer t" } })).status, 401);
  assert.equal(b.calls.length, 2);

  const c = fakeFetch([401]);
  await createRetryingFetch(c.fn, 1)("/x", { headers: { Authorization: "Bearer t" }, body: new FormData() });
  assert.equal(c.calls.length, 1);

  const d = fakeFetch([401]);
  await createRetryingFetch(d.fn, 1)("/auth/login", { headers: { Accept: "application/json" } });
  assert.equal(d.calls.length, 1);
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
