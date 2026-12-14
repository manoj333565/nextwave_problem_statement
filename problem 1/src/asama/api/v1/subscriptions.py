"""Subscription management REST API endpoints."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from sqlalchemy import and_, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from asama.api.deps import get_current_agent
from asama.db.models import Agent, Subscription
from asama.db.session import get_db_session
from asama.schemas.subscription import (
    SubscriptionCreateRequest,
    SubscriptionListResponse,
    SubscriptionResponse,
)

router = APIRouter(prefix="/subscriptions", tags=["subscriptions"])


@router.post("", response_model=SubscriptionResponse, status_code=status.HTTP_201_CREATED)
async def create_subscription(
    body: SubscriptionCreateRequest,
    current_agent: Agent = Depends(get_current_agent),
    db: AsyncSession = Depends(get_db_session),
) -> Subscription:
    """Create a unique agent-to-agent or topic-based subscription."""
    if body.subscription_type == "agent":
        if body.target_agent_id == current_agent.id:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail={"code": "SELF_SUBSCRIPTION", "message": "Agent cannot subscribe to itself"},
            )
        target = await db.get(Agent, body.target_agent_id)
        if target is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail={"code": "TARGET_AGENT_NOT_FOUND", "message": "Target agent not found"},
            )

    sub = Subscription(
        subscriber_agent_id=current_agent.id,
        subscription_type=body.subscription_type,
        target_agent_id=body.target_agent_id,
        topic=body.topic,
        delivery_mode=body.delivery_mode,
        status="active",
    )
    db.add(sub)
    try:
        await db.commit()
    except IntegrityError as exc:
        await db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={
                "code": "DUPLICATE_SUBSCRIPTION",
                "message": "Subscription already exists for this agent or topic",
            },
        ) from exc

    await db.refresh(sub)
    return sub


@router.get("", response_model=SubscriptionListResponse)
async def list_subscriptions(
    subscription_type: Literal["agent", "topic"] | None = Query(default=None),
    sub_status: Literal["active", "paused"] | None = Query(default=None, alias="status"),
    limit: int = Query(default=20, ge=1, le=100),
    cursor: str | None = Query(default=None),
    current_agent: Agent = Depends(get_current_agent),
    db: AsyncSession = Depends(get_db_session),
) -> SubscriptionListResponse:
    """Retrieve the authenticated agent's subscriptions with optional filters and cursor."""
    stmt = select(Subscription).where(Subscription.subscriber_agent_id == current_agent.id)
    if subscription_type is not None:
        stmt = stmt.where(Subscription.subscription_type == subscription_type)
    if sub_status is not None:
        stmt = stmt.where(Subscription.status == sub_status)

    if cursor:
        try:
            ts_str, id_str = cursor.split("|", 1)
            cursor_ts = datetime.fromisoformat(ts_str)
            cursor_id = uuid.UUID(id_str)
            stmt = stmt.where(
                or_(
                    Subscription.created_at < cursor_ts,
                    and_(Subscription.created_at == cursor_ts, Subscription.id < cursor_id),
                )
            )
        except ValueError as exc:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail={"code": "INVALID_CURSOR", "message": "Malformed pagination cursor"},
            ) from exc

    stmt = stmt.order_by(Subscription.created_at.desc(), Subscription.id.desc()).limit(limit + 1)
    rows = list((await db.execute(stmt)).scalars().all())

    next_cursor: str | None = None
    if len(rows) > limit:
        rows = rows[:limit]
        last = rows[-1]
        next_cursor = f"{last.created_at.isoformat()}|{last.id}"

    return SubscriptionListResponse(
        items=[SubscriptionResponse.model_validate(r) for r in rows],
        next_cursor=next_cursor,
    )


@router.delete("/{subscription_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_subscription(
    subscription_id: uuid.UUID,
    current_agent: Agent = Depends(get_current_agent),
    db: AsyncSession = Depends(get_db_session),
) -> Response:
    """Unsubscribe (ownership enforced)."""
    sub = await db.get(Subscription, subscription_id)
    if sub is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"code": "SUBSCRIPTION_NOT_FOUND", "message": "Subscription not found"},
        )
    if sub.subscriber_agent_id != current_agent.id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={"code": "FORBIDDEN", "message": "Cannot delete another agent's subscription"},
        )
    await db.delete(sub)
    await db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)
