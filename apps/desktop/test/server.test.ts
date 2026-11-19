import assert from "node:assert/strict";
import { mkdtemp, mkdir, writeFile } from "node:fs/promises";
import http from "node:http";
import type { AddressInfo } from "node:net";
import os from "node:os";
import path from "node:path";
import { after, before, describe, it } from "node:test";

import {
  isLoopbackOrigin,
  resolveStatic,
  segmentPrefetchPath,
  startLoopbackServer,
  type LoopbackServer,
} from "../src/server";

interface Reply {
  status: number;
  headers: http.IncomingHttpHeaders;
  body: string;
}

function request(
  port: number,
  pathname: string,
  options: { method?: string; host?: string; headers?: Record<string, string>; body?: string } = {},
): Promise<Reply> {
  return new Promise((resolve, reject) => {
    const req = http.request(
      {
        host: "127.0.0.1",
        port,
        path: pathname,
        method: options.method ?? "GET",
        headers: { host: options.host ?? `127.0.0.1:${port}`, ...options.headers },
      },
      (res) => {
        let body = "";
        res.setEncoding("utf8");
        res.on("data", (chunk: string) => (body += chunk));
        res.on("end", () => resolve({ status: res.statusCode ?? 0, headers: res.headers, body }));
      },
    );
    req.on("error", reject);
    req.end(options.body);
  });
}

