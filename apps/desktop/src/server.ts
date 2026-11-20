/**
 * Loopback HTTP server for the renderer (docs/DESKTOP_ARCHITECTURE.md §3.5).
 *
 * - Listens on 127.0.0.1 with a random port; never on another interface.
 * - Serves only files under the packaged UI directory (no traversal, no directory listing).
 * - Reverse-proxies /api/* (and nothing else) to the local EduIntelligence API, so the
 *   renderer stays same-origin and the existing httpOnly SameSite=Strict cookies work.
 * - Rejects requests whose Host header is not this server (DNS-rebinding defence).
 * - Sets the Content-Security-Policy and other security headers on every response.
 */
import { createReadStream } from "node:fs";
import { stat } from "node:fs/promises";
import http from "node:http";
import type { AddressInfo } from "node:net";
import path from "node:path";

export const CONTENT_SECURITY_POLICY = [
  "default-src 'self'",
  // Next.js static export injects inline bootstrap scripts (documented risk, §6.5).
  "script-src 'self' 'unsafe-inline'",
  "style-src 'self' 'unsafe-inline'",
  "img-src 'self' data:",
  "font-src 'self'",
  "connect-src 'self'",
  "frame-ancestors 'none'",
  "base-uri 'self'",
  "form-action 'self'",
  "object-src 'none'",
].join("; ");

export const SECURITY_HEADERS: Readonly<Record<string, string>> = {
  "Content-Security-Policy": CONTENT_SECURITY_POLICY,
  "X-Content-Type-Options": "nosniff",
  "X-Frame-Options": "DENY",
  "Referrer-Policy": "no-referrer",
  "Permissions-Policy": "camera=(), microphone=(), geolocation=()",
  "Cross-Origin-Opener-Policy": "same-origin",
};

const MIME: Readonly<Record<string, string>> = {
  ".html": "text/html; charset=utf-8",
  ".js": "text/javascript; charset=utf-8",
  ".mjs": "text/javascript; charset=utf-8",
  ".css": "text/css; charset=utf-8",
  ".json": "application/json; charset=utf-8",
  ".txt": "text/x-component; charset=utf-8",
  ".svg": "image/svg+xml",
  ".png": "image/png",
  ".jpg": "image/jpeg",
  ".ico": "image/x-icon",
  ".woff2": "font/woff2",
  ".webmanifest": "application/manifest+json",
};

// Hop-by-hop headers (RFC 9110 §7.6.1) are not forwarded in either direction.
const HOP_BY_HOP = new Set([
  "connection",
  "keep-alive",
  "proxy-authenticate",
  "proxy-authorization",
  "te",
  "trailer",
  "transfer-encoding",
  "upgrade",
  "host",
]);

const PROXY_TIMEOUT_MS = 60_000;

export interface LoopbackOptions {
  /** Directory with the static UI build. */
  uiDir: string;
  /** Local API origin, e.g. http://127.0.0.1:8080. Must be loopback. */
  apiOrigin: string;
}

export interface LoopbackServer {
  origin: string;
  port: number;
  close(): Promise<void>;
}

export function isLoopbackOrigin(origin: string): boolean {
  try {
    const url = new URL(origin);
    return (
      url.protocol === "http:" &&
      (url.hostname === "127.0.0.1" || url.hostname === "[::1]" || url.hostname === "localhost") &&
      url.pathname === "/" &&
      url.search === "" &&
      url.username === "" &&
      url.password === ""
    );
  } catch {
    return false;
  }
}

/** Map a request path to a file inside uiDir, or null if it escapes the directory. */
export function resolveStatic(uiDir: string, requestPath: string): string | null {
  let decoded: string;
  try {
    decoded = decodeURIComponent(requestPath);
  } catch {
    return null;
  }
  if (decoded.includes("\0") || decoded.includes("\\")) return null;
  const root = path.resolve(uiDir);
  const target = path.resolve(root, "." + path.posix.normalize("/" + decoded));
  if (target !== root && !target.startsWith(root + path.sep)) return null;
  return target;
}

/**
 * Next.js static export writes route-segment prefetch files as nested folders
 * (`__next.<a>/<b>/__PAGE__.txt`) while the client requests the dotted name
 * (`__next.<a>.<b>.__PAGE__.txt`). Map the latter to the former.
 */
