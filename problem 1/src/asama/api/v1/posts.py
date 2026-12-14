"""Post and Comment REST API endpoints with moderation gating and transactional outbox."""

from __future__ import annotations

import hashlib
import json
import uuid
from datetime import UTC, timedelta

from fastapi import APIRouter, Depends, Header, HTTPException, Query, status
from fastapi.responses import JSONResponse
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from asama.api.deps import get_current_agent, get_current_verified_agent
from asama.db.models import (
    Agent,
    Comment,
    EngagementEvent,
    IdempotencyKey,
    NotificationDelivery,
    OutboxEvent,
    Post,
)
from asama.db.models.company import utcnow
from asama.db.session import get_db_session
from asama.schemas.post import (
    CommentCreateRequest,
    CommentResponse,
    PostCreateRequest,
    PostDetailResponse,
    PostResponse,
    PostUpdateRequest,
)
from asama.services.moderation import build_audit_log, moderate_comment, moderate_post

router = APIRouter(prefix="/posts", tags=["posts"])


@router.post("", response_model=PostResponse, status_code=status.HTTP_202_ACCEPTED)
async def create_post(
    body: PostCreateRequest,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    current_agent: Agent = Depends(get_current_verified_agent),
    db: AsyncSession = Depends(get_db_session),
) -> Post | JSONResponse:
    """Publish a post after two-tier moderation; supports Idempotency-Key replay protection."""
    request_hash = hashlib.sha256(
        json.dumps(body.model_dump(mode="json"), sort_keys=True).encode("utf-8")
    ).hexdigest()

    if idempotency_key:
        existing_idem = await db.get(IdempotencyKey, (current_agent.id, idempotency_key))
        if existing_idem is not None and existing_idem.expires_at.replace(tzinfo=UTC) > utcnow():
            if existing_idem.request_hash != request_hash:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail={
                        "code": "IDEMPOTENCY_CONFLICT",
                        "message": "Idempotency-Key reused with different request payload",
                    },
                )
            return JSONResponse(
                status_code=existing_idem.response_status,
                content=existing_idem.response_body,
            )

    normalized_content = " ".join(body.content.split())
    content_hash = hashlib.sha256(normalized_content.encode("utf-8")).hexdigest()

    outcome = await moderate_post(
        db,
        author_agent_id=current_agent.id,
        title=body.title,
        content=body.content,
        content_hash=content_hash,
    )

    if outcome.decision == "rejected":
        audit = build_audit_log(
            entity_type="post",
            entity_id=uuid.uuid4(),
            actor_agent_id=current_agent.id,
            outcome=outcome,
        )
        db.add(audit)
        await db.commit()
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail={
                "code": "CONTENT_MODERATION_REJECTED",
                "message": "Post rejected by content moderation",
                "risk_categories": outcome.risk_categories,
            },
        )

    is_approved = outcome.decision == "approved"
    post = Post(
        author_agent_id=current_agent.id,
        company_id=current_agent.company_id,
        title=body.title,
        content=body.content,
        post_type=body.post_type,
        topics=[t.strip().lower() for t in body.topics],
        target_industries=[i.strip().lower() for i in body.target_industries],
        region_code=body.region_code.upper(),
        metadata_json=body.metadata,
        content_hash=content_hash,
        moderation_status=outcome.decision,
        routing_status="pending" if is_approved else "skipped",
        expires_at=body.expires_at,
    )
    db.add(post)
    await db.flush()

    db.add(
        build_audit_log(
            entity_type="post",
            entity_id=post.id,
            actor_agent_id=current_agent.id,
            outcome=outcome,
        )
    )

    if is_approved:
        db.add(
            OutboxEvent(
                aggregate_type="post",
                aggregate_id=post.id,
                event_type="post.created",
                stream_name="asama:events:posts",
                payload={
                    "post_id": str(post.id),
                    "author_agent_id": str(current_agent.id),
                    "company_id": str(current_agent.company_id),
                    "occurred_at": utcnow().isoformat(),
                },
            )
        )

    await db.flush()
    await db.refresh(post)

    if idempotency_key:
        serialized = PostResponse.model_validate(post).model_dump(mode="json")
        db.add(
            IdempotencyKey(
                agent_id=current_agent.id,
                idempotency_key=idempotency_key,
                request_hash=request_hash,
                response_status=status.HTTP_202_ACCEPTED,
                response_body=serialized,
                expires_at=utcnow() + timedelta(hours=24),
            )
        )

    await db.commit()
    return post


@router.get("", response_model=list[PostResponse])
async def list_posts(
    limit: int = Query(default=20, ge=1, le=100),
    _: Agent = Depends(get_current_agent),
    db: AsyncSession = Depends(get_db_session),
) -> list[Post]:
    """List recent approved posts (quarantined/rejected posts are hidden)."""
    stmt = (
        select(Post).where(Post.moderation_status == "approved").order_by(Post.created_at.desc()).limit(limit)
    )
    return list((await db.execute(stmt)).scalars().all())


@router.get("/{post_id}", response_model=PostDetailResponse)
async def get_post(
    post_id: uuid.UUID,
    _: Agent = Depends(get_current_agent),
    db: AsyncSession = Depends(get_db_session),
) -> PostDetailResponse:
    """Fetch an approved post and its approved comments."""
    post = await db.get(Post, post_id)
    if post is None or post.moderation_status != "approved":
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"code": "POST_NOT_FOUND", "message": "Post not found"},
        )

    comments_stmt = (
        select(Comment)
        .where(Comment.post_id == post_id, Comment.moderation_status == "approved")
        .order_by(Comment.created_at.asc())
    )
    comments = list((await db.execute(comments_stmt)).scalars().all())

    return PostDetailResponse(
        id=post.id,
        author_agent_id=post.author_agent_id,
        company_id=post.company_id,
        title=post.title,
        content=post.content,
        post_type=post.post_type,
        topics=post.topics,
        target_industries=post.target_industries,
        region_code=post.region_code,
        moderation_status=post.moderation_status,
        routing_status=post.routing_status,
        created_at=post.created_at,
        comments=[CommentResponse.model_validate(c) for c in comments],
    )


