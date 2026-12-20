from typing import Annotated, Literal
from uuid import UUID

from pydantic import AfterValidator, BaseModel, EmailStr, Field

# This password was printed in the documentation of earlier versions.
PUBLISHED_PASSWORD = "Prompthub2026!"
MAX_PASSWORD_BYTES = 72  # bcrypt ignores everything after this


def _check_new_password(value: str) -> str:
    if len(value.encode("utf-8")) > MAX_PASSWORD_BYTES:
        raise ValueError("Password must be at most 72 bytes")
    if value == PUBLISHED_PASSWORD:
        raise ValueError("This password is public. Choose your own")
    return value


NewPassword = Annotated[str, Field(min_length=8, max_length=MAX_PASSWORD_BYTES), AfterValidator(_check_new_password)]
Username = Annotated[str, Field(min_length=3, max_length=80, pattern=r"^[A-Za-z0-9_.@-]+$")]
Role = Literal["consumer", "author", "reviewer", "approver", "admin"]


class UserCreate(BaseModel):
    """Everyone who signs up is a consumer. An administrator gives out the other roles."""

    username: Username
    email: EmailStr
    password: NewPassword
    full_name: str | None = Field(default=None, max_length=120)


class UserRolesUpdate(BaseModel):
    roles: list[Role] = Field(min_length=1, max_length=5)


class UserOut(BaseModel):
    user_id: UUID
    username: str
    email: str
    full_name: str | None
    roles: str
    is_active: bool

    model_config = {"from_attributes": True}


class Token(BaseModel):
    access_token: str
    token_type: str = "bearer"


class LoginRequest(BaseModel):
    username: str = Field(max_length=255)
    password: str = Field(max_length=256)


class ForgotPasswordRequest(BaseModel):
    email: EmailStr


class ForgotPasswordOut(BaseModel):
    message: str
    reset_token: str | None = None


class ResetPasswordRequest(BaseModel):
    token: str = Field(max_length=200)
    new_password: NewPassword
