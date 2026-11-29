from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field

EMAIL_PATTERN = r"^[^@\s]+@[^@\s]+\.[^@\s]+$"


class LoginRequest(BaseModel):
    email: str = Field(pattern=EMAIL_PATTERN, max_length=320)
    password: str = Field(min_length=1, max_length=200)


class UserRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    email: str
    display_name: str
    is_active: bool


class LoginResponse(BaseModel):
    token: str
    expires_at: datetime
    user: UserRead


class MembershipRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    workspace_id: str
    user_id: str
    role: str


class MemberCreateRequest(BaseModel):
    email: str = Field(pattern=EMAIL_PATTERN, max_length=320)
    display_name: str = Field(min_length=1, max_length=100)
    password: str = Field(min_length=8, max_length=200)
    role: str = Field(pattern="^(owner|editor|viewer)$")


class MeResponse(BaseModel):
    user: UserRead
    memberships: list[MembershipRead]
