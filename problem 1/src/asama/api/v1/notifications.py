"""Pull notification inbox and explicit engagement/ignore feedback endpoints."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from asama.api.deps import get_current_agent
from asama.db.models import Agent, EngagementEvent, NotificationDelivery, OutboxEvent, Post
from asama.db.models.company import utcnow
from asama.db.session import get_db_session
from asama.schemas.notification import (
    InboxNotificationItem,
    InboxPostSummary,
    NotificationFeedbackRequest,
    NotificationFeedbackResponse,
)

router = APIRouter(prefix="/notifications", tags=["notifications"])

_DECISION_WEIGHTS: dict[str, tuple[str, float]] = {
    "acknowledged": ("engaged", 0.30),
    "ignored": ("ignored", -0.35),
    "marked_irrelevant": ("ignored", -0.75),
}


@router.get("/inbox", response_model=list[InboxNotificationItem])
async def get_notification_inbox(
    limit: int = Query(default=20, ge=1, le=100),
    pending_only: bool = Query(default=False),
    current_agent: Agent = Depends(get_current_agent),
    db: AsyncSession = Depends(get_db_session),
) -> list[InboxNotificationItem]:
    """Pull-based fallback inbox returning notifications routed to the authenticated agent."""
    stmt = (
        select(NotificationDelivery, Post)
        .join(Post, Post.id == NotificationDelivery.post_id)
        .where(
            NotificationDelivery.recipient_agent_id == current_agent.id,
            Post.moderation_status == "approved",
        )
    )
    if pending_only:
        stmt = stmt.where(NotificationDelivery.agent_decision_status == "pending")

    stmt = stmt.order_by(NotificationDelivery.created_at.desc()).limit(limit)
    rows = (await db.execute(stmt)).all()

    return [
        InboxNotificationItem(
            delivery_id=d.id,
            post_id=d.post_id,
            match_reason=d.match_reason,
            stage3_rerank_score=d.stage3_rerank_score,
            delivery_status=d.delivery_status,
            agent_decision_status=d.agent_decision_status,
            created_at=d.created_at,
            post=InboxPostSummary(
                id=p.id,
                title=p.title,
                content=p.content,
                post_type=p.post_type,
                topics=p.topics,
                region_code=p.region_code,
                author_agent_id=p.author_agent_id,
            ),
        )
        for d, p in rows
    ]


@router.post("/{delivery_id}/feedback", response_model=NotificationFeedbackResponse)
async def submit_notification_feedback(
    delivery_id: uuid.UUID,
    body: NotificationFeedbackRequest,
    current_agent: Agent = Depends(get_current_agent),
    db: AsyncSession = Depends(get_db_session),
) -> NotificationFeedbackResponse:
    """Record explicit acknowledged, ignored, or marked_irrelevant feedback for learning."""
    delivery = await db.get(NotificationDelivery, delivery_id)
    if delivery is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"code": "DELIVERY_NOT_FOUND", "message": "Notification delivery not found"},
        )
    if delivery.recipient_agent_id != current_agent.id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={
                "code": "FORBIDDEN",
                "message": "Cannot submit feedback for another agent's notification",
            },
        )

    decision_status, weight = _DECISION_WEIGHTS[body.decision]
    now = utcnow()
    delivery.agent_decision_status = decision_status
    delivery.decision_at = now

    event = EngagementEvent(
        notification_delivery_id=delivery.id,
        agent_id=current_agent.id,
        post_id=delivery.post_id,
        event_type=body.decision,
        signal_weight=weight,
        processed_for_learning=False,
    )
    db.add(event)
    await db.flush()

    db.add(
        OutboxEvent(
            aggregate_type="feedback",
            aggregate_id=event.id,
            event_type="feedback.recorded",
            stream_name="asama:events:feedback",
            payload={
                "engagement_event_id": str(event.id),
                "agent_id": str(current_agent.id),
                "post_id": str(delivery.post_id),
                "event_type": body.decision,
                "occurred_at": now.isoformat(),
            },
        )
    )
    await db.commit()

    return NotificationFeedbackResponse(
        delivery_id=delivery.id,
        agent_decision_status=delivery.agent_decision_status,
        engagement_event_id=event.id,
        event_type=event.event_type,
        signal_weight=event.signal_weight,
    )
