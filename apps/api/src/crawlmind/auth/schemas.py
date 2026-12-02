"""Public account, session, and administrative schemas."""

from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import (
    BaseModel,
    ConfigDict,
    EmailStr,
    Field,
    SecretStr,
    StringConstraints,
    field_validator,
)

Theme = Literal["system", "light", "dark"]
Role = Literal["user", "admin"]
DisplayName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]
Password = Annotated[SecretStr, Field(min_length=1, max_length=256)]


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Login(Input):
    email: EmailStr
    password: Password


class Registration(Login):
    display_name: DisplayName


class PasswordChange(Input):
    current_password: Password
    new_password: Password


class ProfilePatch(Input):
    display_name: DisplayName | None = None
    theme: Theme | None = None
    timezone: Annotated[str, Field(min_length=1, max_length=100)] | None = None

    @field_validator("timezone")
    @classmethod
    def iana_timezone(cls, value: str | None) -> str | None:
        if value is not None:
            try:
                ZoneInfo(value)
            except (ZoneInfoNotFoundError, ValueError) as exc:
                raise ValueError("choose a valid IANA timezone") from exc
        return value


class AdminPatch(Input):
    role: Role | None = None
    is_active: bool | None = None


class UserView(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    email: EmailStr
    display_name: str
    role: Role
    is_active: bool
    theme: Theme
    timezone: str
    created_at: datetime
    updated_at: datetime
    last_login_at: datetime | None


class UserPage(BaseModel):
    items: list[UserView]
    total: int
    page: int
    page_size: int


class SessionView(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    created_at: datetime
    last_seen_at: datetime
    expires_at: datetime
    revoked_at: datetime | None
    current: bool = False


class AuditView(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    actor_user_id: UUID | None
    action: str
    resource_type: str
    resource_id: UUID | None
    outcome: str
    correlation_id: str | None
    created_at: datetime


class AuditPage(BaseModel):
    items: list[AuditView]
    total: int
    page: int
    page_size: int


class AuthenticationOptions(BaseModel):
    registration_enabled: bool
    minimum_password_length: int
