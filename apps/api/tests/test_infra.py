from __future__ import annotations

import pytest
from httpx import AsyncClient

from eduintel.core.config import Settings
from eduintel.modules.warehouse import clickhouse


async def test_health_and_request_id(anon: AsyncClient) -> None:
    response = await anon.get("/health", headers={"X-Request-ID": "abcdef12-req"})
    assert response.json() == {"status": "ok"}
    assert response.headers["x-request-id"] == "abcdef12-req"
    generated = await anon.get("/health", headers={"X-Request-ID": "bad id\n"})
    assert generated.headers["x-request-id"] != "bad id\n"


async def test_validation_errors_do_not_echo_input(anon: AsyncClient) -> None:
    response = await anon.post(
        "/api/v1/auth/login", json={"email": "a@example.com", "password": "secret-value-123" * 30}
    )
    assert response.status_code == 422
    assert "secret-value-123" not in response.text


@pytest.mark.clickhouse
def test_clickhouse_migrations_idempotent_and_checksummed(settings: Settings) -> None:
    if not clickhouse.ping(settings):
        pytest.skip("ClickHouse not reachable")
    client = clickhouse.get_client(settings)
    try:
        clickhouse.migrate(client)
        assert clickhouse.migrate(client) == []  # second run is a no-op
        databases = {row[0] for row in client.query("SHOW DATABASES").result_rows}
        assert {"ei_bronze", "ei_silver", "ei_gold"} <= databases

        tampered = clickhouse.Migration(1, "0001_layers.sql", "SELECT 1")
        with pytest.raises(clickhouse.MigrationError):
            clickhouse.migrate(client, [tampered])
    finally:
        client.close()


async def test_ready_reports_dependencies(anon: AsyncClient) -> None:
    body = (await anon.get("/ready")).json()
    assert body["checks"]["postgres"] is True
    assert "clickhouse" in body["checks"]


async def test_metrics_endpoint_exposes_request_counters(anon: AsyncClient) -> None:
    await anon.get("/health")
    text = (await anon.get("/metrics")).text
    assert 'eduintel_http_requests_total{method="GET",route="/health",status="200"}' in text
    assert "eduintel_import_jobs" in text
