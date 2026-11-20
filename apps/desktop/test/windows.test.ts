import assert from "node:assert/strict";
import { mkdtemp, rm, writeFile } from "node:fs/promises";
import os from "node:os";
import path from "node:path";
import { describe, it } from "node:test";

import { parseHttpPort } from "../src/docker";
import { ensureStack, EXIT, upArgs } from "../src/ensure";
import { parseAutostartSet } from "../src/ipc";
import {
  createArgs,
  DELETE_ARGS,
  disableAutostart,
  quoteArg,
  TASK_NAME,
  taskXml,
  xmlEscape,
} from "../src/windows";

describe("scheduled task definition", () => {
  const xml = taskXml({
    command: "C:\\Program Files\\EduIntelligence\\EduIntelligence.exe",
    args: [],
    userId: "PC\\o'brien & co",
  });

  it("runs --ensure-stack without elevation at sign-in and every 6 hours", () => {
    assert.match(xml, /<Command>C:\\Program Files\\EduIntelligence\\EduIntelligence\.exe<\/Command>/);
    assert.match(xml, /<Arguments>--ensure-stack<\/Arguments>/);
    assert.match(xml, /<RunLevel>LeastPrivilege<\/RunLevel>/);
    assert.match(xml, /<LogonType>InteractiveToken<\/LogonType>/);
    assert.match(xml, /<LogonTrigger>/);
    assert.match(xml, /<Interval>PT6H<\/Interval>/);
    assert.match(xml, /<MultipleInstancesPolicy>IgnoreNew<\/MultipleInstancesPolicy>/);
  });

  it("escapes user-controlled values", () => {
    assert.match(xml, /<UserId>PC\\o&apos;brien &amp; co<\/UserId>/);
    assert.equal(xmlEscape(`<a b="c">`), "&lt;a b=&quot;c&quot;&gt;");
    const dev = taskXml({ command: "C:\\e\\electron.exe", args: ["C:\\My <App>\\"], userId: "u" });
    assert.match(dev, /<Arguments>&quot;C:\\My &lt;App&gt;\\\\&quot; --ensure-stack<\/Arguments>/);
  });

  it("rejects a relative command", () => {
    assert.throws(() => taskXml({ command: "EduIntelligence.exe", args: [], userId: "u" }));
  });

  it("quotes arguments by Windows rules", () => {
    assert.equal(quoteArg("plain"), "plain");
    assert.equal(quoteArg("a b"), '"a b"');
    assert.equal(quoteArg('say "hi"'), '"say \\"hi\\""');
    assert.equal(quoteArg("C:\\dir with space\\"), '"C:\\dir with space\\\\"');
    assert.equal(quoteArg(""), '""');
  });

  it("uses fixed schtasks arguments under one task name", () => {
    assert.deepEqual(createArgs("C:\\t\\task.xml"), ["/Create", "/TN", TASK_NAME, "/XML", "C:\\t\\task.xml", "/F"]);
    assert.deepEqual([...DELETE_ARGS], ["/Delete", "/TN", TASK_NAME, "/F"]);
  });

  it("disable deletes only an existing task", { skip: process.platform !== "win32" }, async () => {
    const calls: string[][] = [];
    await disableAutostart(async (args) => {
      calls.push([...args]);
      if (args[0] === "/Query") throw new Error("not found");
    });
    assert.deepEqual(calls, [["/Query", "/TN", TASK_NAME]]);
  });
});

describe("autostart IPC payload", () => {
  it("accepts exactly one boolean", () => {
    assert.equal(parseAutostartSet([true]), true);
    assert.throws(() => parseAutostartSet(["true"]));
    assert.throws(() => parseAutostartSet([]));
    assert.throws(() => parseAutostartSet([true, false]));
  });
});

describe("HTTP_PORT from the stack .env", () => {
  it("reads only a valid HTTP_PORT line", () => {
    assert.equal(parseHttpPort("SECRET=x\r\nHTTP_PORT=8181\r\n"), 8181);
    assert.equal(parseHttpPort('HTTP_PORT="9090"'), 9090);
    assert.equal(parseHttpPort("# HTTP_PORT=1\nOTHER=2"), null);
    assert.equal(parseHttpPort("HTTP_PORT=80"), null); // privileged ports are not used
  });
});

describe("ensure-stack", () => {
  async function stack(): Promise<string> {
    const dir = await mkdtemp(path.join(os.tmpdir(), "ei-stack-"));
    await writeFile(path.join(dir, "docker-compose.yml"), "services: {}\n");
    await writeFile(path.join(dir, "docker-compose.desktop.yml"), "services: {}\n");
    return dir;
  }
  const noSleep = async () => {};

  it("never builds or recreates", () => {
    const args = upArgs("C:\\stack");
    assert.deepEqual(args.slice(-4), ["up", "-d", "--no-build", "--no-recreate"]);
    assert.ok(!args.includes("--build") && !args.includes("down") && !args.includes("-v"));
  });

  it("reports an unconfigured stack without calling docker", async () => {
    let called = false;
    const code = await ensureStack({
      stackDir: null,
      apiPort: 8080,
      log: () => {},
      docker: async () => {
        called = true;
        return "";
      },
    });
    assert.equal(code, EXIT.notConfigured);
    assert.equal(called, false);
  });

  it("waits for Docker, starts the stack and waits for the API", async () => {
    const dir = await stack();
    try {
      const calls: string[][] = [];
      let infoTries = 0;
      let probes = 0;
      const code = await ensureStack({
        stackDir: dir,
        apiPort: 8080,
        log: () => {},
        sleep: noSleep,
        pollMs: 1,
        docker: async (args) => {
          calls.push(args);
          if (args[0] === "info" && ++infoTries < 3) throw new Error("daemon not running");
          return "";
        },
        apiReady: async () => ++probes >= 2,
      });
      assert.equal(code, EXIT.ok);
      assert.equal(infoTries, 3);
      assert.deepEqual(calls.at(-1), upArgs(dir));
    } finally {
      await rm(dir, { recursive: true, force: true });
    }
  });

  it("gives up when Docker never starts", async () => {
    const dir = await stack();
    try {
      const code = await ensureStack({
        stackDir: dir,
        apiPort: 8080,
        log: () => {},
        sleep: noSleep,
        pollMs: 1,
        dockerWaitMs: 5,
        docker: async () => {
          throw new Error("daemon not running");
        },
      });
      assert.equal(code, EXIT.dockerUnavailable);
    } finally {
      await rm(dir, { recursive: true, force: true });
    }
  });

  it("reports a compose failure", async () => {
    const dir = await stack();
    try {
      const lines: string[] = [];
      const code = await ensureStack({
        stackDir: dir,
        apiPort: 8080,
        log: (l) => lines.push(l),
        sleep: noSleep,
        docker: async (args) => {
          if (args.includes("up")) throw new Error("no such image: eduintel-api");
          return "";
        },
      });
      assert.equal(code, EXIT.composeFailed);
      assert.match(lines.join("\n"), /no such image/);
    } finally {
      await rm(dir, { recursive: true, force: true });
    }
  });
});
