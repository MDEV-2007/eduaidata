"""Import every ORM model so SQLAlchemy can resolve cross-module foreign keys.

Entry points that do not import the API routers (worker, CLI, Alembic) import this.
"""

from eduintel.modules.api_keys.models import ApiKey, ApiUsageDaily
from eduintel.modules.audit.models import AuditLog
from eduintel.modules.data_sources.models import DataContract, DataSource, DimensionLabel
from eduintel.modules.datasets.models import Dataset, DatasetVersion
from eduintel.modules.identity.models import RoleAssignment, User, UserSession
from eduintel.modules.ingestion.models import ImportJob
from eduintel.modules.ml.models import ItemCalibration, ModelVersion
from eduintel.modules.organizations.models import Organization
from eduintel.modules.research.models import ExportRequest, ResearchAnalysis, ResearchProject
from eduintel.modules.sync.models import SyncState

__all__ = [
    "ApiKey",
    "ApiUsageDaily",
    "AuditLog",
    "DataContract",
    "DataSource",
    "Dataset",
    "DatasetVersion",
    "DimensionLabel",
    "ExportRequest",
    "ImportJob",
    "ItemCalibration",
    "ModelVersion",
    "Organization",
    "ResearchAnalysis",
    "ResearchProject",
    "RoleAssignment",
    "SyncState",
    "User",
    "UserSession",
]
