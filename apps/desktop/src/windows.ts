/**
 * Windows Task Scheduler integration (docs/DESKTOP_ARCHITECTURE.md §15).
 *
 * One per-user task, \EduIntelligence\EnsureStack, runs `EduIntelligence --ensure-stack`
 * at sign-in and every 6 hours, without elevation. The task definition is generated here
 * (fixed fields, XML-escaped paths) and registered with schtasks.exe through execFile;
 * the renderer can only switch it on or off.
 */
import { execFile } from "node:child_process";
import { mkdtemp, rm, writeFile } from "node:fs/promises";
import os from "node:os";
import path from "node:path";

export const TASK_NAME = "\\EduIntelligence\\EnsureStack";
export const ENSURE_FLAG = "--ensure-stack";

export function xmlEscape(value: string): string {
  return value
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&apos;");
}

/** Quote one Windows command-line argument (CommandLineToArgvW rules). */
export function quoteArg(arg: string): string {
  if (arg !== "" && !/[\s"]/.test(arg)) return arg;
  let out = '"';
  let slashes = 0;
  for (const ch of arg) {
    if (ch === "\\") {
      slashes++;
      continue;
    }
    if (ch === '"') {
      out += "\\".repeat(slashes * 2 + 1) + '"';
    } else {
      out += "\\".repeat(slashes) + ch;
    }
    slashes = 0;
  }
  return out + "\\".repeat(slashes * 2) + '"';
}

export interface TaskSpec {
  /** Executable started by the task (EduIntelligence.exe, or electron.exe from source). */
  command: string;
  /** Arguments before --ensure-stack (the app path when running from source). */
  args: readonly string[];
  /** DOMAIN\user the task runs as (the signed-in user). */
  userId: string;
}

export function taskXml(spec: TaskSpec): string {
  if (!path.isAbsolute(spec.command)) throw new Error("task command must be an absolute path");
  const args = [...spec.args, ENSURE_FLAG].map(quoteArg).join(" ");
  const user = xmlEscape(spec.userId);
  return `<?xml version="1.0" encoding="UTF-16"?>
<Task version="1.4" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">
  <RegistrationInfo>
    <Author>EduIntelligence</Author>
    <Description>Starts the local EduIntelligence services (Docker stack) after sign-in. Never builds or deletes anything.</Description>
  </RegistrationInfo>
  <Triggers>
    <LogonTrigger>
      <Enabled>true</Enabled>
      <UserId>${user}</UserId>
      <Delay>PT1M</Delay>
    </LogonTrigger>
    <TimeTrigger>
      <Enabled>true</Enabled>
      <StartBoundary>2026-01-01T00:00:00</StartBoundary>
      <Repetition>
        <Interval>PT6H</Interval>
        <StopAtDurationEnd>false</StopAtDurationEnd>
      </Repetition>
    </TimeTrigger>
  </Triggers>
  <Principals>
    <Principal id="Author">
      <UserId>${user}</UserId>
      <LogonType>InteractiveToken</LogonType>
      <RunLevel>LeastPrivilege</RunLevel>
    </Principal>
  </Principals>
  <Settings>
    <MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy>
    <DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries>
    <StopIfGoingOnBatteries>false</StopIfGoingOnBatteries>
    <StartWhenAvailable>true</StartWhenAvailable>
    <RunOnlyIfNetworkAvailable>false</RunOnlyIfNetworkAvailable>
    <IdleSettings>
      <StopOnIdleEnd>false</StopOnIdleEnd>
      <RestartOnIdle>false</RestartOnIdle>
    </IdleSettings>
    <AllowStartOnDemand>true</AllowStartOnDemand>
    <Enabled>true</Enabled>
    <Hidden>false</Hidden>
    <ExecutionTimeLimit>PT30M</ExecutionTimeLimit>
    <Priority>7</Priority>
  </Settings>
  <Actions Context="Author">
    <Exec>
      <Command>${xmlEscape(spec.command)}</Command>
      <Arguments>${xmlEscape(args)}</Arguments>
    </Exec>
  </Actions>
</Task>
`;
}

export function schtasksPath(): string {
  return path.join(process.env["SystemRoot"] ?? "C:\\Windows", "System32", "schtasks.exe");
}

export function createArgs(xmlFile: string): string[] {
  return ["/Create", "/TN", TASK_NAME, "/XML", xmlFile, "/F"];
}

export const DELETE_ARGS: readonly string[] = ["/Delete", "/TN", TASK_NAME, "/F"];
export const QUERY_ARGS: readonly string[] = ["/Query", "/TN", TASK_NAME];

export type SchtasksRunner = (args: readonly string[]) => Promise<void>;

const runSchtasks: SchtasksRunner = (args) =>
  new Promise((resolve, reject) => {
    execFile(
      schtasksPath(),
      [...args],
      { timeout: 20_000, windowsHide: true, shell: false },
      (error, _stdout, stderr) => {
        if (error) {
          reject(new Error((String(stderr).split(/\r?\n/).find(Boolean) ?? error.message).slice(0, 300)));
          return;
        }
        resolve();
      },
    );
  });

export async function autostartEnabled(run: SchtasksRunner = runSchtasks): Promise<boolean> {
  if (process.platform !== "win32") return false;
  try {
    await run(QUERY_ARGS);
    return true;
  } catch {
    return false;
  }
}

export async function enableAutostart(spec: TaskSpec, run: SchtasksRunner = runSchtasks): Promise<void> {
  if (process.platform !== "win32") throw new Error("scheduled tasks are available on Windows only");
  const dir = await mkdtemp(path.join(os.tmpdir(), "eduintel-task-"));
  const file = path.join(dir, "task.xml");
  try {
    // schtasks expects the XML in UTF-16 (little endian, with BOM) as declared above.
    await writeFile(file, Buffer.concat([Buffer.from([0xff, 0xfe]), Buffer.from(taskXml(spec), "utf16le")]));
    await run(createArgs(file));
  } finally {
    await rm(dir, { recursive: true, force: true });
  }
}

export async function disableAutostart(run: SchtasksRunner = runSchtasks): Promise<void> {
  if (process.platform !== "win32") return;
  if (await autostartEnabled(run)) await run(DELETE_ARGS);
}

export function currentUserId(): string {
  const domain = process.env["USERDOMAIN"];
  const user = os.userInfo().username;
  return domain ? `${domain}\\${user}` : user;
}
