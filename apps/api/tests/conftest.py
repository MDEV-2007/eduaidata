"""Test fixtures. Requires PostgreSQL (and ClickHouse for ``clickhouse`` tests).

Env:
  EI_TEST_DATABASE_URL  async URL of a server where database ``eduintel_pytest`` (or
                        ``EI_TEST_DATABASE_NAME``, which must contain "test" and must not be
                        ``eduintel_test``) may be dropped and recreated, e.g.
                        postgresql+asyncpg://user:pass@127.0.0.1:5442/eduintel
  EI_TEST_CLICKHOUSE_*  HOST/PORT/USER/PASSWORD for ClickHouse tests. Default: the disposable
                        server of ``docker-compose.test.yml`` (127.0.0.1:8125, test/test).

The suite writes to and deletes from the warehouse databases (ei_bronze, ei_silver, ei_gold,
ei_meta), so it refuses a ClickHouse server that already holds them without the test marker
database (see ``_guard_test_clickhouse``): it must never run against a real warehouse.
"""

from __future__ import annotations

import asyncio
import os
import shutil
import tempfile
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable, Iterator
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import pyotp
import pytest
from alembic import command
from alembic.config import Config
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from pydantic import SecretStr
from sqlalchemy import text
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

from eduintel.core.config import Environment, ObjectStoreKind, Settings
from eduintel.core.db import Database
from eduintel.core.security import hash_password
from eduintel.main import create_app
from eduintel.modules.api_keys.ratelimit import RateDecision
from eduintel.modules.api_keys.service import UsageBuffer
from eduintel.modules.identity.models import RoleAssignment, User
from eduintel.modules.identity.rbac import Role
from eduintel.modules.ingestion.storage import LocalObjectStore
from eduintel.modules.organizations.models import Organization

API_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
# Dropped and recreated at the start of every run. The name must contain "test" so a run can
# never drop an operational database; "eduintel_test" is reserved for a local throwaway API
# (docs) and is refused.
TEST_DB = os.environ.get("EI_TEST_DATABASE_NAME", "eduintel_pytest")
if "test" not in TEST_DB or TEST_DB == "eduintel_test":
    raise RuntimeError(f"EI_TEST_DATABASE_NAME is not an allowed test database: {TEST_DB!r}")
# Tests talk to simulators and loopback servers only: refuse a configured remote export host.
for _name in ("EI_EDUEXPORT_URL", "ILMILDIZI_E2E_URL"):
    _host = (urlsplit(os.environ.get(_name, "")).hostname or "").lower()
    if _host and _host not in ("127.0.0.1", "localhost", "::1"):
        raise RuntimeError(f"{_name} points at {_host}; tests never contact a remote source")
CLICKHOUSE_TEST_MARKER = "eduintel_test_marker"
WAREHOUSE_DATABASES = {"ei_bronze", "ei_silver", "ei_gold", "ei_meta"}
PASSWORD = "correct-horse-battery-staple"


def _base_url() -> str:
    url = os.environ.get("EI_TEST_DATABASE_URL")
    if not url:
        pytest.exit("EI_TEST_DATABASE_URL is not set", returncode=2)
    return url


@pytest.fixture(scope="session")
def database_url() -> str:
    return make_url(_base_url()).set(database=TEST_DB).render_as_string(hide_password=False)


@pytest.fixture(scope="session")
async def _create_database(database_url: str) -> AsyncIterator[None]:
    admin = create_async_engine(_base_url(), isolation_level="AUTOCOMMIT")
    async with admin.connect() as conn:
        await conn.execute(text(f'DROP DATABASE IF EXISTS "{TEST_DB}" WITH (FORCE)'))
        await conn.execute(text(f'CREATE DATABASE "{TEST_DB}"'))
    await admin.dispose()

    cfg = Config(os.path.join(API_ROOT, "alembic.ini"))
    cfg.set_main_option("script_location", os.path.join(API_ROOT, "migrations"))
    cfg.attributes["database_url"] = database_url
    # Alembic env.py uses asyncio.run, so run it outside this event loop.
    await asyncio.to_thread(command.upgrade, cfg, "head")
    yield


@pytest.fixture(scope="session")
def store_dir() -> Iterator[Path]:
    path = Path(tempfile.mkdtemp(prefix="ei-test-store-"))
    yield path
    shutil.rmtree(path, ignore_errors=True)  # uploads and model artifacts of this run


def _guard_test_clickhouse(settings: Settings) -> None:
    """Refuse a ClickHouse server that holds warehouse databases but is not a test server.

    An empty server is marked as a test server on first use; a server that already has
    ``ei_*`` databases is accepted only if it carries the marker. An unreachable server is
    left alone (nothing can be written to it; ClickHouse tests fail on their own)."""
    from eduintel.modules.warehouse.clickhouse import get_client  # noqa: PLC0415

    try:
        client = get_client(settings)
    except Exception:
        return
    try:
        names = set(client.query("SELECT name FROM system.databases").result_columns[0])
        if CLICKHOUSE_TEST_MARKER in names:
            return
        if names & WAREHOUSE_DATABASES:
            pytest.exit(
                f"ClickHouse at {settings.clickhouse_host}:{settings.clickhouse_port} holds "
                "warehouse databases and is not a test server; refusing to run tests that "
                "write to it. Start docker-compose.test.yml (127.0.0.1:8125) instead.",
                returncode=2,
            )
        client.command(f"CREATE DATABASE IF NOT EXISTS {CLICKHOUSE_TEST_MARKER}")
    finally:
        client.close()


