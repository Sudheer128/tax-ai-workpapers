import { execFileSync } from "node:child_process";
import { mkdirSync, rmSync } from "node:fs";
import path from "node:path";
import { findPython } from "../playwright.config";

/** Synthetic documents for the workflow test: `python -m taxai.synthetic --pack demo --out e2e/.synthetic`. */
export const SYNTH_DIR = path.join(__dirname, ".synthetic");

export default function globalSetup() {
  rmSync(SYNTH_DIR, { recursive: true, force: true });
  mkdirSync(SYNTH_DIR, { recursive: true });
  execFileSync(findPython(), [path.join(__dirname, "support", "e2e_api.py"), "synth", "--out", SYNTH_DIR], { stdio: "inherit", timeout: 120_000 });
}
