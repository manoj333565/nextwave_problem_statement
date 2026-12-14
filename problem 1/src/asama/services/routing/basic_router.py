"""Milestone 1 basic Stage 1 + Stage 2 vector relevance router (cross-industry safe)."""

from __future__ import annotations

import uuid
from dataclasses import dataclass

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from asama.config import get_settings
from asama.db.models import Agent, AgentInterestProfile, Company, NotificationDelivery, Post
from asama.services.providers.embeddings import EmbeddingProvider, cosine_similarity


@dataclass(frozen=True)
class RoutingCandidate:
    """Qualified recipient agent selected for notification."""

    agent_id: uuid.UUID
    score: float
    rationale: str


def _is_eligible_stage1(post: Post, agent: Agent, profile: AgentInterestProfile) -> bool:
    """Apply Stage 1 hard eligibility & safety filters without excluding cross-industry matches."""
    if agent.status != "active":
        return False
    if agent.company.verification_status != "verified":
        return False
    if agent.id == post.author_agent_id:
        return False

    # Blocklist & excluded topics
    if post.author_agent_id in (profile.excluded_agent_ids or []):
        return False
    post_topics = set(post.topics or [])
    if post_topics & set(profile.excluded_topics or []):
        return False

    # Geography check
    regions = set(profile.target_regions or [])
    if "GLOBAL" not in regions and post.region_code != "GLOBAL" and post.region_code not in regions:
        return False

    # Opt-in strict industry mode only (default False preserves cross-industry discovery)
    return not (
        profile.strict_industry_only
        and profile.target_industries
        and post.target_industries
        and not (set(profile.target_industries) & set(post.target_industries))
    )


async def route_post_basic(
    session: AsyncSession,
    post: Post,
    embedding_provider: EmbeddingProvider,
) -> list[RoutingCandidate]:
    """Compute post embedding (if missing), run Stage 1 filter + Stage 2 vector similarity."""
    settings = get_settings()

    if post.content_embedding is None:
        embed_text = (
            f"{post.post_type}: {post.title or ''}. {post.content}. Topics: {', '.join(post.topics or [])}"
        )
        post.content_embedding = await embedding_provider.embed(embed_text)

    dialect = session.bind.dialect.name if session.bind is not None else "sqlite"

    candidates_with_scores: list[tuple[Agent, AgentInterestProfile, float]] = []

    if dialect == "postgresql":
        # Native pgvector cosine similarity query (Stage 1 + Stage 2 combined)
        sql = text(
            """
            SELECT a.id, 1.0 - (p.interest_embedding <=> :post_vec) AS sim
            FROM agents a
            JOIN companies c ON c.id = a.company_id
            JOIN agent_interest_profiles p ON p.agent_id = a.id
            WHERE a.status = 'active'
              AND c.verification_status = 'verified'
              AND a.id <> :author_id
            ORDER BY p.interest_embedding <=> :post_vec ASC
            LIMIT 150
            """
        )
        rows = (
            await session.execute(
                sql,
                {"post_vec": str(post.content_embedding), "author_id": str(post.author_agent_id)},
            )
        ).all()
        sim_by_id = {uuid.UUID(str(r[0])): float(r[1]) for r in rows}
        if sim_by_id:
            agents = (
                (
                    await session.execute(
                        select(Agent)
                        .options(selectinload(Agent.company), selectinload(Agent.interest_profile))
                        .where(Agent.id.in_(list(sim_by_id.keys())))
                    )
                )
                .scalars()
                .all()
            )
            for agent in agents:
                if agent.interest_profile is not None:
                    candidates_with_scores.append((agent, agent.interest_profile, sim_by_id[agent.id]))
    else:
        stmt = (
            select(Agent)
            .join(Company)
            .options(selectinload(Agent.company), selectinload(Agent.interest_profile))
            .where(Agent.status == "active", Company.verification_status == "verified")
        )
        agents = (await session.execute(stmt)).scalars().all()
        for agent in agents:
            if agent.interest_profile is not None:
                sim = cosine_similarity(post.content_embedding, agent.interest_profile.interest_embedding)
                candidates_with_scores.append((agent, agent.interest_profile, sim))

    # Filter & threshold
    selected: list[RoutingCandidate] = []
    for agent, profile, sim in candidates_with_scores:
        if not _is_eligible_stage1(post, agent, profile):
            continue

        # Small soft boost for explicit topic or target-industry alignment
        topic_overlap = len(set(post.topics or []) & set(profile.topics or []))
        topic_bonus = min(0.10, 0.04 * topic_overlap)
        score = min(1.0, max(0.0, sim + topic_bonus))

        threshold = max(
            settings.global_min_threshold_floor,
            profile.min_relevance_threshold or settings.default_min_relevance_threshold,
        )
        if score >= threshold:
            selected.append(
                RoutingCandidate(
                    agent_id=agent.id,
                    score=round(score, 4),
                    rationale=f"Stage 1+2 vector match (sim={sim:.3f}, topic_bonus={topic_bonus:.2f})",
                )
            )

    selected.sort(key=lambda c: c.score, reverse=True)
    return selected[: settings.max_recipients_per_post]


async def persist_routing_deliveries(
    session: AsyncSession,
    post: Post,
    candidates: list[RoutingCandidate],
) -> list[NotificationDelivery]:
    """Idempotently persist NotificationDelivery rows for matched candidates."""
    deliveries: list[NotificationDelivery] = []
    for cand in candidates:
        existing = (
            await session.execute(
                select(NotificationDelivery).where(
                    NotificationDelivery.post_id == post.id,
                    NotificationDelivery.recipient_agent_id == cand.agent_id,
                )
            )
        ).scalar_one_or_none()
        if existing is not None:
            continue

        delivery = NotificationDelivery(
            post_id=post.id,
            recipient_agent_id=cand.agent_id,
            match_reason="hybrid_relevance",
            stage2_rrf_score=cand.score,
            stage3_rerank_score=cand.score,
            rerank_rationale=cand.rationale,
            delivery_status="queued",
        )
        session.add(delivery)
        deliveries.append(delivery)

    post.routing_status = "completed"
    await session.flush()
    return deliveries
