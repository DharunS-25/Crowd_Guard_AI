"""MVP owner-principal dependency for the trusted-network deployment mode."""

import os

from fastapi import Header, HTTPException


def get_owner_id(x_owner_id: str | None = Header(default=None, alias="X-Owner-ID")) -> str:
    """Resolve one configured operator; caller-provided tenant IDs are never trusted.

    Multi-user authentication is deferred. A trusted reverse proxy may send the
    configured value as a consistency check, but cannot select an arbitrary
    owner by changing this header.
    """

    configured_owner = os.getenv("CROWDGUARD_OPERATOR_OWNER_ID", "local-operator").strip()
    if not configured_owner:
        raise HTTPException(status_code=503, detail="Operator principal is not configured")
    if x_owner_id is not None and x_owner_id.strip() != configured_owner:
        raise HTTPException(status_code=401, detail="Owner principal is not authorized")
    return configured_owner
