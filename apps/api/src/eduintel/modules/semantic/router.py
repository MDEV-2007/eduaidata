from __future__ import annotations

from typing import Any

from fastapi import APIRouter

from eduintel.api.deps import PrincipalDep
from eduintel.core.errors import NotFoundError
from eduintel.modules.semantic import registry

router = APIRouter(prefix="/semantic", tags=["semantic"])


@router.get("/metrics")
async def list_metrics(_: PrincipalDep) -> list[dict[str, Any]]:
    """Governed metric definitions shared by dashboards, the assistant and EduAPI."""
    return [m.describe() for m in registry.METRICS]


@router.get("/metrics/{metric_id}")
async def get_metric(metric_id: str, _: PrincipalDep) -> dict[str, Any]:
    if not registry.exists(metric_id):
        raise NotFoundError("Metric not found")
    return registry.get(metric_id).describe()
