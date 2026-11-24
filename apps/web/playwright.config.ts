import { defineConfig, devices } from "@playwright/test";
import { existsSync } from "node:fs";
import path from "node:path";

/**
 * E2E against the REAL API (throwaway Postgres database, offline AI) and the production web build.
 * Run with `npm run e2e` (builds with NEXT_PUBLIC_API_URL pointing at the E2E API first). See e2e/README.md.
 */
export const API_PORT = Number(process.env.E2E_API_PORT ?? 8766);
export const WEB_PORT = Number(process.env.E2E_WEB_PORT ?? 3766);
export const API_URL = `http://localhost:${API_PORT}`;
export const WEB_URL = `http://localhost:${WEB_PORT}`;

/** Python with the API's dependencies: TAXAI_PYTHON, else the nearest .venv above this folder, else `python`. */
export function findPython(): string {
  if (process.env.TAXAI_PYTHON) return process.env.TAXAI_PYTHON;
  let dir = __dirname;
  for (let i = 0; i < 8; i++) {
    for (const rel of [".venv/Scripts/python.exe", ".venv/bin/python"]) {
      const p = path.join(dir, rel);
      if (existsSync(p)) return p;
    }
    dir = path.dirname(dir);
  }
  return "python";
}

export default defineConfig({
  testDir: "./e2e",
  timeout: 240_000,
  expect: { timeout: 30_000 },
  fullyParallel: false,
  workers: 1,
  retries: 0,
  reporter: [["list"], ["html", { open: "never", outputFolder: "e2e/.report" }]],
  outputDir: "e2e/.results",
  globalSetup: "./e2e/global-setup.ts",
  globalTeardown: "./e2e/global-teardown.ts",
  use: {
    baseURL: WEB_URL,
    trace: "retain-on-failure",
    screenshot: "only-on-failure",
    acceptDownloads: true,
    actionTimeout: 30_000,
    navigationTimeout: 60_000,
  },
  projects: [{ name: "chromium", use: { ...devices["Desktop Chrome"] } }],
  webServer: [
    {
      command: `"${findPython()}" e2e/support/e2e_api.py serve --port ${API_PORT} --web-origin ${WEB_URL}`,
      url: `${API_URL}/health`,
      timeout: 180_000,
      reuseExistingServer: false,
      stdout: "pipe",
      stderr: "pipe",
    },
    {
      command: `npx next start -p ${WEB_PORT}`,
      url: WEB_URL,
      timeout: 120_000,
      reuseExistingServer: false,
    },
  ],
});
