// Live smoke test of the mobile API client against a running backend (core endpoints only).
// Usage: API_URL=http://localhost:8000 node --no-warnings tests/api-smoke.mjs
// Uses bearer tokens only (no cookies), exactly like the app. Needs a TOTP helper: it computes codes
// with RFC 6238 in-process, so no extra dependency is needed.
import assert from "node:assert/strict";
import { createHmac, randomBytes } from "node:crypto";
import { createApi, createHttp, ApiError } from "../src/api/client.ts";

const BASE = (process.env.API_URL || "http://localhost:8000").replace(/\/+$/, "") + "/v1";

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
const api = createApi(createHttp({ baseUrl: BASE, getToken: () => token, onUnauthorized: (d) => unauthorized.push(d) }));

const email = `mobile-smoke-${randomBytes(4).toString("hex")}@synthetic-smoke.in`;
const password = "Synthetic-Passw0rd!";
// Signup is web-only in the app; use the raw client here to create a synthetic firm.
const signup = await api.http.json("POST", "/auth/signup", { body: { firm_name: "Mobile Smoke & Co", name: "Smoke Tester", email, password } });
assert.equal(signup.mfa_enroll_required, true);
await new Promise((r) => setTimeout(r, 500)); // backend commits after responding (see README)

const login = await api.auth.login(email, password);
token = login.token;
assert.equal(login.mfa_enroll_required, true, "firm requires MFA enrolment");
// Before MFA, protected endpoints must return 401 "mfa required" (the app routes this to the MFA screen).
await assert.rejects(api.auth.me(), (e) => e instanceof ApiError && e.status === 401);
assert.equal(unauthorized.at(-1), "mfa required");

const setup = await api.auth.mfaSetup();
assert.ok(setup.secret && setup.otpauth_uri.startsWith("otpauth://"));
await api.auth.mfaEnable(totp(setup.secret));
const me = await api.auth.me();
assert.equal(me.role, "firm_admin");
assert.ok("theme" in me.firm, "me.firm.theme present (F-056)");

// Fresh login must use mfa/verify now.
const login2 = await api.auth.login(email, password);
assert.equal(login2.mfa_required, true);
token = login2.token;
await api.auth.mfaVerify(totp(setup.secret));

const client = await api.http.json("POST", "/clients", { body: { name: "Synthetic Client", client_type: "individual" } });
const eng = await api.http.json("POST", "/engagements", { body: { client_id: client.id, name: "ITR FY 2025-26", financial_year: "2025-26" } });
const list = await api.engagements.list();
assert.ok(list.some((e) => e.id === eng.id));
const got = await api.engagements.get(eng.id);
assert.equal(got.tax_law, "ITA1961");

// Multipart upload with source=mobile (what the app's XHR uploader sends).
const form = new FormData();
form.append("files", new Blob(["date,description,amount\n2025-04-01,Synthetic,100.00\n"], { type: "text/csv" }), "synthetic.csv");
form.append("source", "mobile");
form.append("language_hint", "hi");
const up = await api.http.json("POST", `/engagements/${eng.id}/documents`, { body: form });
assert.equal(up.results.length, 1);
assert.equal(up.results[0].ok, true, JSON.stringify(up.results[0]));
assert.equal(up.results[0].document.source, "mobile");
const docs = await api.documents.list(eng.id);
assert.equal(docs.length, 1);

// Remote logout: after the session is revoked, the next call is a 401 that is not "mfa required".
await api.auth.logout();
await assert.rejects(api.engagements.list(), (e) => e instanceof ApiError && e.status === 401);
assert.notEqual(unauthorized.at(-1), "mfa required");

console.log("api-smoke: OK", { engagement: eng.id, docStatus: docs[0].status });
