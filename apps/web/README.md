# Web app (Next.js App Router + TypeScript + Tailwind v4)

Public site (3-step trial, free tools, comparison, shared summaries, referrals), auth with TOTP MFA, and the
role-aware workspace. Every screen calls the real API through `@taxai/shared-ts`, whose types are generated from the backend's OpenAPI (`docs/openapi.json`) plus hand-written response shapes checked against a live API; there is no mock data.

## Run

```bash
# 1. API (from services/api) — see docs/CONVENTIONS.md
#    CORS allows TAXAI_WEB_ORIGIN (default http://localhost:3000)
# 2. Web
cd apps/web
npm install
NEXT_PUBLIC_API_URL=http://localhost:8000 npm run dev   # http://localhost:3000
```

| Script | |
|---|---|
| `npm run dev` | dev server on :3000 |
| `npm run build` / `npm start` | production build / serve |
| `npm run typecheck` | `tsc --noEmit` |
| `npm run e2e` | Playwright E2E against the real API on a throwaway database (see `e2e/README.md`) |

`NEXT_PUBLIC_API_URL` (default `http://localhost:8000`) is inlined at build time; rebuild after changing it.

## How it talks to the API
- Cookie auth (`taxai_session`, `credentials: "include"`). The anonymous demo (`POST /demo/start`) returns a token that is
  kept in `sessionStorage` and sent as a bearer header.
- Global handling: 401 → `/login` (or `/mfa` when the detail is "mfa required"); 402 → credits banner + link to billing;
  403 → inline "no permission"; 409 → blocked reasons listed (export gate).
- Downloads and page images are fetched with the session and saved/displayed as blobs.

## Layout
- `src/app/` — routes. Public: `/`, `/sample-workbook`, `/tools/*`, `/compare`, `/share/[token]`, `/r/[code]`,
  `/signup`, `/login`, `/mfa`, `/accept-invite`. App: `/app/**` (dashboard, clients, engagements + workspace tabs,
  tasks, research, outbox, portal, settings/*).
- `src/components/evidence.tsx` — evidence viewer; `<Amount>` makes every figure open its source (page + bbox).
- `src/components/uploader.tsx` — multi-file/folder upload with per-file progress, errors and retry.
- `src/components/ui.tsx` — design system (buttons, chips, AI-draft label, Draft/Approved banner, error box).
