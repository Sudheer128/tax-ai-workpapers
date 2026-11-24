// Live smoke test of the shared API client in bearer mode (what the app uses) against a running backend.
// Usage: API_URL=http://localhost:8000 node --no-warnings tests/api-smoke.mjs
// Uses bearer tokens only (no cookies), exactly like the app. TOTP codes are computed in-process
// (RFC 6238), so no extra dependency is needed. Creates a synthetic firm.
import assert from "node:assert/strict";
import { createHmac, randomBytes } from "node:crypto";
// Imported by file: the package index re-exports without extensions (Metro/TS only).
import { createApiClient, ApiError } from "@taxai/shared-ts/src/client.ts";
import { createRetryingFetch } from "../src/api/retryFetch.ts";

const BASE = (process.env.API_URL || "http://localhost:8000").replace(/\/+$/, "");

function base32Decode(s) {
  const A = "ABCDEFGHIJKLMNOPQRSTUVWXYZ234567";
  let bits = "";
  for (const c of s.replace(/=+$/, "").toUpperCase()) bits += A.indexOf(c).toString(2).padStart(5, "0");
  const out = [];
  for (let i = 0; i + 8 <= bits.length; i += 8) out.push(parseInt(bits.slice(i, i + 8), 2));
  return Buffer.from(out);
}
function totp(secret, t = Date.now()) {
  const ctr = Buffer.alloc(8);
  ctr.writeBigUInt64BE(BigInt(Math.floor(t / 1000 / 30)));
  const h = createHmac("sha1", base32Decode(secret)).update(ctr).digest();
  const o = h[h.length - 1] & 15;
  return String((h.readUInt32BE(o) & 0x7fffffff) % 1_000_000).padStart(6, "0");
}

let token = null;
const unauthorized = [];
const api = createApiClient({
  baseUrl: BASE,
  auth: "bearer",
  getToken: () => token,
  onError: (e) => e.status === 401 && unauthorized.push(e),
  fetchImpl: createRetryingFetch(),
});

const email = `mobile-smoke-${randomBytes(4).toString("hex")}@synthetic-smoke.in`;
const password = "Synthetic-Passw0rd!";
const signup = await api.auth.signup({ firm_name: "Mobile Smoke & Co", name: "Smoke Tester", email, password });
assert.equal(signup.mfa_enroll_required, true);

const login = await api.auth.login({ email, password });
token = login.token;
assert.equal(login.mfa_enroll_required, true, "firm requires MFA enrolment");
// Before MFA, protected endpoints return 401 "mfa required" (the app routes this to the MFA screen).
await assert.rejects(api.auth.me(), (e) => e instanceof ApiError && e.status === 401);
assert.equal(unauthorized.at(-1).needsMfa, true);

const setup = await api.auth.mfaSetup();
assert.ok(setup.secret && setup.otpauth_uri.startsWith("otpauth://"));
await api.auth.mfaEnable(totp(setup.secret));
const me = await api.auth.me();
assert.equal(me.role, "firm_admin");
assert.ok("theme" in me.firm, "me.firm.theme present (F-056)");
assert.ok(Array.isArray(me.firms));

// Fresh login must use mfa/verify now.
const login2 = await api.auth.login({ email, password });
assert.equal(login2.mfa_required, true);
token = login2.token;
await api.auth.mfaVerify(totp(setup.secret));

const client = await api.clients.create({ name: "Synthetic Client", client_type: "individual" });
const eng = await api.engagements.create({ client_id: client.id, name: "ITR FY 2025-26", financial_year: "2025-26" });
const list = await api.engagements.list();
assert.ok(list.some((e) => e.id === eng.id));
assert.equal((await api.engagements.get(eng.id)).tax_law, "ITA1961");

// Multipart upload with source=mobile (XHR is unavailable in Node, so the shared client falls back to fetch).
const csv = new Blob(["date,description,amount\n2025-04-01,Synthetic,100.00\n"], { type: "text/csv" });
const up = await api.documents.upload(eng.id, csv, "synthetic.csv", { source: "mobile" });
assert.equal(up.results.length, 1);
assert.equal(up.results[0].ok, true, JSON.stringify(up.results[0]));
assert.equal(up.results[0].document.source, "mobile");
const docs = await api.documents.list(eng.id);
assert.equal(docs.length, 1);

const dispositions = await api.recon.dispositions();
assert.ok(dispositions.some((d) => d.code === "manual_match"));

// Remote logout: after the session is revoked, the next call is a 401 that is not "mfa required".
await api.auth.logout();
await assert.rejects(api.engagements.list(), (e) => e instanceof ApiError && e.status === 401);
assert.equal(unauthorized.at(-1).needsMfa, false);

console.log("api-smoke: OK", { engagement: eng.id, docStatus: docs[0].status });
