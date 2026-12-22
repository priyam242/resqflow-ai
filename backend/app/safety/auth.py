"""Server-side authentication dependency for Operations Console routes."""

from __future__ import annotations

import secrets

from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPBasic, HTTPBasicCredentials

from ..config import get_settings

_http_basic = HTTPBasic(auto_error=False)


def require_ops_auth(
    credentials: HTTPBasicCredentials | None = Depends(_http_basic),
) -> str:
    """Enforce constant-time HTTP Basic authentication for /api/ops/* routes.

    Fails closed (HTTP 503) if OPS_USERNAME or OPS_PASSWORD is not configured.
    Rejects missing or invalid credentials with HTTP 401.
    """
    settings = get_settings()
    expected_user = settings.OPS_USERNAME.strip()
    expected_pass = settings.OPS_PASSWORD.strip()
    if not expected_user or not expected_pass:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Operations credentials are not configured.",
        )

    if credentials is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Operations authentication required.",
            headers={"WWW-Authenticate": "Basic"},
        )

    user_ok = secrets.compare_digest(
        credentials.username.encode("utf-8"),
        expected_user.encode("utf-8"),
    )
    pass_ok = secrets.compare_digest(
        credentials.password.encode("utf-8"),
        expected_pass.encode("utf-8"),
    )
    if not (user_ok and pass_ok):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid operations credentials.",
            headers={"WWW-Authenticate": "Basic"},
        )

    return credentials.username
