import { expect, test } from "@playwright/test";

/** (d) Public SEO tools: nothing stored, no signup. */
test("bank reconciliation checker runs on the sample", async ({ page }) => {
  await page.goto("/tools/bank-reconciliation");
  await page.getByRole("button", { name: "Use sample data" }).click();
  const res = page.getByTestId("bankrec-result");
  await expect(res).toBeVisible();
  await expect(res.getByText("Result based on synthetic sample data.")).toBeVisible();
  await expect(res.getByText("Matched", { exact: true })).toBeVisible();
  await expect(res.getByRole("heading", { name: "Discrepancies" })).toBeVisible();
  // Real engine output: an amount mismatch on the same reference, with the explanation.
  await expect(res.getByRole("cell", { name: "amount mismatch" }).first()).toBeVisible();
  await expect(res.getByText(/Files are processed in memory/)).toBeVisible();
});

test("tax document checklist for a salaried individual", async ({ page }) => {
  await page.goto("/tools/tax-checklist");
  await page.getByLabel("Engagement type").selectOption("income_tax_salaried");
  await page.getByLabel("Financial year / tax year").selectOption("2025-26");
  await page.getByRole("button", { name: "Show checklist" }).click();
  const res = page.getByTestId("checklist-result");
  await expect(res).toContainText("2025-26");
  await expect(res).toContainText("ITA1961");
  await expect(res.getByText(/Form 16/).first()).toBeVisible();
  const box = res.getByRole("checkbox").first();
  await box.check();
  await expect(box).toBeChecked();
  const [download] = await Promise.all([page.waitForEvent("download"), res.getByRole("button", { name: "Download as CSV" }).click()]);
  expect(download.suggestedFilename()).toBe("document-checklist-income_tax_salaried-2025-26.csv");
});