describe("loopback server", () => {
  let ui: string;
  let server: LoopbackServer;
  let backend: http.Server;
  const seen: { method?: string; url?: string; headers?: http.IncomingHttpHeaders; body?: string }[] = [];

  before(async () => {
    const root = await mkdtemp(path.join(os.tmpdir(), "ei-desktop-"));
    ui = path.join(root, "ui");
    await mkdir(path.join(ui, "ml"), { recursive: true });
    await writeFile(path.join(ui, "index.html"), "<h1>home</h1>");
    await writeFile(path.join(ui, "ml.html"), "<h1>ml</h1>");
    await writeFile(path.join(ui, "app.js"), "console.log(1)");
    await writeFile(path.join(root, "secret.txt"), "outside");

    backend = http.createServer((req, res) => {
      let body = "";
      req.on("data", (c: Buffer) => (body += c.toString()));
      req.on("end", () => {
        seen.push({ method: req.method, url: req.url, headers: req.headers, body });
        res.writeHead(201, { "Content-Type": "application/json", "Set-Cookie": "ei_access=x; HttpOnly" });
        res.end(JSON.stringify({ ok: true }));
      });
    });
    await new Promise<void>((r) => backend.listen(0, "127.0.0.1", () => r()));
    const apiPort = (backend.address() as AddressInfo).port;
    server = await startLoopbackServer({ uiDir: ui, apiOrigin: `http://127.0.0.1:${apiPort}` });
  });

  after(async () => {
    await server.close();
    await new Promise<void>((r) => backend.close(() => r()));
  });

  it("binds to loopback only", () => {
    assert.match(server.origin, /^http:\/\/127\.0\.0\.1:\d+$/);
  });

  it("serves static files with security headers", async () => {
    const home = await request(server.port, "/");
    assert.equal(home.status, 200);
    assert.equal(home.body, "<h1>home</h1>");
    assert.match(home.headers["content-type"] ?? "", /text\/html/);
    assert.match(String(home.headers["content-security-policy"]), /default-src 'self'/);
    assert.match(String(home.headers["content-security-policy"]), /frame-ancestors 'none'/);
    assert.equal(home.headers["x-frame-options"], "DENY");
    assert.equal((await request(server.port, "/ml")).body, "<h1>ml</h1>");
    assert.match((await request(server.port, "/app.js")).headers["content-type"] ?? "", /javascript/);
    assert.equal((await request(server.port, "/missing")).status, 404);
    assert.equal((await request(server.port, "/", { method: "POST" })).status, 405);
  });

  it("maps Next.js segment prefetch names to the exported folders", async () => {
    assert.equal(
      segmentPrefetchPath("/desktop/sync/__next.!KGRl.desktop.sync.__PAGE__.txt"),
      "/desktop/sync/__next.!KGRl/desktop/sync/__PAGE__.txt",
    );
    assert.equal(segmentPrefetchPath("/__next._tree.txt"), null);
    assert.equal(segmentPrefetchPath("/x/__next.a...b.txt"), null);
    await mkdir(path.join(ui, "ml", "__next.!KGRl", "ml"), { recursive: true });
    await writeFile(path.join(ui, "ml", "__next.!KGRl", "ml", "__PAGE__.txt"), "rsc");
    const reply = await request(server.port, "/ml/__next.!KGRl.ml.__PAGE__.txt?_rsc=1");
    assert.equal(reply.status, 200);
    assert.equal(reply.body, "rsc");
  });

  it("blocks path traversal", async () => {
    for (const p of ["/../secret.txt", "/%2e%2e/secret.txt", "/..%2fsecret.txt", "/..%5csecret.txt", "/%00"]) {
      const reply = await request(server.port, p);
      assert.ok(reply.status === 400 || reply.status === 404, `${p} -> ${reply.status}`);
      assert.notEqual(reply.body, "outside");
    }
    assert.equal(resolveStatic(ui, "/../secret.txt"), path.join(ui, "secret.txt"));
    assert.equal(resolveStatic(ui, "/..%5csecret.txt"), null);
  });

  it("rejects foreign Host headers (DNS rebinding)", async () => {
    const reply = await request(server.port, "/", { host: "evil.example:80" });
    assert.equal(reply.status, 421);
    const api = await request(server.port, "/api/v1/x", { host: "localhost" });
    assert.equal(api.status, 421);
  });

  it("proxies /api only, with method, body and cookies", async () => {
    const reply = await request(server.port, "/api/v1/auth/login?x=1", {
      method: "POST",
      headers: { "content-type": "application/json", cookie: "a=b", connection: "keep-alive" },
      body: '{"email":"e"}',
    });
    assert.equal(reply.status, 201);
    assert.deepEqual(JSON.parse(reply.body), { ok: true });
    assert.deepEqual(reply.headers["set-cookie"], ["ei_access=x; HttpOnly"]);
    assert.match(String(reply.headers["content-security-policy"]), /default-src/);
    const last = seen.at(-1)!;
    assert.equal(last.method, "POST");
    assert.equal(last.url, "/api/v1/auth/login?x=1");
    assert.equal(last.body, '{"email":"e"}');
    assert.equal(last.headers?.cookie, "a=b");
    assert.notEqual(last.headers?.host, `127.0.0.1:${server.port}`);

    const before = seen.length;
    await request(server.port, "/apix");
    await request(server.port, "/health");
    assert.equal(seen.length, before, "non-/api paths are never proxied");
  });

  it("reports an unreachable backend as JSON 502", async () => {
    const dead = await startLoopbackServer({ uiDir: ui, apiOrigin: "http://127.0.0.1:1" });
    try {
      const reply = await request(dead.port, "/api/v1/desktop/status");
      assert.equal(reply.status, 502);
      assert.equal(JSON.parse(reply.body).error.code, "backend_unavailable");
    } finally {
      await dead.close();
    }
  });

  it("only accepts loopback http API origins", async () => {
    assert.ok(isLoopbackOrigin("http://127.0.0.1:8080"));
    for (const bad of ["http://10.0.0.5:8080", "https://127.0.0.1:8080", "http://127.0.0.1:8080/api", "http://user@127.0.0.1"]) {
      assert.equal(isLoopbackOrigin(bad), false, bad);
    }
    await assert.rejects(startLoopbackServer({ uiDir: ui, apiOrigin: "http://192.168.1.2:80" }));
  });
});
