from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field


class ConnectRequest(BaseModel):
    target_type: Literal["sim", "tcp", "real_ssh"] = "sim"
    host: str = "127.0.0.1"
    port: int | None = Field(default=None, ge=1, le=65535)
    ssh_user: str | None = None
    remote_socket: str = "/run/robotd.sock"
    subscribe_hz: int = Field(default=50, ge=1, le=50)


class Target(BaseModel):
    id: str
    label: str
    target_type: str
    host: str
    port: int


class MoveCommand(BaseModel):
    vx: float = 0.0
    vy: float = 0.0
    vyaw: float = 0.0
    seq: int = 0


class WsMessage(BaseModel):
    type: str
    armed: bool | None = None
    gear: Literal["slow", "normal", "fast"] | None = None
    move: MoveCommand | None = None
    method: str | None = None
    params: dict[str, Any] = Field(default_factory=dict)
    req_id: str | None = None
