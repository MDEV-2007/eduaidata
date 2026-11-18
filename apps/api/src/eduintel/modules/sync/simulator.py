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
        change_feed: bool = False,
    ) -> None:
        self.is_synthetic = is_synthetic  # False only to test the real-data guards
        # change_feed=True behaves like eduexport v1.2.0 (change_head, mode=changes,
        # invalidations); False like v1.1.0, which has no change feed.
        self.change_feed = change_feed
        self.contract_version = "1.2.0" if change_feed else "1.0.0"
        self.changes: list[dict[str, Any]] = []
        self.invalid: dict[str, str] = {}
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
        if dataset == "assessment_attempts":
            for r in records:
                self._log(r["attempt_key"])

    # ------------------------------------------------------------------ change feed

    def _log(self, attempt_key: str, **extra: Any) -> int:
        seq = len(self.changes) + 1
        self.changes.append({"seq": seq, "attempt_key": attempt_key, **extra})
        return seq

    def revise_attempt(self, attempt_key: str, **fields: Any) -> None:
        """A correction after export (AI re-grade, teacher override)."""
        for row in self.data["assessment_attempts"]:
            if row["attempt_key"] == attempt_key:
                row.update(fields)
        self._log(attempt_key)

    def invalidate_attempt(self, attempt_key: str, reason: str = "cheating_flagged") -> None:
        self.invalid[attempt_key] = reason
        self._log(attempt_key)

    def delete_answer(self, attempt_key: str, question_key: str) -> None:
        self.data["question_responses"] = [
            r
            for r in self.data["question_responses"]
            if not (r["attempt_key"] == attempt_key and r["question_key"] == question_key)
        ]
        self._log(attempt_key, deleted_question=question_key)

    def _valid(self, attempt_key: str) -> bool:
        return attempt_key not in self.invalid

    def _window(self, cursor: str | None, limit: int) -> tuple[list[dict[str, Any]], int, bool]:
        after = _decode(cursor) if cursor else 0
        rows = [c for c in self.changes if c["seq"] > after][:limit]
        last = rows[-1]["seq"] if rows else after
        return rows, last, any(c["seq"] > last for c in self.changes)

    def _feed_page(self, dataset: str, mode: str | None, cursor: str | None, limit: int) -> Any:
        rows, last, more = self._window(cursor, limit)
        latest = {c["attempt_key"]: c["seq"] for c in rows}
        records: list[dict[str, Any]] = []
        if dataset == "change_head":
            head = self.changes[-1]["seq"] if self.changes else 0
            return [{"source_revision": head}], _encode(head), False
        if dataset == "invalidations":
            for key, seq in latest.items():
                if not self._valid(key):
                    records.append(
                        {
                            "attempt_key": key,
                            "question_key": None,
                            "reason": self.invalid[key],
                            "source_revision": seq,
                        }
                    )
            for c in rows:
                if c.get("deleted_question") and self._valid(c["attempt_key"]):
                    records.append(
                        {
                            "attempt_key": c["attempt_key"],
                            "question_key": c["deleted_question"],
                            "reason": "answer_deleted",
                            "source_revision": c["seq"],
                        }
                    )
            return records, _encode(last), more
        for row in self.data[dataset]:
            key = row["attempt_key"]
            if key in latest and self._valid(key):
                records.append({**row, "source_revision": latest[key]})
        return records, _encode(last), more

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
        feed_dataset = dataset in ("change_head", "invalidations")
        if (dataset not in self.data and not feed_dataset) or (
            feed_dataset and not self.change_feed
        ):
            return httpx.Response(404, json={"detail": "unknown dataset"})
        limit = int(request.url.params.get("limit", "5000"))
        cursor = request.url.params.get("cursor")
        mode = request.url.params.get("mode")
        if feed_dataset or mode == "changes":
            if not self.change_feed:
                return httpx.Response(400, json={"detail": "invalid mode"})
            rows, next_cursor, has_more = self._feed_page(dataset, mode, cursor, limit)
        else:
            offset = _decode(cursor) if cursor else 0
            page = [
                r
                for r in self.data[dataset][offset : offset + limit]
                if dataset in {"labels", "deletions"} or self._valid(r["attempt_key"])
            ]
            end = min(offset + limit, len(self.data[dataset]))
            rows, next_cursor, has_more = page, _encode(end), end < len(self.data[dataset])
        return httpx.Response(
            200,
            json={
                "contract": dataset,
                "contract_version": self.contract_version,
                "generated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                "is_synthetic": self.is_synthetic,
                "records": rows,
                "next_cursor": next_cursor,
                "has_more": has_more,
            },
        )
