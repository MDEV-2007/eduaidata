"""Synthetic ``eduexport`` server used to build and test the sync engine before IlmIldizi
implements the real endpoint. It serves seeded synthetic data only, verifies request
signatures exactly as the contract requires, and pages with opaque cursors.

Use it as an ``httpx.MockTransport`` handler (tests, ``eduintel sync demo``).
"""

from __future__ import annotations

import base64
import hmac
import json
import time
from pathlib import Path
from typing import Any

import httpx

from eduintel.modules.sync.client import canonical_query, signature
from eduintel.synthetic import generate

MAX_SKEW_SECONDS = 300


def _encode(offset: int) -> str:
    return base64.urlsafe_b64encode(json.dumps({"o": offset}).encode()).decode()


def _decode(cursor: str) -> int:
    return int(json.loads(base64.urlsafe_b64decode(cursor.encode()))["o"])


class EduExportSimulator:
    def __init__(
        self,
        data_dir: Path,
        *,
        key_id: str,
        secret: str,
        seed: int = 7,
        learners: int = 120,
        months: int = 3,
        is_synthetic: bool = True,
    ) -> None:
        self.is_synthetic = is_synthetic  # False only to test the real-data guards
        self.key_id = key_id
        self.secret = secret.encode()
        generate(data_dir, seed=seed, learners=learners, months=months)
        self.data: dict[str, list[dict[str, Any]]] = {
            name: [
                json.loads(line)
                for line in (data_dir / f"{name}.jsonl").read_text(encoding="utf-8").splitlines()
                if line
            ]
            for name in ("assessment_attempts", "question_responses")
        }
        labels = json.loads((data_dir / "labels.json").read_text(encoding="utf-8"))
        self.data["labels"] = [
            {"kind": kind, "key": item["key"], "label": item["label"]}
            for kind, items in labels.items()
            for item in items
        ]
        self.data["deletions"] = []
        self.requests = 0
        self.fail_next = 0

    def append(self, dataset: str, records: list[dict[str, Any]]) -> None:
        """Simulate new records arriving at the source."""
        self.data[dataset].extend(records)

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.requests += 1
        if self.fail_next:
            self.fail_next -= 1
            return httpx.Response(503, json={"detail": "unavailable"})
        headers = request.headers
        timestamp = headers.get("X-EduExport-Timestamp", "0")
        query = canonical_query(dict(request.url.params))
        expected = signature(self.secret, "GET", request.url.path, query, timestamp)
        if (
            headers.get("X-EduExport-Key-Id") != self.key_id
            or not hmac.compare_digest(expected, headers.get("X-EduExport-Signature", ""))
            or abs(time.time() - int(timestamp)) > MAX_SKEW_SECONDS
        ):
            return httpx.Response(401, json={"detail": "bad signature"})
        dataset = request.url.path.rsplit("/", 1)[1]
        if dataset not in self.data:
            return httpx.Response(404, json={"detail": "unknown dataset"})
        limit = int(request.url.params.get("limit", "5000"))
        cursor = request.url.params.get("cursor")
        offset = _decode(cursor) if cursor else 0
        rows = self.data[dataset][offset : offset + limit]
        end = offset + len(rows)
        return httpx.Response(
            200,
            json={
                "contract": dataset,
                "contract_version": "1.0.0",
                "generated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                "is_synthetic": self.is_synthetic,
                "records": rows,
                "next_cursor": _encode(end),
                "has_more": end < len(self.data[dataset]),
            },
        )
