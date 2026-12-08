import path from "node:path";
import { expect, test, type Locator, type Page } from "@playwright/test";
import { SYNTH_DIR } from "./global-setup";
import { acceptInvite, inviteMember, signupFirm, uniq } from "./helpers";

const BANK = path.join(SYNTH_DIR, "KSB_current_statement_FY2025-26.pdf");
const LEDGER = path.join(SYNTH_DIR, "Books_bank_ledger_FY2025-26.csv");

/**
 * (b) Preparer → reviewer workflow on real documents:
 * signup + MFA → client + engagement → upload bank statement + ledger → documents ready → bank_vs_books →
 * open an exception → evidence image with highlight → resolve with a reason → workpaper → submit →
 * self-approval blocked (four-eyes) → a second reviewer user approves.
 */
test("preparer to reviewer: evidence, resolution and four-eyes approval", async ({ page, browser }) => {
  const firm = `Iyer & Rao ${uniq()}`;
  await signupFirm(page, firm, "Asha Iyer");

  // Client + engagement
  const clientName = `Meera Textiles ${uniq()}`;
  await page.goto("/app/clients?new=1");
  await page.getByLabel("Client name").fill(clientName);
  await page.getByLabel("PAN (optional)").fill("ABCPM1234K");
  await page.getByRole("button", { name: "Add client" }).click();
  await expect(page.getByRole("link", { name: clientName })).toBeVisible();

  await page.goto("/app/engagements?new=1");
  await page.getByLabel("Client").selectOption({ label: clientName });
  await page.getByLabel("Financial year / tax year").selectOption("2025-26");
  await page.getByLabel("Name (optional)").fill("Bank tie-out FY 2025-26");
  await page.getByRole("button", { name: "Create engagement" }).click();
  await page.waitForURL(/\/app\/engagements\/[0-9a-f-]{36}$/);
  const base = new URL(page.url()).pathname;
  await expect(page.getByRole("heading", { name: "Bank tie-out FY 2025-26" })).toBeVisible();

  // Upload the synthetic bank statement + ledger; both become ready.
  await page.goto(`${base}/documents`);
  // Trust gate: confirm the client's data consent once before the first upload.
  await page.getByRole("checkbox", { name: /authorised by this client/ }).check();
  await page.getByRole("button", { name: "Confirm and enable upload" }).click();
  await expect(page.getByRole("region", { name: "Client data consent" })).toHaveCount(0);
  await page.getByLabel("Choose files to upload").setInputFiles([BANK, LEDGER]);
  await expect(page.getByText("2 uploaded · 0 failed · 0 in progress")).toBeVisible({ timeout: 120_000 });
  const rows = page.getByRole("table", { name: "Documents" }).locator("tbody > tr");
  await expect(rows).toHaveCount(2);
  await expect(rows.filter({ hasText: "ready" })).toHaveCount(2, { timeout: 180_000 });

  // Reconcile bank vs books.
  await page.goto(`${base}/reconciliations`);
  const card = page.locator("div.rounded-md", { has: page.getByText("Bank vs books", { exact: true }) });
  await card.getByRole("button", { name: "Run" }).click();
  await expect(card.getByText(/\d+ matched/)).toBeVisible({ timeout: 120_000 });
  await expect(card.getByText(/\d+ open of \d+ exceptions/)).toBeVisible();

  // Open an exception whose bank-side row is on a PDF page, then its evidence.
  await page.goto(`${base}/exceptions`);
  const detail = page.getByTestId("exception-detail");
  const bankSide = await findExceptionWithBankPage(page, detail);
  await bankSide.getByTitle("Open source evidence").first().click();
  const dialog = page.getByRole("dialog");
  await expect(dialog.getByTestId("evidence-page-image")).toBeVisible();
  await expect(dialog.getByTestId("evidence-highlight")).toBeVisible();
  const img = dialog.getByTestId("evidence-page-image");
  expect(await img.evaluate((el: HTMLImageElement) => el.complete && el.naturalWidth > 0)).toBe(true);
  await expect(dialog.getByTestId("evidence-document")).toContainText("bank-statement");
  await dialog.getByRole("button", { name: "Close dialog" }).click();

  // Resolve with a recorded reason.
  const resolve = detail.getByRole("form", { name: "Resolve exception" });
  await resolve.getByLabel("Disposition").selectOption("timing_difference");
  await resolve.getByLabel(/Reason/).fill("Cheque cleared in the next statement period (verified).");
  await resolve.getByRole("button", { name: "Resolve" }).click();
  const outcome = detail.getByTestId("exception-outcome");
  await expect(outcome).toContainText("Resolved");
  await expect(outcome).toContainText("Timing difference");
  await expect(outcome).toContainText("Cheque cleared in the next statement period");

  // Generate the bank tie-out workpaper and submit it.
  await page.goto(`${base}/workpapers`);
  await page.getByLabel("Template").selectOption("bank_tieout");
  await page.getByRole("button", { name: "Generate Excel + PDF binder" }).click();
  const wp = page.getByTestId("workpaper-card").first();
  await expect(wp).toHaveAttribute("data-status", "prepared", { timeout: 120_000 });
  await expect(wp.getByText("Draft — not approved")).toBeVisible();
  await wp.getByRole("button", { name: "Submit for review" }).click();
  await expect(wp).toHaveAttribute("data-status", "in_review");

  // Four-eyes: the preparer's own approval is refused by the server, with the reason shown.
  await wp.getByRole("button", { name: "Approve" }).click();
  await expect(wp.getByRole("alert")).toContainText("four-eyes is enabled: the preparer cannot approve their own");
  await expect(wp).toHaveAttribute("data-status", "in_review");

  // A second user (reviewer) approves.
  const link = await inviteMember(page, "Reviewer");
  const ctx2 = await browser.newContext();
  const reviewer = await ctx2.newPage();
  await acceptInvite(reviewer, link, "Vikram Reviewer");
  await reviewer.goto(`${base}/workpapers`);
  const rwp = reviewer.getByTestId("workpaper-card").first();
  await expect(rwp).toHaveAttribute("data-status", "in_review");
  await rwp.getByRole("button", { name: "Approve" }).click();
  await expect(rwp).toHaveAttribute("data-status", "approved");
  await expect(rwp.getByRole("status").filter({ hasText: "Approved" })).toContainText("by Vikram Reviewer");
  await ctx2.close();

  // The preparer sees the approval too.
  await page.goto(`${base}/workpapers`);
  await expect(page.getByTestId("workpaper-card").first()).toHaveAttribute("data-status", "approved");
});

async function findExceptionWithBankPage(page: Page, detail: Locator): Promise<Locator> {
  const items = page.getByTestId("exception-item");
  await expect(items.first()).toBeVisible();
  const n = await items.count();
  for (let i = 0; i < n; i++) {
    await items.nth(i).click();
    const side = detail.getByTestId("exception-txn").filter({ hasText: "· bank" }).filter({ hasText: /· p\.\d+/ });
    if (await side.count()) return side.first();
  }
  throw new Error("no exception with a bank-statement row on a PDF page");
}
