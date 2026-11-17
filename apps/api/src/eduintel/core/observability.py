"""Prometheus metrics and Sentry error reporting (docs/OPERATIONS.md).

Metrics never carry personal data: labels are route templates, status codes, statuses,
organization IDs and the synthetic flag only.
"""

from __future__ import annotations

from typing import Any

from prometheus_client import Counter, Gauge, Histogram

from eduintel.core.config import Settings

HTTP_REQUESTS = Counter(
    "eduintel_http_requests_total", "HTTP requests", ["method", "route", "status"]
)
HTTP_LATENCY = Histogram(
    "eduintel_http_request_duration_seconds",
    "HTTP request latency",
    ["method", "route"],
    buckets=(0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 10),
)
IMPORT_JOBS = Gauge("eduintel_import_jobs", "Import jobs created in the last 24 h", ["status"])
IMPORT_DURATION = Histogram(
    "eduintel_import_duration_seconds",
    "Import pipeline duration",
    ["status"],
    buckets=(1, 5, 15, 30, 60, 120, 300, 600, 1800, 3600),
)
DATA_FRESHNESS = Gauge(
    "eduintel_data_freshness_seconds",
    "Seconds since the last successful import",
    ["organization_id", "synthetic"],
)
GOLD_PENDING = Gauge("eduintel_gold_versions_pending_review", "Gold versions awaiting review")
INFERENCE_LATENCY = Histogram(
    "eduintel_model_inference_seconds",
    "Model inference latency",
    ["task"],
    buckets=(0.001, 0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 1),
)
TRAINING_RUNS = Counter("eduintel_model_training_total", "Training runs", ["task", "status"])

_SCRUB_HEADERS = {"authorization", "cookie", "x-api-key", "set-cookie"}


def _scrub(event: dict[str, Any], _hint: dict[str, Any]) -> dict[str, Any]:
    """Drop request bodies, cookies and auth headers before an event leaves the host."""
    request = event.get("request")
    if isinstance(request, dict):
        request.pop("data", None)
        request.pop("cookies", None)
        request.pop("query_string", None)
        headers = request.get("headers")
        if isinstance(headers, dict):
            request["headers"] = {
                k: v for k, v in headers.items() if k.lower() not in _SCRUB_HEADERS
            }
    event.pop("user", None)
    return event


def init_sentry(settings: Settings, component: str) -> None:
    if settings.sentry_dsn is None:
        return
    import sentry_sdk  # noqa: PLC0415  (only when configured)

    sentry_sdk.init(
        dsn=settings.sentry_dsn.get_secret_value(),
        environment=settings.environment.value,
        release=settings.code_version,
        send_default_pii=False,
        traces_sample_rate=0.0,
        before_send=_scrub,  # type: ignore[arg-type]
        server_name=component,
    )
