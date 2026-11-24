import { execFileSync } from "node:child_process";
import path from "node:path";
import { findPython } from "../playwright.config";

/** Drops the throwaway taxai_e2e_* database(s) even if the API process is killed rather than stopped. */
export default function globalTeardown() {
  try {
    execFileSync(findPython(), [path.join(__dirname, "support", "e2e_api.py"), "cleanup"], { stdio: "inherit", timeout: 60_000 });
  } catch (e) {
    console.warn("[e2e] database cleanup failed:", (e as Error).message);
  }
}
