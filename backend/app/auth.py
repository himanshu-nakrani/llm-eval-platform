from __future__ import annotations

import hashlib
import hmac
from dataclasses import dataclass
from typing import Any, Callable, TypeVar

from fastapi import Depends, Header, Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import Settings, get_settings
from app.errors import APIError
from app.models import Base


@dataclass(frozen=True, slots=True)
class Identity:
    tenant_id: str
    roles: frozenset[str]
    reviewer_id: str

    def has_role(self, role: str) -> bool:
        return role in self.roles


def _reviewer_id(tenant_id: str, api_key: str) -> str:
    digest = hashlib.sha256(f"{tenant_id}\0{api_key}".encode()).hexdigest()[:24]
    return f"reviewer_{digest}"


def authenticate_api_key(api_key: str, settings: Settings) -> Identity | None:
    """Resolve identity exclusively from server configuration."""

    for configured_key, entry in settings.api_key_entries.items():
        if hmac.compare_digest(api_key.encode(), configured_key.encode()):
            return Identity(
                tenant_id=entry.tenant_id,
                roles=entry.roles,
                reviewer_id=_reviewer_id(entry.tenant_id, configured_key),
            )
    return None


async def get_current_identity(
    request: Request,
    x_api_key: str | None = Header(default=None, alias="X-API-Key"),
    settings: Settings = Depends(get_settings),
) -> Identity:
    if not x_api_key:
        raise APIError(401, "unauthorized", "Missing or invalid API key")
    identity = authenticate_api_key(x_api_key, settings)
    if identity is None:
        raise APIError(401, "unauthorized", "Missing or invalid API key")
    request.state.identity = identity
    return identity


def require_roles(*roles: str) -> Callable[..., Identity]:
    """Build a dependency requiring at least one server-resolved role."""

    async def dependency(identity: Identity = Depends(get_current_identity)) -> Identity:
        if not any(identity.has_role(role) for role in roles):
            raise APIError(403, "forbidden", "Required role is missing")
        return identity

    return dependency


ModelT = TypeVar("ModelT", bound=Base)


def tenant_query(model: type[ModelT], identity: Identity) -> Any:
    """Start every tenant-owned query with a server-resolved tenant predicate."""

    return select(model).where(model.tenant_id == identity.tenant_id)


def get_tenant_object(
    session: Session,
    model: type[ModelT],
    identity: Identity,
    **filters: Any,
) -> ModelT:
    """Fetch by tenant-scoped keys, returning 404 for missing or cross-tenant rows."""

    if "tenant_id" in filters:
        raise ValueError("tenant_id is resolved from Identity, not query filters")
    statement = tenant_query(model, identity)
    for field, value in filters.items():
        statement = statement.where(getattr(model, field) == value)
    instance = session.scalar(statement)
    if instance is None or instance.tenant_id != identity.tenant_id:
        raise APIError(404, "not_found", "Resource not found")
    return instance
