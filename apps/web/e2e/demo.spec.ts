import { readFileSync } from "node:fs";
import { expect, test } from "@playwright/test";

/** (a) T-010: anonymous 3-step demo from the landing page through to downloading the workpaper. */
test("anonymous demo: upload -> analyze -> download the evidenced workpaper", async ({ page }) => {
  await page.goto("/");
  await expect(page.getByRole("heading", { name: /Upload → Analyze → Export/ })).toBeVisible();
  const trial = page.getByTestId("demo-trial");
  await trial.getByRole("button", { name: "Run the free sample — no signup" }).click();

  // Steps 1 and 2 complete on the real pipeline (classification, parsers, reconciliations).
  await expect(trial.getByTestId("demo-step-upload")).toHaveAttribute("data-done", "true", { timeout: 180_000 });
  await expect(trial.getByTestId("demo-step-analyze")).toHaveAttribute("data-done", "true", { timeout: 180_000 });
  await expect(trial.getByTestId("demo-step-analyze")).toContainText(/\d+ matched · \d+ exceptions/);
  await expect(trial.getByTestId("demo-step-export")).toHaveAttribute("data-done", "true");
  await expect(trial.getByTestId("demo-step-export")).toContainText("DRAFT");

  // Step 3: the download is a real xlsx workpaper.
  const [download] = await Promise.all([
    page.waitForEvent("download"),
    trial.getByRole("button", { name: "Download Excel workpaper" }).click(),
  ]);
  expect(download.suggestedFilename()).toMatch(/\.xlsx$/);
  const bytes = readFileSync(await download.path());
  expect(bytes.subarray(0, 2).toString()).toBe("PK"); // xlsx = zip container
  expect(bytes.length).toBeGreaterThan(5_000);

  // The demo workspace opens with the synthetic banner.
  await trial.getByRole("link", { name: /Explore the evidence in the workspace/ }).click();
  await expect(page.getByText("Demo workspace with synthetic data.")).toBeVisible();
  await expect(page.getByRole("heading", { name: /Evidence completeness/ }).or(page.getByText("Evidence completeness (F-025)"))).toBeVisible();
});