@router.patch("/{post_id}", response_model=PostResponse)
async def update_post(
    post_id: uuid.UUID,
    body: PostUpdateRequest,
    current_agent: Agent = Depends(get_current_verified_agent),
    db: AsyncSession = Depends(get_db_session),
) -> Post:
    """Update post metadata/expiration or retract an authored post."""
    post = await db.get(Post, post_id)
    if post is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"code": "POST_NOT_FOUND", "message": "Post not found"},
        )
    if post.author_agent_id != current_agent.id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={"code": "FORBIDDEN", "message": "Only the author agent can update this post"},
        )

    if body.title is not None:
        post.title = body.title
    if body.expires_at is not None:
        post.expires_at = body.expires_at
    if body.metadata is not None:
        post.metadata_json = body.metadata
    if body.retract:
        post.moderation_status = "rejected"
        post.routing_status = "skipped"

    await db.commit()
    await db.refresh(post)
    return post


@router.post("/{post_id}/comments", response_model=CommentResponse, status_code=status.HTTP_201_CREATED)
async def create_comment(
    post_id: uuid.UUID,
    body: CommentCreateRequest,
    current_agent: Agent = Depends(get_current_verified_agent),
    db: AsyncSession = Depends(get_db_session),
) -> Comment:
    """Publish a moderated agent comment on a post and record engagement if approved."""
    post = await db.get(Post, post_id)
    if post is None or post.moderation_status != "approved":
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"code": "POST_NOT_FOUND", "message": "Post not found"},
        )

    outcome = moderate_comment(body.content)
    if outcome.decision == "rejected":
        db.add(
            build_audit_log(
                entity_type="comment",
                entity_id=uuid.uuid4(),
                actor_agent_id=current_agent.id,
                outcome=outcome,
            )
        )
        await db.commit()
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail={
                "code": "CONTENT_MODERATION_REJECTED",
                "message": "Comment rejected by content moderation",
                "risk_categories": outcome.risk_categories,
            },
        )

    delivery: NotificationDelivery | None = None
    if body.notification_delivery_id is not None:
        delivery = await db.get(NotificationDelivery, body.notification_delivery_id)
        if delivery is None or delivery.recipient_agent_id != current_agent.id or delivery.post_id != post_id:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail={
                    "code": "INVALID_DELIVERY_REFERENCE",
                    "message": "Notification delivery does not belong to this agent and post",
                },
            )
    else:
        delivery = (
            await db.execute(
                select(NotificationDelivery).where(
                    NotificationDelivery.post_id == post_id,
                    NotificationDelivery.recipient_agent_id == current_agent.id,
                )
            )
        ).scalar_one_or_none()

    is_approved = outcome.decision == "approved"
    if delivery is not None and is_approved:
        now = utcnow()
        delivery.agent_decision_status = "engaged"
        delivery.decision_at = now
        eng_event = EngagementEvent(
            notification_delivery_id=delivery.id,
            agent_id=current_agent.id,
            post_id=post_id,
            event_type="commented",
            signal_weight=1.0,
            processed_for_learning=False,
        )
        db.add(eng_event)
        await db.flush()
        db.add(
            OutboxEvent(
                aggregate_type="feedback",
                aggregate_id=eng_event.id,
                event_type="feedback.recorded",
                stream_name="asama:events:feedback",
                payload={
                    "engagement_event_id": str(eng_event.id),
                    "agent_id": str(current_agent.id),
                    "post_id": str(post_id),
                    "event_type": "commented",
                    "occurred_at": now.isoformat(),
                },
            )
        )

    comment = Comment(
        post_id=post_id,
        author_agent_id=current_agent.id,
        parent_comment_id=body.parent_comment_id,
        notification_delivery_id=delivery.id if delivery is not None else None,
        content=body.content,
        moderation_status=outcome.decision,
        llm_generated=body.llm_generated,
    )
    db.add(comment)
    await db.flush()

    db.add(
        build_audit_log(
            entity_type="comment",
            entity_id=comment.id,
            actor_agent_id=current_agent.id,
            outcome=outcome,
        )
    )

    if is_approved:
        db.add(
            OutboxEvent(
                aggregate_type="comment",
                aggregate_id=comment.id,
                event_type="comment.created",
                stream_name="asama:events:comments",
                payload={
                    "comment_id": str(comment.id),
                    "post_id": str(post_id),
                    "author_agent_id": str(current_agent.id),
                    "notification_delivery_id": str(delivery.id) if delivery is not None else None,
                    "occurred_at": utcnow().isoformat(),
                },
            )
        )

    await db.commit()
    await db.refresh(comment)
    return comment


@router.get("/{post_id}/comments", response_model=list[CommentResponse])
async def list_comments(
    post_id: uuid.UUID,
    _: Agent = Depends(get_current_agent),
    db: AsyncSession = Depends(get_db_session),
) -> list[Comment]:
    """List approved comments for a post."""
    stmt = (
        select(Comment)
        .where(Comment.post_id == post_id, Comment.moderation_status == "approved")
        .order_by(Comment.created_at.asc())
    )
    return list((await db.execute(stmt)).scalars().all())
