"""HTTP load test for EduAPI / analytics (docs/PERFORMANCE.md). Standard library + aiohttp.

Run inside the api container to measure the application without nginx's per-IP limits:

    docker compose exec -T -e LT_KEY=ei_syn_... -e LT_CONCURRENCY=20 -e LT_SECONDS=30 \
        api python - < scripts/loadtest.py

Environment: LT_BASE (default http://127.0.0.1:8000), LT_KEY (EduAPI key, required),
LT_CONCURRENCY, LT_SECONDS, LT_PATHS (comma-separated, relative to /api/public/v1).
"""

from __future__ import annotations

import asyncio
import os
import statistics
import time
from collections import Counter

import aiohttp

BASE = os.environ.get("LT_BASE", "http://127.0.0.1:8000")
KEY = os.environ["LT_KEY"]
CONCURRENCY = int(os.environ.get("LT_CONCURRENCY", "20"))
SECONDS = float(os.environ.get("LT_SECONDS", "30"))
PATHS = os.environ.get("LT_PATHS", "/overview,/subjects,/topics,/questions?limit=50,/trends").split(",")


async def worker(session: aiohttp.ClientSession, deadline: float, index: int,
                 latencies: dict[str, list[float]], statuses: Counter[int]) -> None:
    i = index
    while time.perf_counter() < deadline:
        path = PATHS[i % len(PATHS)]
        i += 1
        started = time.perf_counter()
        async with session.get(f"{BASE}/api/public/v1{path}") as response:
            await response.read()
            statuses[response.status] += 1
        latencies.setdefault(path, []).append(time.perf_counter() - started)


def pct(values: list[float], q: float) -> float:
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, int(q * len(ordered)))] * 1000


async def main() -> None:
    latencies: dict[str, list[float]] = {}
    statuses: Counter[int] = Counter()
    headers = {"Authorization": f"Bearer {KEY}"}
    timeout = aiohttp.ClientTimeout(total=30)
    async with aiohttp.ClientSession(headers=headers, timeout=timeout) as session:
        deadline = time.perf_counter() + SECONDS
        started = time.perf_counter()
        await asyncio.gather(*(worker(session, deadline, n, latencies, statuses) for n in range(CONCURRENCY)))
        elapsed = time.perf_counter() - started
    total = sum(statuses.values())
    every = [v for values in latencies.values() for v in values]
    print(f"concurrency={CONCURRENCY} duration={elapsed:.1f}s requests={total} rps={total / elapsed:.1f}")
    print(f"status={dict(statuses)}")
    print(f"{'endpoint':<22}{'n':>7}{'p50 ms':>9}{'p95 ms':>9}{'p99 ms':>9}{'mean ms':>9}")
    for path, values in sorted(latencies.items()):
        print(f"{path:<22}{len(values):>7}{pct(values, .5):>9.1f}{pct(values, .95):>9.1f}"
              f"{pct(values, .99):>9.1f}{statistics.mean(values) * 1000:>9.1f}")
    print(f"{'ALL':<22}{len(every):>7}{pct(every, .5):>9.1f}{pct(every, .95):>9.1f}"
          f"{pct(every, .99):>9.1f}{statistics.mean(every) * 1000:>9.1f}")


if __name__ == "__main__":
    asyncio.run(main())
