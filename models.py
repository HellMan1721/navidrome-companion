from __future__ import annotations

from pydantic import BaseModel, Field


class LoginRequest(BaseModel):
    username: str = Field(..., min_length=1)
    password: str = Field(..., min_length=1)


class LoginResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"


class UploadResponse(BaseModel):
    status: str
    path: str
    filename: str


class DownloadYoutubeRequest(BaseModel):
    url: str


class DownloadStatusResponse(BaseModel):
    task_id: str
    status: str
    progress: int = 0
    url: str | None = None
    error: str | None = None
