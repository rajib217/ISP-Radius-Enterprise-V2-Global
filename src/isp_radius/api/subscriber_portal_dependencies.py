"""Reusable authenticated subscriber-portal request dependency."""
from __future__ import annotations

from fastapi import Depends, HTTPException, Request

from isp_radius.persistence.subscriber_portal_repository import (
    resolve_subscriber_portal_session,
)
from isp_radius.security.subscriber_portal_auth import hash_subscriber_portal_token


def create_subscriber_portal_session_dependency(database_dependency):
    """Resolve the portal cookie to a current, tenant-bound subscriber session."""
    def require_subscriber_portal_session(
        request: Request,
        connection=Depends(database_dependency),  # noqa: B008 - factory injects the app DB dependency
    ) -> dict[str, object]:
        raw_token = request.cookies.get("subscriber_portal_session")
        if not raw_token:
            raise HTTPException(status_code=401, detail="Subscriber sign-in required")
        try:
            token_hash = hash_subscriber_portal_token(raw_token)
            with connection.transaction():
                session = resolve_subscriber_portal_session(
                    connection, token_hash=token_hash,
                )
        except ValueError:
            session = None
        if session is None:
            raise HTTPException(
                status_code=401, detail="Subscriber session is invalid or expired",
            )
        return session

    return require_subscriber_portal_session
