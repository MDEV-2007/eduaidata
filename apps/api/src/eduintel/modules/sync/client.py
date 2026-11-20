"""Client for the ``eduexport`` pull protocol (docs/ILMILDIZI_EDUEXPORT_CONTRACT.md §3).

Requests are HMAC-SHA256 signed: ``GET\\n<path>\\n<sorted query>\\n<unix timestamp>``.
The secret never leaves this process; errors never include it.

Transient failures (network, 429, 5xx) are retried with exponential backoff, honouring
``Retry-After``; everything else fails at once with a classified ``code``. An optional
``guard`` runs before every request: the approval gate is re-checked per request, so a
blocked source is never contacted.
"""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import time
from collections.abc import Awaitable, Callable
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
MAX_ATTEMPTS = 4
BACKOFF_BASE_SECONDS = 2.0
MAX_RETRY_AFTER_SECONDS = 120.0
RETRYABLE = frozenset({"network", "rate_limited", "server_error"})
# HTTP status -> error code. 404 means "export disabled or dataset unknown" on the source.
STATUS_CODES = {400: "bad_request", 401: "unauthorized", 403: "forbidden", 404: "not_found"}

Sleep = Callable[[float], Awaitable[None]]
Guard = Callable[[], None]


class EduExportError(RuntimeError):
    """``code``: network | unauthorized | forbidden | not_found | bad_request | cursor_ahead
    | rate_limited | server_error | invalid_response | unsupported."""

    def __init__(self, message: str, code: str = "invalid_response") -> None:
        super().__init__(message)
        self.code = code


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
        guard: Guard | None = None,
        sleep: Sleep = asyncio.sleep,
        max_attempts: int = MAX_ATTEMPTS,
    ) -> None:
        parts = urlsplit(base_url)
        if parts.scheme != "https" and not allow_insecure:
            raise EduExportError("eduexport base URL must use https", "unsupported")
        self._base = base_url.rstrip("/")
        self._prefix = parts.path.rstrip("/")
        self._key_id = key_id
        self._secret = secret.encode()
        self._http = http or httpx.AsyncClient(timeout=httpx.Timeout(120.0, connect=15.0))
        self.guard = guard
        self._sleep = sleep
        self._max_attempts = max(1, max_attempts)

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
            raise EduExportError(f"unknown dataset {dataset}", "unsupported")
        if mode not in (None, "changes") or (mode and dataset not in CHANGE_MODE_DATASETS):
            raise EduExportError(f"{dataset}: mode {mode} not supported", "unsupported")
        params = {"limit": str(min(max(limit, 1), MAX_PAGE))}
        if cursor:
            params["cursor"] = cursor
        if mode:
            params["mode"] = mode
        body = await self._get(dataset, params)
        # In change mode `limit` bounds change-log rows; one changed attempt re-sends all of
        # its answers, so the record count may legitimately exceed it (bytes still capped).
        if mode is None and len(body.get("records", [])) > int(params["limit"]):
            raise EduExportError(f"{dataset}: source returned more records than requested")
        if body.get("contract") != dataset:
            raise EduExportError(f"{dataset}: response is for {body.get('contract')}")
        if not isinstance(body.get("records"), list):
            raise EduExportError(f"{dataset}: records missing")
        return Page(
            dataset=dataset,
            contract_version=str(body["contract_version"]),
            is_synthetic=bool(body["is_synthetic"]),
            records=list(body["records"]),
            next_cursor=body.get("next_cursor"),
            has_more=bool(body.get("has_more")),
        )

    async def manifest(self) -> Manifest:
        """Contract version, datasets, modes and field allowlists the source serves."""
        body = await self._get("manifest", {})
        datasets = body.get("datasets")
        if body.get("contract") != "manifest" or not isinstance(datasets, dict):
            raise EduExportError("manifest: unexpected response")
        return Manifest(
            contract_version=str(body["contract_version"]),
            is_synthetic=bool(body["is_synthetic"]),
            datasets={
                str(name): {
                    "fields": [str(f) for f in spec.get("fields", [])],
                    "modes": [str(m) for m in spec.get("modes", [])],
                }
                for name, spec in datasets.items()
                if isinstance(spec, dict)
            },
        )

    async def _get(self, name: str, params: dict[str, str]) -> dict[str, Any]:
        """Signed GET with retry of transient failures. Signs every attempt afresh."""
        path = f"{self._prefix}/api/eduexport/v1/{name}"
        query = canonical_query(params)
        url = f"{self._base}/api/eduexport/v1/{name}" + (f"?{query}" if query else "")
        attempt = 0
        while True:
            attempt += 1
            if self.guard is not None:
                self.guard()  # raises before any byte is sent if the gate closed
            timestamp = str(int(time.time()))
            headers = {
                "X-EduExport-Key-Id": self._key_id,
                "X-EduExport-Timestamp": timestamp,
                "X-EduExport-Signature": signature(self._secret, "GET", path, query, timestamp),
            }
            retry_after: float | None = None
            try:
                response = await self._http.get(url, headers=headers)
            except httpx.HTTPError as exc:
                error = EduExportError(f"{name}: network error ({type(exc).__name__})", "network")
            else:
                if response.status_code == 200:
                    if len(response.content) > MAX_RESPONSE_BYTES:
                        raise EduExportError(
                            f"{name}: response larger than {MAX_RESPONSE_BYTES} bytes"
                        )
                    try:
                        body = response.json()
                    except ValueError:
                        raise EduExportError(f"{name}: response is not JSON") from None
                    if not isinstance(body, dict):
                        raise EduExportError(f"{name}: response is not an object")
                    return body
                error = _http_error(name, response)
                retry_after = _retry_after(response)
            if error.code not in RETRYABLE or attempt >= self._max_attempts:
                raise error
            delay = retry_after if retry_after is not None else BACKOFF_BASE_SECONDS**attempt
            await self._sleep(min(delay, MAX_RETRY_AFTER_SECONDS))


@dataclass(frozen=True, slots=True)
class Manifest:
    contract_version: str
    is_synthetic: bool
    datasets: dict[str, dict[str, list[str]]]


def _http_error(name: str, response: httpx.Response) -> EduExportError:
    status = response.status_code
    code = STATUS_CODES.get(status)
    if status == 409:
        code = "cursor_ahead"
    elif status == 429:
        code = "rate_limited"
    elif status >= 500:
        code = "server_error"
    return EduExportError(f"{name}: HTTP {status}", code or "invalid_response")


def _retry_after(response: httpx.Response) -> float | None:
    value = response.headers.get("Retry-After", "")
    return float(value) if value.isdigit() else None
