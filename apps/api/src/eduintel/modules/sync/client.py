"""Client for the ``eduexport`` pull protocol (docs/ILMILDIZI_EDUEXPORT_CONTRACT.md §3).

Requests are HMAC-SHA256 signed: ``GET\\n<path>\\n<sorted query>\\n<unix timestamp>``.
The secret never leaves this process; errors never include it.
"""

from __future__ import annotations

import hashlib
import hmac
import time
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlencode, urlsplit

import httpx

DATASETS = (
    "labels",
    "assessment_attempts",
    "question_responses",
    "deletions",
    "invalidations",
    "change_head",
)
CHANGE_MODE_DATASETS = ("assessment_attempts", "question_responses")
MAX_PAGE = 5000
MAX_RESPONSE_BYTES = 64 * 1024 * 1024  # a 5000-record page is a few MB


class EduExportError(RuntimeError):
    pass


def canonical_query(params: dict[str, str]) -> str:
    return urlencode(sorted(params.items()))


def signature(secret: bytes, method: str, path: str, query: str, timestamp: str) -> str:
    message = f"{method}\n{path}\n{query}\n{timestamp}".encode()
    return hmac.new(secret, message, hashlib.sha256).hexdigest()


@dataclass(frozen=True, slots=True)
class Page:
    dataset: str
    contract_version: str
    is_synthetic: bool
    records: list[dict[str, Any]]
    next_cursor: str | None
    has_more: bool


class EduExportClient:
    def __init__(
        self,
        base_url: str,
        key_id: str,
        secret: str,
        *,
        http: httpx.AsyncClient | None = None,
        allow_insecure: bool = False,
    ) -> None:
        parts = urlsplit(base_url)
        if parts.scheme != "https" and not allow_insecure:
            raise EduExportError("eduexport base URL must use https")
        self._base = base_url.rstrip("/")
        self._prefix = parts.path.rstrip("/")
        self._key_id = key_id
        self._secret = secret.encode()
        self._http = http or httpx.AsyncClient(timeout=120.0)

    async def aclose(self) -> None:
        await self._http.aclose()

    async def page(
        self,
        dataset: str,
        *,
        cursor: str | None = None,
        limit: int = MAX_PAGE,
        mode: str | None = None,
    ) -> Page:
        if dataset not in DATASETS:
            raise EduExportError(f"unknown dataset {dataset}")
        if mode not in (None, "changes") or (mode and dataset not in CHANGE_MODE_DATASETS):
            raise EduExportError(f"{dataset}: mode {mode} not supported")
        params = {"limit": str(min(max(limit, 1), MAX_PAGE))}
        if cursor:
            params["cursor"] = cursor
        if mode:
            params["mode"] = mode
        path = f"{self._prefix}/api/eduexport/v1/{dataset}"
        query = canonical_query(params)
        timestamp = str(int(time.time()))
        headers = {
            "X-EduExport-Key-Id": self._key_id,
            "X-EduExport-Timestamp": timestamp,
            "X-EduExport-Signature": signature(self._secret, "GET", path, query, timestamp),
        }
        try:
            response = await self._http.get(
                f"{self._base}/api/eduexport/v1/{dataset}?{query}", headers=headers
            )
        except httpx.HTTPError as exc:
            raise EduExportError(f"{dataset}: network error ({type(exc).__name__})") from None
        if response.status_code != 200:
            raise EduExportError(f"{dataset}: HTTP {response.status_code}")
        if len(response.content) > MAX_RESPONSE_BYTES:
            raise EduExportError(f"{dataset}: response larger than {MAX_RESPONSE_BYTES} bytes")
        body = response.json()
        # In change mode `limit` bounds change-log rows; one changed attempt re-sends all of
        # its answers, so the record count may legitimately exceed it (bytes still capped).
        if mode is None and len(body.get("records", [])) > int(params["limit"]):
            raise EduExportError(f"{dataset}: source returned more records than requested")
        if body.get("contract") != dataset:
            raise EduExportError(f"{dataset}: response is for {body.get('contract')}")
        return Page(
            dataset=dataset,
            contract_version=str(body["contract_version"]),
            is_synthetic=bool(body["is_synthetic"]),
            records=list(body["records"]),
            next_cursor=body.get("next_cursor"),
            has_more=bool(body.get("has_more")),
        )
