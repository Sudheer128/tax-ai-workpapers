// npm run e2e: production build pointed at the E2E API, then Playwright (which starts the API + `next start`).
// Extra args are passed to `playwright test`, e.g. `npm run e2e -- demo.spec.ts`. Set E2E_SKIP_BUILD=1 to reuse a build.
import { spawnSync } from "node:child_process";

const apiPort = process.env.E2E_API_PORT ?? "8766";
const env = { ...process.env, NEXT_PUBLIC_API_URL: `http://localhost:${apiPort}` };
const run = (args) => {
  const r = spawnSync("npx", args, { stdio: "inherit", env, shell: process.platform === "win32" });
  if (r.status !== 0) process.exit(r.status ?? 1);
};
if (!process.env.E2E_SKIP_BUILD) run(["next", "build"]);
run(["playwright", "test", ...process.argv.slice(2)]);
