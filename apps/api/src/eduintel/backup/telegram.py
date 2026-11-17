"""Minimal Telegram Bot API client for backup archival (docs/TELEGRAM_ARCHIVAL.md).

Verified limits (core.telegram.org/bots/api, 2026-11-17): sendDocument uploads up to
50 MB, getFile downloads up to 20 MB, deleteMessage works only on messages younger than
48 hours. Chunks are therefore at most 19 MiB so every part can be downloaded back,
verified and restored through the same Bot API.

The bot token is part of every request URL, so it must never reach logs or exception
messages: httpx request logging is silenced and transport errors are re-raised without
the URL.
"""

from __future__ import annotations

import asyncio
import json
import logging
from pathlib import Path
from typing import Any

import httpx

logging.getLogger("httpx").setLevel(logging.WARNING)  # its INFO lines contain the token URL
logger = logging.getLogger(__name__)

MAX_DOWNLOAD_BYTES = 20 * 1024 * 1024
MAX_UPLOAD_BYTES = 50 * 1024 * 1024


class TelegramError(RuntimeError):
    """A Bot API call failed. Messages never contain the token."""


class TelegramClient:
    def __init__(
        self,
        token: str,
        *,
        base_url: str = "https://api.telegram.org",
        http: httpx.AsyncClient | None = None,
        max_retries: int = 5,
        backoff: float = 2.0,
    ) -> None:
        self._token = token
        self._base = base_url.rstrip("/")
        self._http = http or httpx.AsyncClient(timeout=httpx.Timeout(60.0, write=600.0))
        self._max_retries = max_retries
        self._backoff = backoff

    async def aclose(self) -> None:
        await self._http.aclose()

    async def _call(
        self,
        method: str,
        *,
        params: dict[str, Any] | None = None,
        files: dict[str, Any] | None = None,
        request_timeout: float | None = None,
    ) -> Any:
        url = f"{self._base}/bot{self._token}/{method}"
        last = ""
        for attempt in range(1, self._max_retries + 1):
            extra: dict[str, Any] = {} if request_timeout is None else {"timeout": request_timeout}
            try:
                if files:
                    response = await self._http.post(url, data=params, files=files, **extra)
                else:
                    response = await self._http.post(url, json=params or {}, **extra)
            except httpx.HTTPError as exc:
                last = f"{method}: network error ({type(exc).__name__})"
                await asyncio.sleep(self._backoff * attempt)
                continue
            try:
                body = response.json()
            except json.JSONDecodeError:
                body = {"ok": False, "description": f"HTTP {response.status_code}"}
            if body.get("ok"):
                return body["result"]
            last = f"{method}: {body.get('description', response.status_code)}"
            if response.status_code == 429:
                wait = float(body.get("parameters", {}).get("retry_after", self._backoff * attempt))
                await asyncio.sleep(wait)
                continue
            if response.status_code >= 500:
                await asyncio.sleep(self._backoff * attempt)
                continue
            break  # 4xx other than 429: retrying will not help
        raise TelegramError(last)

    async def get_me(self) -> dict[str, Any]:
        result: dict[str, Any] = await self._call("getMe")
        return result

    async def get_chat(self, chat_id: str) -> dict[str, Any]:
        result: dict[str, Any] = await self._call("getChat", params={"chat_id": chat_id})
        return result

    async def send_message(self, chat_id: str | int, text: str) -> dict[str, Any]:
        result: dict[str, Any] = await self._call(
            "sendMessage",
            params={"chat_id": chat_id, "text": text, "disable_web_page_preview": True},
        )
        return result

    async def send_document(
        self, chat_id: str, path: Path, *, filename: str, caption: str
    ) -> dict[str, Any]:
        size = path.stat().st_size
        if size > MAX_UPLOAD_BYTES:
            raise TelegramError(f"sendDocument: {filename} is {size} bytes, above the 50 MB limit")
        content = path.read_bytes()  # <= 50 MB; bytes (not a handle) survive retries
        result: dict[str, Any] = await self._call(
            "sendDocument",
            params={
                "chat_id": chat_id,
                "caption": caption,
                "disable_content_type_detection": "true",
            },
            files={"document": (filename, content, "application/octet-stream")},
            request_timeout=900.0,
        )
        return result

    async def download(self, file_id: str, destination: Path) -> int:
        info = await self._call("getFile", params={"file_id": file_id})
        if int(info.get("file_size") or 0) > MAX_DOWNLOAD_BYTES:
            raise TelegramError("getFile: file above the 20 MB Bot API download limit")
        url = f"{self._base}/file/bot{self._token}/{info['file_path']}"
        destination.parent.mkdir(parents=True, exist_ok=True)
        for attempt in range(1, self._max_retries + 1):
            try:
                async with self._http.stream("GET", url, timeout=600.0) as response:
                    if response.status_code != 200:
                        raise TelegramError(f"download: HTTP {response.status_code}")
                    size = 0
                    with destination.open("wb") as out:
                        async for block in response.aiter_bytes(1024 * 1024):
                            out.write(block)
                            size += len(block)
                    return size
            except httpx.HTTPError as exc:
                destination.unlink(missing_ok=True)
                if attempt == self._max_retries:
                    raise TelegramError(f"download: network error ({type(exc).__name__})") from None
                await asyncio.sleep(self._backoff * attempt)
        raise TelegramError("download: retries exhausted")

    async def get_updates(self, offset: int | None, poll_seconds: int = 50) -> list[dict[str, Any]]:
        params: dict[str, Any] = {"timeout": poll_seconds, "allowed_updates": ["message"]}
        if offset is not None:
            params["offset"] = offset
        result: list[dict[str, Any]] = await self._call(
            "getUpdates", params=params, request_timeout=poll_seconds + 15
        )
        return result


def client_from(settings: Any) -> TelegramClient:
    if not settings.telegram_enabled:
        raise TelegramError("Telegram archival is not configured")
    return TelegramClient(
        settings.telegram_bot_token.get_secret_value(), base_url=settings.telegram_api_base
    )
