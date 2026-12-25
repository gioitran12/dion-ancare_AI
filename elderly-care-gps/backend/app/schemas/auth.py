from datetime import datetime
from typing import Literal, Optional

from pydantic import BaseModel, Field


class LoginRequest(BaseModel):
    username: str = Field(..., min_length=1, max_length=64)
    password: str = Field(..., min_length=1, max_length=128)


class DemoRoleLoginRequest(BaseModel):
    role: Literal["caregiver", "elderly", "admin"]


class UserResponse(BaseModel):
    id: str
    username: str
    role: str
    is_active: bool
    created_at: datetime

    model_config = {"from_attributes": True}


class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    expires_in: int
    user: UserResponse


class WsTicketRequest(BaseModel):
    device_id: str = Field(..., min_length=1, max_length=64)


class WsTicketResponse(BaseModel):
    ticket: str
    expires_in: int
    device_id: str


class LogoutResponse(BaseModel):
    message: str
