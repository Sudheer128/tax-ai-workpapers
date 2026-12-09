import { createHmac, randomBytes } from "node:crypto";
import { expect, type Page } from "@playwright/test";
import { API_URL } from "../playwright.config";

/** RFC 6238 TOTP (SHA-1, 30 s, 6 digits) from a base32 secret, as an authenticator app computes it. */
export function totp(secret: string, at = Date.now()): string {
  const alphabet = "ABCDEFGHIJKLMNOPQRSTUVWXYZ234567";
  const clean = secret.replace(/=+$/, "").replace(/\s+/g, "").toUpperCase();
  let bits = "";
  for (const ch of clean) bits += alphabet.indexOf(ch).toString(2).padStart(5, "0");
  const key = Buffer.from(bits.match(/.{8}/g)!.map((b) => parseInt(b, 2)));
  const counter = Buffer.alloc(8);
  counter.writeBigUInt64BE(BigInt(Math.floor(at / 1000 / 30)));
  const h = createHmac("sha1", key).update(counter).digest();
  const off = h[h.length - 1] & 0xf;
  const code = ((h.readUInt32BE(off) & 0x7fffffff) % 1_000_000).toString();
  return code.padStart(6, "0");
}

export const uniq = () => randomBytes(4).toString("hex");
export const PASSWORD = "correct-horse-battery-1";

/** On /mfa?mode=enroll: read the secret the page displays, compute the code, submit. Returns the secret. */
export async function enrolMfa(page: Page): Promise<string> {
  await expect(page.getByRole("heading", { name: "Set up two-factor authentication" })).toBeVisible();
  await page.getByText("Can’t scan? Enter the key manually").click();
  const secret = (await page.getByTestId("mfa-secret").innerText()).trim();
  expect(secret).toMatch(/^[A-Z2-7]{16,}$/);
  await page.getByLabel("6-digit code").fill(totp(secret));
  await page.getByRole("button", { name: "Turn on 2FA and continue" }).click();
  return secret;
}

/** Sign up a firm through the UI and enrol MFA; lands on the dashboard. */
export async function signupFirm(page: Page, firm: string, name: string) {
  const email = `admin-${uniq()}@example.com`;
  await page.goto("/signup");
  await page.getByLabel("Firm name").fill(firm);
  await page.getByLabel("Your name").fill(name);
  await page.getByLabel("Work email").fill(email);
  await page.getByLabel("Password").fill(PASSWORD);
  await page.getByRole("button", { name: "Create account" }).click();
  await page.waitForURL(/\/mfa/);
  const secret = await enrolMfa(page);
  await page.waitForURL(/\/app$/);
  await expect(page.getByRole("heading", { name: /What do you want to get done/ })).toBeVisible();
  return { email, secret };
}

/** Accept an invitation link in a fresh context, enrol MFA; lands in the app (dashboard or portal). */
export async function acceptInvite(page: Page, link: string, name: string) {
  await page.goto(link);
  await page.getByLabel("Your name").fill(name);
  await page.getByLabel("Password").fill(PASSWORD);
  await page.getByRole("button", { name: "Accept invitation" }).click();
  await page.waitForURL(/\/mfa/);
  await enrolMfa(page);
  await page.waitForURL(/\/app/);
}

/** Invite through Settings → Members and return the invitation link the page shows. */
export async function inviteMember(page: Page, role: "Reviewer" | "Preparer" | "Client", clientName?: string): Promise<string> {
  const email = `${role.toLowerCase()}-${uniq()}@example.com`;
  await page.goto("/app/settings/members");
  const form = page.locator("form").filter({ has: page.getByRole("button", { name: "Send invitation" }) });
  await form.getByLabel("Email").fill(email);
  await form.getByLabel("Role").selectOption({ label: role });
  if (clientName) await form.getByLabel("Client").selectOption({ label: clientName });
  await form.getByRole("button", { name: "Send invitation" }).click();
  const link = await page.locator("li", { hasText: email }).locator("code").innerText();
  expect(link).toContain("/accept-invite?token=");
  return link;
}

/** Minimal bearer-token API client for test setup (the UI under test always uses its own cookie session). */
export class Api {
  constructor(public token: string) {}
  static async signup(firm: string): Promise<{ api: Api; secret: string }> {
    const r = await raw("POST", "/v1/auth/signup", undefined, { firm_name: firm, name: "Setup Admin", email: `setup-${uniq()}@example.com`, password: PASSWORD });
    const api = new Api(r.token);
    const { secret } = await api.post("/v1/auth/mfa/setup");
    await api.post("/v1/auth/mfa/enable", { code: totp(secret) });
    return { api, secret };
  }
  get = (p: string) => raw("GET", p, this.token);
  post = (p: string, body?: unknown) => raw("POST", p, this.token, body ?? {});
}

async function raw(method: string, p: string, token?: string, body?: unknown) {
  const res = await fetch(API_URL + p, {
    method, headers: { "Content-Type": "application/json", ...(token ? { Authorization: `Bearer ${token}` } : {}) },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  const text = await res.text();
  if (!res.ok) throw new Error(`${method} ${p} -> ${res.status}: ${text}`);
  return text ? JSON.parse(text) : null;
}