@pytest.fixture(scope="session")
def settings(database_url: str, store_dir: Path) -> Settings:
    settings = Settings(
        environment=Environment.TEST,
        database_url=SecretStr(database_url),
        jwt_secret=SecretStr("test-secret-" + "x" * 40),
        cookie_secure=False,
        clickhouse_host=os.environ.get("EI_TEST_CLICKHOUSE_HOST", "127.0.0.1"),
        clickhouse_port=int(os.environ.get("EI_TEST_CLICKHOUSE_PORT", "8125")),
        clickhouse_user=os.environ.get("EI_TEST_CLICKHOUSE_USER", "test"),
        clickhouse_password=SecretStr(os.environ.get("EI_TEST_CLICKHOUSE_PASSWORD", "test")),
        login_max_failed_attempts=3,
        object_store=ObjectStoreKind.LOCAL,
        local_store_path=str(store_dir),
        import_chunk_rows=700,
        code_version="test",
    )
    _guard_test_clickhouse(settings)
    return settings


@pytest.fixture(scope="session")
async def db(settings: Settings, _create_database: None) -> AsyncIterator[Database]:
    database = Database(settings.database_url.get_secret_value())
    yield database
    await database.dispose()


@pytest.fixture(scope="session")
def app(settings: Settings, db: Database) -> FastAPI:
    application = create_app(settings)
    application.state.db = db  # ASGITransport does not run lifespan
    application.state.object_store = LocalObjectStore(Path(settings.local_store_path))
    application.state.job_queue = RecordingQueue()
    application.state.rate_limiter = MemoryRateLimiter()
    application.state.usage_buffer = UsageBuffer()
    return application


class MemoryRateLimiter:
    """Same contract as RedisRateLimiter, per test process."""

    def __init__(self) -> None:
        self.counts: dict[uuid.UUID, int] = {}

    async def hit(self, key_id: uuid.UUID, limit: int) -> RateDecision:
        used = self.counts.get(key_id, 0) + 1
        self.counts[key_id] = used
        return RateDecision(used <= limit, limit, max(0, limit - used), 60)


class RecordingQueue:
    """Collects enqueued job IDs; tests run the pipeline explicitly."""

    def __init__(self) -> None:
        self.enqueued: list[uuid.UUID] = []

    async def enqueue_import(self, job_id: uuid.UUID) -> None:
        self.enqueued.append(job_id)

    async def enqueue_training(self, model_version_id: uuid.UUID) -> None:
        self.enqueued.append(model_version_id)

    async def enqueue_scheduled(self, run_id: uuid.UUID) -> None:
        self.enqueued.append(run_id)


@pytest.fixture
async def session(db: Database) -> AsyncIterator[AsyncSession]:
    async with db.sessionmaker() as s:
        yield s


@pytest.fixture
async def anon(app: FastAPI) -> AsyncIterator[AsyncClient]:
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        yield client


@dataclass
class AccountFixture:
    id: uuid.UUID
    email: str
    password: str
    mfa_secret: str | None

    def otp(self) -> str | None:
        return pyotp.TOTP(self.mfa_secret).now() if self.mfa_secret else None


MakeUser = Callable[..., Awaitable[AccountFixture]]
LoginAs = Callable[[AccountFixture], Awaitable[AsyncClient]]


@pytest.fixture
def make_user(db: Database) -> MakeUser:
    async def _make(
        *grants: tuple[Role, uuid.UUID | None], mfa: bool = False, active: bool = True
    ) -> AccountFixture:
        email = f"user-{uuid.uuid4().hex[:12]}@example.com"
        secret = pyotp.random_base32() if mfa else None
        async with db.sessionmaker() as s:
            user = User(
                id=uuid.uuid4(),
                email=email,
                display_name="Test User",
                password_hash=hash_password(PASSWORD),
                is_active=active,
                failed_login_count=0,
                mfa_secret=secret,
                mfa_enabled_at=datetime.now(UTC) if mfa else None,
            )
            for role, org_id in grants:
                user.role_assignments.append(
                    RoleAssignment(role=role.value, organization_id=org_id)
                )
            s.add(user)
            await s.commit()
        return AccountFixture(user.id, email, PASSWORD, secret)

    return _make


@pytest.fixture
def make_org(db: Database) -> Callable[[], Awaitable[uuid.UUID]]:
    async def _make() -> uuid.UUID:
        async with db.sessionmaker() as s:
            org = Organization(id=uuid.uuid4(), name="Org", slug=f"org-{uuid.uuid4().hex[:10]}")
            s.add(org)
            await s.commit()
            return org.id

    return _make


@pytest.fixture
async def login_as(app: FastAPI) -> AsyncIterator[LoginAs]:
    clients: list[AsyncClient] = []

    async def _login(user: AccountFixture) -> AsyncClient:
        client = AsyncClient(transport=ASGITransport(app=app), base_url="http://test")
        clients.append(client)
        body: dict[str, Any] = {"email": user.email, "password": user.password}
        otp = user.otp()
        if otp:
            body["otp"] = otp
        response = await client.post("/api/v1/auth/login", json=body)
        assert response.status_code == 200, response.text
        return client

    yield _login
    for client in clients:
        await client.aclose()