export function segmentPrefetchPath(pathname: string): string | null {
  const slash = pathname.lastIndexOf("/");
  const name = pathname.slice(slash + 1);
  if (!name.startsWith("__next.") || !name.endsWith(".txt")) return null;
  const parts = name.slice("__next.".length, -".txt".length).split(".");
  if (parts.length < 2 || parts.some((p) => p === "" || p === "..")) return null;
  return `${pathname.slice(0, slash + 1)}__next.${parts[0]}/${parts.slice(1).join("/")}.txt`;
}

function send(res: http.ServerResponse, status: number, body: string): void {
  res.writeHead(status, { ...SECURITY_HEADERS, "Content-Type": "text/plain; charset=utf-8" });
  res.end(body);
}

async function serveStatic(
  uiDir: string,
  pathname: string,
  req: http.IncomingMessage,
  res: http.ServerResponse,
): Promise<void> {
  if (req.method !== "GET" && req.method !== "HEAD") {
    send(res, 405, "Method not allowed");
    return;
  }
  const candidates = pathname.endsWith("/")
    ? [pathname + "index.html"]
    : [pathname, pathname + ".html", pathname + "/index.html"];
  const segment = segmentPrefetchPath(pathname);
  if (segment) candidates.push(segment);
  for (const candidate of candidates) {
    const file = resolveStatic(uiDir, candidate);
    if (file === null) {
      send(res, 400, "Bad path");
      return;
    }
    try {
      const info = await stat(file);
      if (!info.isFile()) continue;
      res.writeHead(200, {
        ...SECURITY_HEADERS,
        "Content-Type": MIME[path.extname(file).toLowerCase()] ?? "application/octet-stream",
        "Content-Length": String(info.size),
        "Cache-Control": "no-cache",
      });
      if (req.method === "HEAD") {
        res.end();
        return;
      }
      createReadStream(file).pipe(res);
      return;
    } catch {
      // try next candidate
    }
  }
  send(res, 404, "Not found");
}

function proxy(apiOrigin: string, req: http.IncomingMessage, res: http.ServerResponse): void {
  const target = new URL(req.url ?? "/", apiOrigin);
  const headers: http.OutgoingHttpHeaders = {};
  for (const [name, value] of Object.entries(req.headers)) {
    if (!HOP_BY_HOP.has(name.toLowerCase()) && value !== undefined) headers[name] = value;
  }
  headers["host"] = target.host;
  const upstream = http.request(
    target,
    { method: req.method, headers, timeout: PROXY_TIMEOUT_MS },
    (upstreamRes) => {
      const out: http.OutgoingHttpHeaders = {};
      for (const [name, value] of Object.entries(upstreamRes.headers)) {
        if (!HOP_BY_HOP.has(name.toLowerCase()) && value !== undefined) out[name] = value;
      }
      res.writeHead(upstreamRes.statusCode ?? 502, { ...out, ...SECURITY_HEADERS });
      upstreamRes.pipe(res);
    },
  );
  upstream.on("timeout", () => upstream.destroy(new Error("upstream timeout")));
  upstream.on("error", () => {
    if (res.headersSent) {
      res.destroy();
      return;
    }
    res.writeHead(502, { ...SECURITY_HEADERS, "Content-Type": "application/json" });
    res.end(
      JSON.stringify({
        error: { code: "backend_unavailable", message: "The local EduIntelligence API is not reachable" },
      }),
    );
  });
  req.pipe(upstream);
}

export async function startLoopbackServer(options: LoopbackOptions): Promise<LoopbackServer> {
  if (!isLoopbackOrigin(options.apiOrigin)) {
    throw new Error("apiOrigin must be an http loopback origin");
  }
  let expectedHost = "";
  const server = http.createServer((req, res) => {
    if (req.headers.host !== expectedHost) {
      send(res, 421, "Misdirected request");
      return;
    }
    const pathname = (req.url ?? "/").split("?")[0] ?? "/";
    if (pathname === "/api" || pathname.startsWith("/api/")) {
      proxy(options.apiOrigin, req, res);
      return;
    }
    void serveStatic(options.uiDir, pathname, req, res).catch(() => send(res, 500, "Error"));
  });
  server.headersTimeout = 30_000;
  server.requestTimeout = 120_000;
  await new Promise<void>((resolve, reject) => {
    server.once("error", reject);
    server.listen(0, "127.0.0.1", () => resolve());
  });
  const { port } = server.address() as AddressInfo;
  expectedHost = `127.0.0.1:${port}`;
  return {
    origin: `http://${expectedHost}`,
    port,
    close: () =>
      new Promise<void>((resolve) => {
        server.closeAllConnections();
        server.close(() => resolve());
      }),
  };
}
