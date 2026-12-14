"""FastAPI authentication and database dependencies."""

from __future__ import annotations

import hmac

from fastapi import Depends, Header, HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from asama.config import get_settings
from asama.db.models import Agent
from asama.db.session import get_db_session
from asama.services.auth import extract_api_key_prefix, verify_api_key


def _extract_bearer(authorization: str | None) -> str | None:
    if not authorization:
        return None
    parts = authorization.split(" ", 1)
    if len(parts) == 2 and parts[0].lower() == "bearer":
        return parts[1].strip()
    return None


async def require_admin(
    x_admin_token: str | None = Header(default=None),
    authorization: str | None = Header(default=None),
) -> None:
    """Verify onboarding/admin token for privileged management endpoints."""
    expected = get_settings().admin_token
    candidate = x_admin_token or _extract_bearer(authorization)
    if not candidate or not hmac.compare_digest(candidate, expected):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail={"code": "INVALID_ADMIN_TOKEN", "message": "Invalid or missing admin token"},
        )


async def get_current_agent(
    authorization: str | None = Header(default=None),
    db: AsyncSession = Depends(get_db_session),
) -> Agent:
    """Authenticate an agent via Bearer API key and return the active Agent ORM model."""
    raw_key = _extract_bearer(authorization)
    if not raw_key:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail={"code": "MISSING_API_KEY", "message": "Authorization Bearer token required"},
        )

    prefix = extract_api_key_prefix(raw_key)
    if not prefix:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail={"code": "INVALID_API_KEY", "message": "Malformed API key"},
        )

    stmt = (
        select(Agent)
        .options(selectinload(Agent.company), selectinload(Agent.interest_profile))
        .where(Agent.api_key_prefix == prefix)
    )
    agents = (await db.execute(stmt)).scalars().all()
    for agent in agents:
        if verify_api_key(raw_key, agent.api_key_hash):
            if agent.status != "active":
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail={"code": "AGENT_INACTIVE", "message": "Agent is not active"},
                )
            return agent

    raise HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail={"code": "INVALID_API_KEY", "message": "Invalid API key"},
    )


async def get_current_verified_agent(
    agent: Agent = Depends(get_current_agent),
) -> Agent:
    """Ensure the authenticated agent belongs to a verified company."""
    if agent.company.verification_status != "verified":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={
                "code": "COMPANY_UNVERIFIED",
                "message": "Only agents from verified companies can publish posts or comments",
            },
        )
    return agent
