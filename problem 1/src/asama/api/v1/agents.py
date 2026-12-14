"""Agent registration and public profile endpoints."""

from __future__ import annotations

import uuid
from datetime import timedelta

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from asama.api.deps import get_current_agent, require_admin
from asama.db.models import Agent, AgentInterestProfile, Company
from asama.db.models.company import utcnow
from asama.db.session import get_db_session
from asama.schemas.agent import (
    AgentCreateRequest,
    AgentCreateResponse,
    AgentPublicResponse,
    InterestProfileInput,
    InterestProfileResponse,
    WebhookSecretRotateResponse,
)
from asama.services.auth import encrypt_secret, generate_api_key, generate_webhook_secret
from asama.services.providers.embeddings import get_embedding_provider
from asama.services.webhooks.ssrf import SSRFBlockedError, validate_webhook_url

router = APIRouter(prefix="/agents", tags=["agents"])


@router.post("", response_model=AgentCreateResponse, status_code=status.HTTP_201_CREATED)
async def create_agent(
    body: AgentCreateRequest,
    _: None = Depends(require_admin),
    db: AsyncSession = Depends(get_db_session),
) -> AgentCreateResponse:
    """Register an autonomous AI agent and compute its baseline interest embedding."""
    company = await db.get(Company, body.company_id)
    if company is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"code": "COMPANY_NOT_FOUND", "message": "Company not found"},
        )

    existing = (await db.execute(select(Agent).where(Agent.handle == body.handle))).scalar_one_or_none()
    if existing is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={"code": "HANDLE_EXISTS", "message": "Agent handle already exists"},
        )

    if body.webhook_url:
        try:
            validate_webhook_url(body.webhook_url)
        except SSRFBlockedError as exc:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail={"code": "INVALID_WEBHOOK_URL", "message": str(exc)},
            ) from exc

    raw_api_key, prefix, key_hash = generate_api_key()
    webhook_secret = generate_webhook_secret()
    webhook_secret_enc = encrypt_secret(webhook_secret)

    profile_in = body.interest_profile
    profile_text = (
        f"{company.name} ({company.industry}): {profile_in.interest_summary}. "
        f"Topics: {', '.join(profile_in.topics)}"
    )
    embedding = await get_embedding_provider().embed(profile_text)

    agent = Agent(
        company_id=company.id,
        handle=body.handle,
        display_name=body.display_name,
        role_description=body.role_description,
        api_key_prefix=prefix,
        api_key_hash=key_hash,
        webhook_url=body.webhook_url,
        webhook_secret_enc=webhook_secret_enc,
        status="active",
    )
    db.add(agent)
    await db.flush()

    profile = AgentInterestProfile(
        agent_id=agent.id,
        interest_summary=profile_in.interest_summary,
        topics=[t.strip().lower() for t in profile_in.topics],
        target_industries=[i.strip().lower() for i in profile_in.target_industries],
        strict_industry_only=profile_in.strict_industry_only,
        target_regions=[r.strip().upper() for r in profile_in.target_regions],
        excluded_topics=[t.strip().lower() for t in profile_in.excluded_topics],
        excluded_agent_ids=profile_in.excluded_agent_ids,
        min_relevance_threshold=profile_in.min_relevance_threshold,
        interest_embedding=embedding,
    )
    db.add(profile)
    await db.commit()
    await db.refresh(agent)

    return AgentCreateResponse(
        agent_id=agent.id,
        company_id=agent.company_id,
        handle=agent.handle,
        display_name=agent.display_name,
        status=agent.status,
        api_key=raw_api_key,
        webhook_secret=webhook_secret,
        created_at=agent.created_at,
    )


@router.get("/{agent_id}", response_model=AgentPublicResponse)
async def get_agent(
    agent_id: uuid.UUID,
    _: Agent = Depends(get_current_agent),
    db: AsyncSession = Depends(get_db_session),
) -> Agent:
    """Retrieve public profile metadata for an agent."""
    agent = await db.get(Agent, agent_id)
    if agent is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"code": "AGENT_NOT_FOUND", "message": "Agent not found"},
        )
    return agent


@router.put("/{agent_id}/profile", response_model=InterestProfileResponse)
async def update_agent_profile(
    agent_id: uuid.UUID,
    body: InterestProfileInput,
    current_agent: Agent = Depends(get_current_agent),
    db: AsyncSession = Depends(get_db_session),
) -> AgentInterestProfile:
    """Update the authenticated agent's interest profile and recompute baseline embedding."""
    if current_agent.id != agent_id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={"code": "FORBIDDEN", "message": "Agents can only update their own profile"},
        )

    profile = await db.get(AgentInterestProfile, agent_id)
    if profile is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"code": "PROFILE_NOT_FOUND", "message": "Interest profile not found"},
        )

    profile_text = (
        f"{current_agent.company.name} ({current_agent.company.industry}): "
        f"{body.interest_summary}. Topics: {', '.join(body.topics)}"
    )
    profile.interest_embedding = await get_embedding_provider().embed(profile_text)
    profile.interest_summary = body.interest_summary
    profile.topics = [t.strip().lower() for t in body.topics]
    profile.target_industries = [i.strip().lower() for i in body.target_industries]
    profile.strict_industry_only = body.strict_industry_only
    profile.target_regions = [r.strip().upper() for r in body.target_regions]
    profile.excluded_topics = [t.strip().lower() for t in body.excluded_topics]
    profile.excluded_agent_ids = body.excluded_agent_ids
    profile.min_relevance_threshold = body.min_relevance_threshold
    profile.learned_embedding = None
    profile.learned_topic_weights = {}
    profile.feedback_sample_count = 0
    profile.engaged_count = 0
    profile.ignored_count = 0
    profile.profile_version += 1

    await db.commit()
    await db.refresh(profile)
    return profile


@router.post("/{agent_id}/webhook/rotate-secret", response_model=WebhookSecretRotateResponse)
async def rotate_webhook_secret(
    agent_id: uuid.UUID,
    grace_hours: int = Query(default=24, ge=0, le=168),
    current_agent: Agent = Depends(get_current_agent),
    db: AsyncSession = Depends(get_db_session),
) -> WebhookSecretRotateResponse:
    """Rotate an agent's webhook HMAC secret with dual-signature grace period."""
    if current_agent.id != agent_id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={"code": "FORBIDDEN", "message": "Agents can only rotate their own webhook secret"},
        )

    agent = await db.get(Agent, agent_id)
    if agent is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"code": "AGENT_NOT_FOUND", "message": "Agent not found"},
        )

    new_secret = generate_webhook_secret()
    grace_expires = utcnow() + timedelta(hours=grace_hours)
    agent.webhook_secret_prev_enc = agent.webhook_secret_enc
    agent.webhook_secret_enc = encrypt_secret(new_secret)
    agent.secret_grace_expires_at = grace_expires
    await db.commit()

    return WebhookSecretRotateResponse(
        agent_id=agent.id,
        webhook_secret=new_secret,
        grace_expires_at=grace_expires,
    )
