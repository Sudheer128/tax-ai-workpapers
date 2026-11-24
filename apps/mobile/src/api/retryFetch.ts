/**
 * fetch wrapper that retries a bearer-authenticated, non-multipart request once after a 401.
 *
 * The API commits the request's DB transaction in a FastAPI yield dependency, so a request fired right
 * after login / MFA verify can briefly see the old session state. A 401 means nothing was executed,
 * so one short retry is safe before the client treats it as a real sign-out. Kept free of React
 * Native imports so it can be unit-tested in Node.
 */
export const AUTH_RACE_RETRY_MS = 400;

export function createRetryingFetch(base: typeof fetch = (...a) => fetch(...a), delayMs = AUTH_RACE_RETRY_MS): typeof fetch {
  return async (input, init) => {
    const res = await base(input, init);
    if (res.status !== 401) return res;
    const h = init?.headers;
    const hasAuth = !!h && !Array.isArray(h) && !(h instanceof Headers) && "Authorization" in (h as Record<string, string>);
    if (!hasAuth || (typeof FormData !== "undefined" && init?.body instanceof FormData)) return res;
    await new Promise((r) => setTimeout(r, delayMs));
    return base(input, init);
  };
}
