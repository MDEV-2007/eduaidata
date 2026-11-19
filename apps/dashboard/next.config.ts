import type { NextConfig } from "next";

// In Docker, nginx routes /api/* straight to the API service. This rewrite serves local
// `next dev` only, so the browser always talks same-origin and cookies stay SameSite=Strict.
const apiInternalUrl = process.env.API_INTERNAL_URL ?? "http://127.0.0.1:8000";

const securityHeaders = [
  { key: "X-Content-Type-Options", value: "nosniff" },
  { key: "X-Frame-Options", value: "DENY" },
  { key: "Referrer-Policy", value: "no-referrer" },
  { key: "Permissions-Policy", value: "camera=(), microphone=(), geolocation=()" },
  {
    // Next.js App Router injects inline bootstrap scripts, hence 'unsafe-inline' for
    // scripts; everything else is same-origin only and framing is forbidden.
    key: "Content-Security-Policy",
    value: [
      "default-src 'self'",
      "script-src 'self' 'unsafe-inline'",
      "style-src 'self' 'unsafe-inline'",
      "img-src 'self' data:",
      "font-src 'self'",
      "connect-src 'self'",
      "frame-ancestors 'none'",
      "base-uri 'self'",
      "form-action 'self'",
      "object-src 'none'",
    ].join("; "),
  },
];

// Desktop build (`npm run build:desktop` or EI_DESKTOP_EXPORT=1): static files served by the Electron app's loopback
// server, which proxies /api and sets the security headers (docs/DESKTOP_ARCHITECTURE.md §3.6).
// Dynamic [id] pages are named page.web.tsx so only the web build sees them; the desktop
// build uses the query-string variants (…/view?id=).
const desktop =
  process.env.EI_DESKTOP_EXPORT === "1" || process.env.npm_lifecycle_event === "build:desktop";

const webOnly: Partial<NextConfig> = {
  output: "standalone",
  cacheComponents: true,
  partialPrefetching: true,
  async rewrites() {
    return [{ source: "/api/:path*", destination: `${apiInternalUrl}/api/:path*` }];
  },
  async headers() {
    return [{ source: "/:path*", headers: securityHeaders }];
  },
};

const nextConfig: NextConfig = {
  ...(desktop
    ? { output: "export", trailingSlash: true, images: { unoptimized: true } }
    : webOnly),
  pageExtensions: desktop ? ["tsx", "ts"] : ["web.tsx", "tsx", "ts"],
  env: { NEXT_PUBLIC_EI_DESKTOP: desktop ? "1" : "" },
  poweredByHeader: false,
  turbopack: {
    rules: {
      "*.css": {
        loaders: ["@tailwindcss/turbopack"],
        as: "*.css",
      },
    },
  },
};

export default nextConfig;
