from __future__ import annotations

import uuid
from datetime import datetime

from pydantic import BaseModel, ConfigDict, EmailStr, Field

from eduintel.modules.identity.rbac import Role


class LoginRequest(BaseModel):
    # Plain string: login must not leak validation differences between addresses.
    email: str = Field(min_length=3, max_length=320)
    password: str = Field(min_length=1, max_length=256)
    otp: str | None = Field(default=None, min_length=6, max_length=8)


class RoleGrantOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    role: Role
    organization_id: uuid.UUID | None


class UserOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    email: str
    display_name: str
    is_active: bool
    mfa_enabled: bool
    last_login_at: datetime | None
    created_at: datetime
    role_assignments: list[RoleGrantOut]


class MeOut(BaseModel):
    user: UserOut
    permissions: list[str]
    mfa_verified: bool
    mfa_enrollment_required: bool


class SessionOut(BaseModel):
    access_expires_at: datetime
    me: MeOut | None = None


class PasswordChangeRequest(BaseModel):
    current_password: str = Field(min_length=1, max_length=256)
    new_password: str = Field(min_length=12, max_length=256)


class MfaSetupOut(BaseModel):
    provisioning_uri: str


class MfaEnableRequest(BaseModel):
    otp: str = Field(min_length=6, max_length=8)


class UserCreateRequest(BaseModel):
    email: EmailStr
    display_name: str = Field(min_length=1, max_length=120)
    password: str = Field(min_length=12, max_length=256)
    role: Role
    organization_id: uuid.UUID | None = None


class RoleAssignRequest(BaseModel):
    role: Role
    organization_id: uuid.UUID | None = None
