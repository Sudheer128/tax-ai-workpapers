# @taxai/shared-ts

Typed models for API contract v1 (`docs/API_CONTRACT.md`), a fetch-based API client and money helpers,
shared by `apps/web` and `apps/mobile`. Ships TypeScript source (consumers transpile it; Next.js uses
`transpilePackages`, Expo/Metro transpiles TS natively).

```ts
import { createApiClient, formatINR } from "@taxai/shared-ts";

// Web: session cookie (credentials: "include")
const api = createApiClient({ baseUrl: "http://localhost:8000", auth: "cookie" });
// Mobile: bearer token
const api2 = createApiClient({ baseUrl, auth: "bearer", getToken: () => SecureStore.getItemAsync("token") });

formatINR(12345678); // "₹1,23,456.78"
```

- Errors are thrown as `ApiError` (`status`, `detail`, `reasons[]` for 409 export blocks, `needsMfa` for 401 "mfa required").
- `onError` is called for every failed request (global 401/402/403 handling).
- `documents.upload()` uploads one file with progress (XHR; works in browsers and React Native).
- Money is integer paise; helpers (`formatINR`, `formatINRShort`, `parseINR`, `sumPaise`, `diffPaise`) use BigInt, never floats.

`npm test` runs the money tests (Node >= 23 strips types natively); `npm run typecheck` runs `tsc --noEmit`.
