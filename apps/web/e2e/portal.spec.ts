import path from "node:path";
import { expect, test } from "@playwright/test";
import { SYNTH_DIR } from "./global-setup";
import { Api, acceptInvite, uniq } from "./helpers";
import { API_URL, WEB_URL } from "../playwright.config";

/** (c) Client portal: a client-role user sees only their own engagement and requests. */
test("client portal shows only the client's own engagement", async ({ page }) => {
  const { api } = await Api.signup(`Portal Firm ${uniq()}`);
  const mine = await api.post("/v1/clients", { name: `Kavya Sharma ${uniq()}`, pan: "BCDPS2345L" });
  const other = await api.post("/v1/clients", { name: `Other Client ${uniq()}`, pan: "CDEPT3456M" });
  const engMine = await api.post("/v1/engagements", { client_id: mine.id, name: "Kavya ITR FY 2025-26", financial_year: "2025-26" });
  const engOther = await api.post("/v1/engagements", { client_id: other.id, name: "Other ITR FY 2025-26", financial_year: "2025-26" });
  const checklist = await api.get(`/v1/engagements/${engMine.id}/checklist`);
  const ledgerItem = checklist.find((i: { code: string }) => i.code !== "form16") ?? checklist[0];
  await api.post("/v1/portal/requests", { engagement_id: engMine.id, title: "Please upload your bank ledger", checklist_item_ids: [ledgerItem.id], notify_client: false });
  await api.post("/v1/portal/requests", { engagement_id: engOther.id, title: "Request for the other client", checklist_item_ids: [(await api.get(`/v1/engagements/${engOther.id}/checklist`))[0].id], notify_client: false });
  const inv = await api.post("/v1/auth/invitations", { email: `client-${uniq()}@example.com`, role: "client", client_id: mine.id });

  await acceptInvite(page, `${WEB_URL}/accept-invite?token=${encodeURIComponent(inv.token)}`, "Kavya Sharma");
  await page.waitForURL(/\/app\/portal$/);
  await expect(page.getByRole("heading", { name: "Welcome, Kavya" })).toBeVisible();

  const engs = page.getByTestId("portal-engagements");
  await expect(engs).toContainText("Kavya ITR FY 2025-26");
  await expect(engs).not.toContainText("Other ITR");
  await expect(page.getByText("Please upload your bank ledger")).toBeVisible();
  await expect(page.getByText("Request for the other client")).toHaveCount(0);
  // Staff navigation is not offered.
  await expect(page.getByRole("link", { name: "Clients" })).toHaveCount(0);

  // The client uploads into their request.
  await page.getByLabel("Choose files to upload").setInputFiles(path.join(SYNTH_DIR, "Books_bank_ledger_FY2025-26.csv"));
  await expect(page.getByText("You’ve uploaded")).toBeVisible({ timeout: 60_000 });
  await expect(page.getByText("Books_bank_ledger_FY2025-26.csv").first()).toBeVisible();

  // Another client's engagement is not reachable: the app sends a client back to the portal…
  await page.goto(`/app/engagements/${engOther.id}`);
  await page.waitForURL(/\/app\/portal$/);
  // …and the API itself refuses it for this session.
  const status = await page.evaluate(async ([api, id]) => (await fetch(`${api}/v1/engagements/${id}`, { credentials: "include" })).status,
    [API_URL, engOther.id]);
  expect(status).toBe(404);
});
