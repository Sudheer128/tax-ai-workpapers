# TaxAI Workpapers

India-first platform that turns tax source documents into **evidenced, reviewer-ready workpapers**:
**Upload → Analyze → Export.** Every number links to its source page; money math is deterministic;
AI suggests and explains, and qualified people approve.

- Product plan: [docs/BUILD_PLAN.md](docs/BUILD_PLAN.md) · API: [docs/API_CONTRACT.md](docs/API_CONTRACT.md)
- Engineering rules: [docs/CONVENTIONS.md](docs/CONVENTIONS.md) · Decisions: [docs/DECISIONS.md](docs/DECISIONS.md)
- Open items for go-live: [docs/OPEN_ITEMS.md](docs/OPEN_ITEMS.md)

## Layout
| Path | What |
|---|---|
| `services/api` | Python backend (`taxai` package): API, workers, pipeline, recon, workpapers, AI gateway |
| `apps/web` | Next.js web app (staff, client portal, public trial and tools) |
| `apps/mobile` | Expo React Native app (iOS + Android) |
| `packages/shared-ts` | Shared TypeScript types and API client |
| `packages/rulepacks`, `packages/templates` | Versioned tax rule packs and workpaper templates |
| `infra` | Docker Compose for Postgres, Redis, ClamAV |

## Run locally
```bash
python -m venv .venv && .venv/Scripts/python -m pip install -r services/api/requirements.txt
cp .env.example services/api/.env        # fill values
bash scripts/dev.sh                      # services + schema + API :8000 + worker + web :3000
```
Tests: `cd services/api && ../../.venv/Scripts/python -m pytest -q -p no:warnings`
