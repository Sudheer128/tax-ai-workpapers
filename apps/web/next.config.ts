import type { NextConfig } from "next";
import path from "node:path";

const nextConfig: NextConfig = {
  reactStrictMode: true,
  transpilePackages: ["@taxai/shared-ts"],
  outputFileTracingRoot: path.join(__dirname, "../.."),
  poweredByHeader: false,
  // Hosted demo (e.g. Vercel + Render): the browser only talks to the web origin, which forwards /v1 to the API,
  // so the session cookie stays first-party. Build with NEXT_PUBLIC_API_URL=same-origin and API_PROXY_TARGET=<api origin>.
  async rewrites() {
    const target = process.env.API_PROXY_TARGET?.replace(/\/+$/, "");
    return target ? [{ source: "/v1/:path*", destination: `${target}/v1/:path*` }] : [];
  },
  async headers() {
    return [
      {
        source: "/:path*",
        headers: [
          { key: "X-Content-Type-Options", value: "nosniff" },
          { key: "Referrer-Policy", value: "strict-origin-when-cross-origin" },
          { key: "X-Frame-Options", value: "DENY" },
        ],
      },
      // Shared summaries must never be indexed (F-060, G-06 guardrail).
      { source: "/share/:token*", headers: [{ key: "X-Robots-Tag", value: "noindex, nofollow" }] },
    ];
  },
};

export default nextConfig;
