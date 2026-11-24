# @taxai/shared-ts

Typed models, a fetch-based API client and money helpers shared by `apps/web` and `apps/mobile`.
Ships TypeScript source (consumers transpile it; Next.js uses `transpilePackages`, Expo/Metro transpiles TS natively).

```ts
import { createApiClient, formatINR } from "@taxai/shared-ts";

// Web: session cookie (credentials: "include")
const api = createApiClient({ baseUrl: "http://localhost:8000", auth: "cookie" });
// Mobile: bearer token
const api2 = createApiClient({ baseUrl, auth: "bearer", getToken: () => SecureStore.getItemAsync("token") });

formatINR(12345678); // "₹1,23,456.78"
```

## Where the types come from
- `src/openapi.ts` is **generated** from the real backend OpenAPI (`docs/openapi.json`) with
  `openapi-typescript` (pinned). Request bodies in `src/models.ts` are aliases of these generated schemas, so a backend
  change to a request model is a type error in the apps.
- The backend returns plain dicts (no FastAPI response models), so **response** types in `src/models.ts` are written by
  hand from the serializers in `services/api/taxai/**` and checked against a live API (and by the web E2E tests).

Regenerate after a backend change:

```bash
# from a running API (see apps/web/e2e/README.md for starting one on a throwaway DB)
curl -s http://127.0.0.1:8000/openapi.json | python -m json.tool > docs/openapi.json
cd packages/shared-ts && npm run gen:api && npm run typecheck
```

## Client behaviour
- Paths and payloads match `docs/openapi.json` (e.g. resolve needs `{disposition, reason}`, field review actions are
  `confirm | correct | reject`, the public bank-rec tool takes multipart `bank` + `ledger` or `?sample=true`).
- Errors are thrown as `ApiError` (`status`, `detail`, `body`, `reasons[]`, `needsMfa`). `reasons` is filled from the
  409 export gate body `{detail, reasons: [...]}`, from template validation errors and from 422 validation lists.
- `onError` is called for every failed request (global 401/402/403 handling).
- `documents.upload()`, `platform.portalUpload()` and `integ.tallyImport()` post multipart forms with progress
  (XHR; works in browsers and React Native, accepts `{uri, name, type}` descriptors).
- Money is integer paise; helpers (`formatINR`, `formatINRShort`, `parseINR`, `sumPaise`, `diffPaise`) use BigInt, never floats.

`npm test` runs the money tests (Node >= 23 strips types natively); `npm run typecheck` runs `tsc --noEmit`.
