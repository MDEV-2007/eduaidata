/** Host resource figures for the System Monitor. Measured, never estimated. */
import { statfs } from "node:fs/promises";
import os from "node:os";

export interface HostMetrics {
  cpuCount: number;
  /** Busy share of all cores since the previous sample (0..1); null on the first sample. */
  cpuUsage: number | null;
  memoryTotalBytes: number;
  memoryFreeBytes: number;
  disk: { path: string; totalBytes: number; freeBytes: number } | null;
  uptimeSeconds: number;
}

interface CpuSample {
  idle: number;
  total: number;
}

function sampleCpu(): CpuSample {
  let idle = 0;
  let total = 0;
  for (const cpu of os.cpus()) {
    const t = cpu.times;
    idle += t.idle;
    total += t.user + t.nice + t.sys + t.irq + t.idle;
  }
  return { idle, total };
}

export function cpuUsageBetween(previous: CpuSample, current: CpuSample): number | null {
  const total = current.total - previous.total;
  if (total <= 0) return null;
  const busy = total - (current.idle - previous.idle);
  return Math.min(1, Math.max(0, busy / total));
}

export class HostMonitor {
  private last: CpuSample | null = null;

  constructor(private readonly diskPath: string) {}

  async read(): Promise<HostMetrics> {
    const current = sampleCpu();
    const usage = this.last ? cpuUsageBetween(this.last, current) : null;
    this.last = current;
    let disk: HostMetrics["disk"] = null;
    try {
      const fs = await statfs(this.diskPath);
      disk = {
        path: this.diskPath,
        totalBytes: fs.blocks * fs.bsize,
        freeBytes: fs.bavail * fs.bsize,
      };
    } catch {
      disk = null;
    }
    return {
      cpuCount: os.cpus().length,
      cpuUsage: usage,
      memoryTotalBytes: os.totalmem(),
      memoryFreeBytes: os.freemem(),
      disk,
      uptimeSeconds: Math.round(os.uptime()),
    };
  }
}
