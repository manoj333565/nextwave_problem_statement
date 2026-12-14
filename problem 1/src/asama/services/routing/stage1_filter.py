"""Stage 1: SQL hard eligibility, safety filtering, subscription matching, and quota checks."""

from __future__ import annotations

import uuid
from collections import defaultdict
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Protocol

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from asama.config import get_settings
from asama.db.models import Agent, AgentInterestProfile, Company, Post, Subscription


class QuotaStore(Protocol):
    """Protocol for checking and incrementing per-agent notification fatigue quotas."""

    async def get_counts(self, agent_id: uuid.UUID) -> tuple[int, int]:
        """Return (hourly_count, daily_count) for the recipient agent."""

    async def increment(self, agent_id: uuid.UUID) -> None:
        """Record one delivered/queued notification against the agent's hourly & daily counters."""


class InMemoryQuotaStore:
    """In-memory notification quota store for deterministic tests and local runs."""

    def __init__(self) -> None:
        self._hourly: dict[tuple[uuid.UUID, str], int] = defaultdict(int)
        self._daily: dict[tuple[uuid.UUID, str], int] = defaultdict(int)

    @staticmethod
    def _buckets() -> tuple[str, str]:
        now = datetime.now(UTC)
        return now.strftime("%Y%m%d%H"), now.strftime("%Y%m%d")

    async def get_counts(self, agent_id: uuid.UUID) -> tuple[int, int]:
        h_key, d_key = self._buckets()
        return self._hourly[(agent_id, h_key)], self._daily[(agent_id, d_key)]

    async def increment(self, agent_id: uuid.UUID) -> None:
        h_key, d_key = self._buckets()
        self._hourly[(agent_id, h_key)] += 1
        self._daily[(agent_id, d_key)] += 1


class RedisQuotaStore:
    """Redis-backed sliding window counters (asama:quota:{agent_id}:hour|day)."""

    def __init__(self, redis_client) -> None:
        self.redis = redis_client

    @staticmethod
    def _keys(agent_id: uuid.UUID) -> tuple[str, str]:
        now = datetime.now(UTC)
        hour_bucket = now.strftime("%Y%m%d%H")
        day_bucket = now.strftime("%Y%m%d")
        return (
            f"asama:quota:{agent_id}:hour:{hour_bucket}",
            f"asama:quota:{agent_id}:day:{day_bucket}",
        )

    async def get_counts(self, agent_id: uuid.UUID) -> tuple[int, int]:
        h_key, d_key = self._keys(agent_id)
        h_val, d_val = await self.redis.mget(h_key, d_key)
        return int(h_val or 0), int(d_val or 0)

    async def increment(self, agent_id: uuid.UUID) -> None:
        h_key, d_key = self._keys(agent_id)
        pipe = self.redis.pipeline()
        pipe.incr(h_key)
        pipe.expire(h_key, 3700)
        pipe.incr(d_key)
        pipe.expire(d_key, 86500)
        await pipe.execute()


@dataclass(frozen=True)
class Stage1Candidate:
    """Eligible recipient passing Stage 1 hard safety, region, and quota filters."""

    agent: Agent
    profile: AgentInterestProfile
    company: Company
    subscription_reason: (
        str | None
    )  # 'agent_subscription_always' | 'agent_subscription_boosted' | 'topic_subscription_boosted' | None
    is_always_notify: bool
    is_boosted: bool


@dataclass(frozen=True)
class Stage1Result:
    """Partitioned Stage 1 output separating always_notify subscribers from discovery/boosted pool."""

    always_notify: list[Stage1Candidate]
    discovery_pool: list[Stage1Candidate]


async def run_stage1_filter(
    session: AsyncSession,
    post: Post,
    quota_store: QuotaStore,
) -> Stage1Result:
    """Filter active/verified agents, enforce blocklists/regions/quotas, and resolve subscriptions."""
    settings = get_settings()
    post_topics = {t.strip().lower() for t in (post.topics or [])}

    # Fetch active subscriptions matching author agent or any post topic
    sub_stmt = select(Subscription).where(
        Subscription.status == "active",
        (
            (
                (Subscription.subscription_type == "agent")
                & (Subscription.target_agent_id == post.author_agent_id)
            )
            | (Subscription.subscription_type == "topic")
        ),
    )
    all_subs = list((await session.execute(sub_stmt)).scalars().all())

    agent_subs: dict[uuid.UUID, Subscription] = {}
    topic_subs: dict[uuid.UUID, Subscription] = {}
    for sub in all_subs:
        if sub.subscription_type == "agent" and sub.target_agent_id == post.author_agent_id:
            agent_subs[sub.subscriber_agent_id] = sub
        elif sub.subscription_type == "topic" and sub.topic and sub.topic in post_topics:
            topic_subs.setdefault(sub.subscriber_agent_id, sub)

    # Fetch active agents from verified companies (excluding author)
    agents_stmt = (
        select(Agent)
        .join(Company)
        .options(selectinload(Agent.company), selectinload(Agent.interest_profile))
        .where(
            Agent.status == "active",
            Company.verification_status == "verified",
            Agent.id != post.author_agent_id,
        )
    )
    agents = list((await session.execute(agents_stmt)).scalars().all())

    always_notify: list[Stage1Candidate] = []
    discovery_pool: list[Stage1Candidate] = []

    for agent in agents:
        profile = agent.interest_profile
        if profile is None:
            continue

        # 1. Explicit blocklists & excluded topics apply to ALL candidates including subscribers
        if post.author_agent_id in (profile.excluded_agent_ids or []):
            continue
        if post_topics & {t.lower() for t in (profile.excluded_topics or [])}:
            continue

        # 2. Geography compatibility
        regions = {r.upper() for r in (profile.target_regions or [])}
        if "GLOBAL" not in regions and post.region_code != "GLOBAL" and post.region_code not in regions:
            continue

        # 3. Resolve subscription status
        a_sub = agent_subs.get(agent.id)
        t_sub = topic_subs.get(agent.id)

        is_always_notify = a_sub is not None and a_sub.delivery_mode == "always_notify"
        if is_always_notify:
            sub_reason = "agent_subscription_always"
            is_boosted = False
        elif a_sub is not None:
            sub_reason = "agent_subscription_boosted"
            is_boosted = True
        elif t_sub is not None:
            sub_reason = "topic_subscription_boosted"
            is_boosted = True
        else:
            sub_reason = None
            is_boosted = False

        # 4. Opt-in strict industry filter ONLY (default False preserves cross-industry discovery)
        if (
            not is_always_notify
            and not is_boosted
            and profile.strict_industry_only
            and profile.target_industries
            and post.target_industries
            and not (set(profile.target_industries) & set(post.target_industries))
        ):
            continue

        # 5. Notification fatigue / safety ceiling checks
        hourly_count, daily_count = await quota_store.get_counts(agent.id)
        if is_always_notify:
            if hourly_count >= settings.hard_max_notifications_per_hour:
                continue
        else:
            if (
                hourly_count >= agent.max_notifications_per_hour
                or daily_count >= agent.max_notifications_per_day
            ):
                continue

        cand = Stage1Candidate(
            agent=agent,
            profile=profile,
            company=agent.company,
            subscription_reason=sub_reason,
            is_always_notify=is_always_notify,
            is_boosted=is_boosted,
        )
        if is_always_notify:
            always_notify.append(cand)
        else:
            discovery_pool.append(cand)

    return Stage1Result(always_notify=always_notify, discovery_pool=discovery_pool)
