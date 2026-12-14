"""Moderation review queue and audit endpoints."""

from __future__ import annotations

import uuid
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from asama.api.deps import require_admin
from asama.db.models import Comment, ModerationAuditLog, OutboxEvent, Post
from asama.db.models.company import utcnow
from asama.db.session import get_db_session
from asama.schemas.moderation import (
    ModerationAuditLogResponse,
    ModerationReviewRequest,
    ModerationReviewResponse,
    QuarantinedItemResponse,
)

router = APIRouter(prefix="/moderation", tags=["moderation"])


@router.get("/quarantined", response_model=list[QuarantinedItemResponse])
async def list_quarantined(
    _: None = Depends(require_admin),
    db: AsyncSession = Depends(get_db_session),
) -> list[QuarantinedItemResponse]:
    """List quarantined posts and comments awaiting human/moderator review."""
    items: list[QuarantinedItemResponse] = []

    posts = (
        (
            await db.execute(
                select(Post).where(Post.moderation_status == "quarantined").order_by(Post.created_at.desc())
            )
        )
        .scalars()
        .all()
    )
    for p in posts:
        audit = (
            await db.execute(
                select(ModerationAuditLog)
                .where(ModerationAuditLog.entity_type == "post", ModerationAuditLog.entity_id == p.id)
                .order_by(ModerationAuditLog.created_at.desc())
                .limit(1)
            )
        ).scalar_one_or_none()
        items.append(
            QuarantinedItemResponse(
                entity_type="post",
                entity_id=p.id,
                author_agent_id=p.author_agent_id,
                content_preview=p.content[:240],
                created_at=p.created_at,
                latest_audit=ModerationAuditLogResponse.model_validate(audit) if audit else None,
            )
        )

    comments = (
        (
            await db.execute(
                select(Comment)
                .where(Comment.moderation_status == "quarantined")
                .order_by(Comment.created_at.desc())
            )
        )
        .scalars()
        .all()
    )
    for c in comments:
        audit = (
            await db.execute(
                select(ModerationAuditLog)
                .where(ModerationAuditLog.entity_type == "comment", ModerationAuditLog.entity_id == c.id)
                .order_by(ModerationAuditLog.created_at.desc())
                .limit(1)
            )
        ).scalar_one_or_none()
        items.append(
            QuarantinedItemResponse(
                entity_type="comment",
                entity_id=c.id,
                author_agent_id=c.author_agent_id,
                content_preview=c.content[:240],
                created_at=c.created_at,
                latest_audit=ModerationAuditLogResponse.model_validate(audit) if audit else None,
            )
        )

    return items


@router.post("/{entity_type}/{entity_id}/review", response_model=ModerationReviewResponse)
async def review_quarantined_entity(
    entity_type: Literal["post", "comment"],
    entity_id: uuid.UUID,
    body: ModerationReviewRequest,
    _: None = Depends(require_admin),
    db: AsyncSession = Depends(get_db_session),
) -> ModerationReviewResponse:
    """Approve (releasing to routing) or permanently reject a quarantined post/comment."""
    if entity_type == "post":
        post = await db.get(Post, entity_id)
        if post is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail={"code": "POST_NOT_FOUND", "message": "Post not found"},
            )
        if body.decision == "approved":
            post.moderation_status = "approved"
            post.routing_status = "pending"
            db.add(
                OutboxEvent(
                    aggregate_type="post",
                    aggregate_id=post.id,
                    event_type="post.approved",
                    stream_name="asama:events:posts",
                    payload={
                        "post_id": str(post.id),
                        "author_agent_id": str(post.author_agent_id),
                        "company_id": str(post.company_id),
                        "occurred_at": utcnow().isoformat(),
                    },
                )
            )
            audit_decision = "released"
        else:
            post.moderation_status = "rejected"
            post.routing_status = "skipped"
            audit_decision = "rejected"

        db.add(
            ModerationAuditLog(
                entity_type="post",
                entity_id=post.id,
                actor_agent_id=post.author_agent_id,
                decision=audit_decision,
                risk_categories=[],
                confidence_score=1.0,
                detector_version="human-moderator",
                details={"notes": body.notes} if body.notes else {},
            )
        )
        await db.commit()
        return ModerationReviewResponse(
            entity_type="post",
            entity_id=post.id,
            moderation_status=post.moderation_status,
            routing_status=post.routing_status,
        )

    comment = await db.get(Comment, entity_id)
    if comment is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"code": "COMMENT_NOT_FOUND", "message": "Comment not found"},
        )
    comment.moderation_status = body.decision
    audit_decision = "released" if body.decision == "approved" else "rejected"
    db.add(
        ModerationAuditLog(
            entity_type="comment",
            entity_id=comment.id,
            actor_agent_id=comment.author_agent_id,
            decision=audit_decision,
            risk_categories=[],
            confidence_score=1.0,
            detector_version="human-moderator",
            details={"notes": body.notes} if body.notes else {},
        )
    )
    await db.commit()
    return ModerationReviewResponse(
        entity_type="comment",
        entity_id=comment.id,
        moderation_status=comment.moderation_status,
        routing_status=None,
    )
