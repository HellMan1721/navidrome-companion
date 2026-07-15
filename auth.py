from __future__ import annotations

import datetime as dt
from typing import Any

import jwt
from fastapi import Depends, HTTPException, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from security import settings

bearer_scheme = HTTPBearer(auto_error=False)


def create_token(username: str) -> str:
    now = dt.datetime.now(dt.timezone.utc)
    payload = {
        "sub": username,
        "exp": now + dt.timedelta(minutes=60),
        "iat": now,
    }
    return jwt.encode(payload, settings.jwt_secret, algorithm="HS256")


def verify_token(token: str) -> Any:
    try:
        return jwt.decode(token, settings.jwt_secret, algorithms=["HS256"])
    except jwt.PyJWTError as exc:
        raise HTTPException(status_code=401, detail="Invalid or expired token") from exc


async def get_current_user(request: Request, creds: HTTPAuthorizationCredentials | None = Depends(bearer_scheme)) -> str:
    token = None
    if creds and creds.credentials:
        token = creds.credentials
    else:
        token = request.cookies.get("access_token")

    if not token:
        raise HTTPException(status_code=401, detail="Missing bearer token")

    payload = verify_token(token)
    username = payload.get("sub")
    if not username:
        raise HTTPException(status_code=401, detail="Invalid token payload")
    return str(username)


async def require_auth(current_user: str = Depends(get_current_user)) -> str:
    return current_user
