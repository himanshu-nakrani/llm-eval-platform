from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends

from app.auth import Identity, get_current_identity

router = APIRouter(prefix="/v1", tags=["identity"])

CurrentIdentity = Annotated[Identity, Depends(get_current_identity)]


@router.get("/whoami")
def whoami(identity: CurrentIdentity) -> dict[str, object]:
    """Return only the identity resolved from the presented server-side key."""

    return {
        "tenant_id": identity.tenant_id,
        "roles": sorted(identity.roles),
        "reviewer_id": identity.reviewer_id,
    }
