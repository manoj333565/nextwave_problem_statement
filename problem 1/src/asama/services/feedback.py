"""Guarded engagement-based feedback learning preserving original interest profiles."""

from __future__ import annotations

import uuid
from datetime import timedelta

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from asama.config import get_settings
from asama.db.models import (
    AgentInterestProfile,
    EngagementEvent,
    NotificationDelivery,
    OutboxEvent,
    Post,
)
from asama.db.models.company import utcnow
from asama.services.providers.embeddings import cosine_similarity, l2_normalize


def _clamp_to_baseline_floor(
    candidate: list[float],
    baseline: list[float],
    min_cosine: float,
) -> list[float]:
    """Ensure learned embedding never drifts below min_cosine similarity to baseline."""
    if cosine_similarity(candidate, baseline) >= min_cosine:
        return candidate

    # Linearly interpolate back toward baseline until cosine_similarity >= min_cosine
    lo, hi = 0.0, 1.0
    best = list(baseline)
    for _ in range(16):
        mid = (lo + hi) / 2.0
        blended = l2_normalize([mid * b + (1.0 - mid) * c for b, c in zip(baseline, candidate, strict=True)])
        if cosine_similarity(blended, baseline) >= min_cosine:
            best = blended
            hi = mid
        else:
            lo = mid
    return best


async def _passes_cold_start_guard(
    session: AsyncSession,
    profile: AgentInterestProfile,
) -> bool:
    """Require minimum interaction count and source diversity before updating learned preferences."""
    settings = get_settings()
    if profile.feedback_sample_count < settings.feedback_min_samples:
        return False

    if profile.engaged_count >= 3 and profile.ignored_count >= 3:
        return True

    distinct_companies = (
        await session.execute(
            select(func.count(func.distinct(Post.company_id)))
            .select_from(EngagementEvent)
            .join(Post, Post.id == EngagementEvent.post_id)
            .where(EngagementEvent.agent_id == profile.agent_id)
        )
    ).scalar_one()
    return int(distinct_companies) >= 2


async def apply_engagement_feedback(
    session: AsyncSession,
    engagement_event_id: uuid.UUID,
) -> bool:
    """Apply one EngagementEvent to learned preferences if cold-start & drift guards allow."""
    settings = get_settings()
    event = await session.get(EngagementEvent, engagement_event_id)
    if event is None or event.processed_for_learning:
        return False

    profile = await session.get(AgentInterestProfile, event.agent_id)
    post = await session.get(Post, event.post_id)
    if profile is None or post is None:
        event.processed_for_learning = True
        return False

    # Always track counts (original interest_summary / topics / interest_embedding are NEVER mutated)
    profile.feedback_sample_count += 1
    if event.signal_weight > 0:
        profile.engaged_count += 1
    elif event.signal_weight < 0:
        profile.ignored_count += 1

    event.processed_for_learning = True

    if not await _passes_cold_start_guard(session, profile):
        return False

    # Initialize learned_embedding from baseline on first activation
    current_learned = (
        list(profile.learned_embedding)
        if profile.learned_embedding is not None
        else list(profile.interest_embedding)
    )

    if post.content_embedding is not None:
        if event.signal_weight > 0:
            eta = 0.05 * min(1.0, event.signal_weight)
            updated = l2_normalize(
                [l_i + eta * p_i for l_i, p_i in zip(current_learned, post.content_embedding, strict=True)]
            )
        else:
            eta = 0.025 * min(1.0, abs(event.signal_weight))
            updated = l2_normalize(
                [l_i - eta * p_i for l_i, p_i in zip(current_learned, post.content_embedding, strict=True)]
            )
        profile.learned_embedding = _clamp_to_baseline_floor(
            updated,
            profile.interest_embedding,
            settings.feedback_min_cosine_floor,
        )

    # Bounded topic affinity adjustments [-0.25, +0.25]
    weights = dict(profile.learned_topic_weights or {})
    for topic in post.topics or []:
        t = topic.lower()
        prev_w = float(weights.get(t, 0.0))
        new_w = max(-0.25, min(0.25, prev_w + 0.02 * event.signal_weight))
        weights[t] = round(new_w, 4)
    profile.learned_topic_weights = weights
    return True


async def expire_stale_deliveries(
    session: AsyncSession,
    *,
    older_than_hours: int = 48,
) -> int:
    """Mark stale delivered notifications without action as expired and emit feedback events."""
    cutoff = utcnow() - timedelta(hours=older_than_hours)
    stmt = select(NotificationDelivery).where(
        NotificationDelivery.delivery_status == "delivered",
        NotificationDelivery.agent_decision_status == "pending",
        NotificationDelivery.delivered_at <= cutoff,
    )
    stale = list((await session.execute(stmt)).scalars().all())
    now = utcnow()

    for delivery in stale:
        delivery.agent_decision_status = "expired"
        delivery.decision_at = now
        event = EngagementEvent(
            notification_delivery_id=delivery.id,
            agent_id=delivery.recipient_agent_id,
            post_id=delivery.post_id,
            event_type="expired",
            signal_weight=-0.15,
            processed_for_learning=False,
        )
        session.add(event)
        await session.flush()
        session.add(
            OutboxEvent(
                aggregate_type="feedback",
                aggregate_id=event.id,
                event_type="feedback.recorded",
                stream_name="asama:events:feedback",
                payload={
                    "engagement_event_id": str(event.id),
                    "agent_id": str(delivery.recipient_agent_id),
                    "post_id": str(delivery.post_id),
                    "event_type": "expired",
                    "occurred_at": now.isoformat(),
                },
            )
        )

    return len(stale)
