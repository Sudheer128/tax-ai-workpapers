/**
 * Mobile API client: a thin wrapper over the shared client in packages/shared-ts
 * (`createApiClient({ auth: "bearer" })`). Bearer token only, no cookies (`credentials: "omit"`).
 * Mobile-specific additions:
 *  - global 401 handling (`onUnauthorized`: "mfa required" vs a revoked/expired session),
 *  - one retry of a 401 right after login (see retryFetch.ts),
 *  - `authHeaders()` for the native file downloader (expo-file-system), which cannot use fetch.
 */
import { ApiError, createApiClient, type TaxAiApi } from "@taxai/shared-ts";
import { createRetryingFetch } from "./retryFetch";

export { ApiError };

export interface MobileApiOptions {
  /** Server origin without /v1, e.g. "http://10.0.2.2:8000". */
  baseUrl: string;
  /** Session token (kept in expo-secure-store). */
  getToken: () => string | null | Promise<string | null>;
  /** Any 401 from the API. `err.needsMfa` tells "mfa required" from an ended session. */
  onUnauthorized?: (err: ApiError) => void;
}

export type Api = TaxAiApi & {
  baseUrl: string;
  /** Authorization header for requests made outside the shared client (native downloads). */
  authHeaders(): Promise<Record<string, string>>;
  notifyUnauthorized(err: ApiError): void;
};

export function createMobileApi(o: MobileApiOptions): Api {
  const notifyUnauthorized = (err: ApiError) => o.onUnauthorized?.(err);
  const api = createApiClient({
    baseUrl: o.baseUrl,
    auth: "bearer",
    getToken: o.getToken,
    onError: (err) => {
      if (err.status === 401) notifyUnauthorized(err);
    },
    fetchImpl: createRetryingFetch(),
  });
  return {
    ...api,
    baseUrl: o.baseUrl.replace(/\/+$/, ""),
    async authHeaders(): Promise<Record<string, string>> {
      const t = await o.getToken();
      const h: Record<string, string> = {};
      if (t) h.Authorization = `Bearer ${t}`;
      return h;
    },
    notifyUnauthorized,
  };
}
