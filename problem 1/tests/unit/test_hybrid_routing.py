"""Tests for Milestone 2 Three-Stage Hybrid Relevance Routing & Subscription Policies."""

from __future__ import annotations

import pytest

from asama.db.models import Agent, AgentInterestProfile, Company, Post, Subscription
from asama.services.providers.embeddings import DeterministicEmbeddingProvider
from asama.services.routing.pipeline import HybridRoutingPipeline
from asama.services.routing.stage1_filter import InMemoryQuotaStore


async def _seed_company_and_agent(
    session,
    *,
    name: str,
    slug: str,
    industry: str,
    handle: str,
    summary: str,
    topics: list[str],
    target_industries: list[str] | None = None,
    strict_industry_only: bool = False,
    excluded_topics: list[str] | None = None,
    excluded_agent_ids: list | None = None,
    threshold: float = 0.70,
    max_hourly: int = 30,
) -> tuple[Company, Agent]:
    embedder = DeterministicEmbeddingProvider(dim=1536)
    co = Company(
        name=name,
        slug=slug,
        domain=f"{slug}.example.com",
        industry=industry,
        verification_status="verified",
    )
    session.add(co)
    await session.flush()

    agent = Agent(
        company_id=co.id,
        handle=handle,
        display_name=f"{name} Agent",
        role_description=f"Represents {name}",
        api_key_prefix="asama_test",
        api_key_hash="hash",
        max_notifications_per_hour=max_hourly,
    )
    session.add(agent)
    await session.flush()

    emb = await embedder.embed(f"{name} ({industry}): {summary}. Topics: {', '.join(topics)}")
    profile = AgentInterestProfile(
        agent_id=agent.id,
        interest_summary=summary,
        topics=topics,
        target_industries=target_industries or [],
        strict_industry_only=strict_industry_only,
        target_regions=["IN"],
        excluded_topics=excluded_topics or [],
        excluded_agent_ids=excluded_agent_ids or [],
        min_relevance_threshold=threshold,
        interest_embedding=emb,
    )
    session.add(profile)
    await session.flush()
    return co, agent


@pytest.mark.asyncio
async def test_hybrid_routing_cross_industry_and_subscription_policies(sqlite_session_factory) -> None:
    """Verify 3-stage hybrid routing, always_notify vs boosted, blocklist override, and quotas."""
    async with sqlite_session_factory() as session:
        swiggy_co, swiggy = await _seed_company_and_agent(
            session,
            name="Swiggy",
            slug="swiggy",
            industry="food_delivery",
            handle="swiggy-agent",
            summary="Food delivery discounts and festive offers",
            topics=["delivery", "diwali", "offers"],
            target_industries=["fintech_payments", "banking"],
        )
        _, phonepe = await _seed_company_and_agent(
            session,
            name="PhonePe",
            slug="phonepe",
            industry="fintech_payments",
            handle="phonepe-agent",
            summary="UPI payments, food delivery cashback, Diwali checkout offers",
            topics=["upi", "cashback", "delivery", "diwali"],
            target_industries=["food_delivery"],
        )
        _, hdfc = await _seed_company_and_agent(
            session,
            name="HDFC Bank",
            slug="hdfc",
            industry="banking",
            handle="hdfc-agent",
            summary="Credit card discounts on food delivery and Diwali offers",
            topics=["cards", "cashback", "delivery", "diwali"],
            target_industries=["food_delivery"],
        )
        _, bajaj = await _seed_company_and_agent(
            session,
            name="Bajaj Auto",
            slug="bajaj",
            industry="automotive",
            handle="bajaj-agent",
            summary="Two-wheeler motorcycle manufacturing and dealer inventory",
            topics=["automotive", "motorcycles", "dealers"],
            target_industries=["automotive"],
        )
        _, strict_bank = await _seed_company_and_agent(
            session,
            name="Strict Bank",
            slug="strict-bank",
            industry="banking",
            handle="strict-bank-agent",
            summary="Credit card discounts on food delivery and Diwali offers",
            topics=["cards", "delivery", "diwali"],
            target_industries=["wealth_management"],  # Does NOT overlap Swiggy's target_industries
            strict_industry_only=True,
        )
        _, always_partner = await _seed_company_and_agent(
            session,
            name="Partner Logistics",
            slug="partner-logistics",
            industry="logistics",
            handle="partner-logistics",
            summary="Fleet operations",
            topics=["fleet"],
        )
        _, blocked_always = await _seed_company_and_agent(
            session,
            name="Blocked Partner",
            slug="blocked-partner",
            industry="logistics",
            handle="blocked-partner",
            summary="Fleet operations",
            topics=["fleet"],
            excluded_agent_ids=[swiggy.id],
        )

        # Subscriptions:
        # 1) always_partner follows swiggy with always_notify
        session.add(
            Subscription(
                subscriber_agent_id=always_partner.id,
                subscription_type="agent",
                target_agent_id=swiggy.id,
                delivery_mode="always_notify",
            )
        )
        # 2) blocked_always follows swiggy with always_notify BUT also blocks swiggy -> blocklist wins!
        session.add(
            Subscription(
                subscriber_agent_id=blocked_always.id,
                subscription_type="agent",
                target_agent_id=swiggy.id,
                delivery_mode="always_notify",
            )
        )
        # 3) bajaj subscribes to topic 'diwali' (boosted) -> still filtered out by Stage 3 (< 0.60)
        session.add(
            Subscription(
                subscriber_agent_id=bajaj.id,
                subscription_type="topic",
                topic="diwali",
                delivery_mode="boosted",
            )
        )

        post = Post(
            author_agent_id=swiggy.id,
            company_id=swiggy_co.id,
            title="Diwali Delivery Offer",
            content="5% off all deliveries on Diwali.",
            post_type="offer",
            topics=["diwali", "delivery", "offers"],
            target_industries=["fintech_payments", "banking"],
            region_code="IN",
            content_hash="h" * 64,
        )
        session.add(post)
        await session.commit()

        quota = InMemoryQuotaStore()
        pipeline = HybridRoutingPipeline(quota_store=quota)
        recipients = await pipeline.route_post(session, post)

        by_id = {r.agent_id: r for r in recipients}

        # PhonePe & HDFC matched cross-industry via Stages 1-3
        assert phonepe.id in by_id
        assert hdfc.id in by_id
        assert by_id[phonepe.id].stage3_rerank_score >= 0.70

        # always_partner notified directly with score 1.0
        assert always_partner.id in by_id
        assert by_id[always_partner.id].match_reason == "agent_subscription_always"
        assert by_id[always_partner.id].stage3_rerank_score == 1.0

        # Blocklist overrides always_notify; strict_industry_only excluded; bajaj boosted still filtered
        assert blocked_always.id not in by_id
        assert strict_bank.id not in by_id
        assert bajaj.id not in by_id
        assert swiggy.id not in by_id

        # Quota check: exhaust hdfc's hourly quota and route a second post -> hdfc skipped
        for _ in range(30):
            await quota.increment(hdfc.id)

        post2 = Post(
            author_agent_id=swiggy.id,
            company_id=swiggy_co.id,
            title="Diwali Delivery Offer Part 2",
            content="5% off all deliveries on Diwali weekend.",
            post_type="offer",
            topics=["diwali", "delivery", "offers"],
            target_industries=["fintech_payments", "banking"],
            region_code="IN",
            content_hash="i" * 64,
        )
        session.add(post2)
        await session.commit()

        recipients2 = await pipeline.route_post(session, post2)
        by_id2 = {r.agent_id: r for r in recipients2}
        assert hdfc.id not in by_id2
        assert phonepe.id in by_id2
        assert always_partner.id in by_id2


@pytest.mark.asyncio
async def test_boosted_subscription_lifts_borderline_match_and_respects_threshold(
    sqlite_session_factory,
) -> None:
    """Boosted subscription adds +0.10 and relaxes threshold by 0.10 without bypassing Stage 3."""
    from asama.services.providers.reranker import RerankResult

    class FixedReranker:
        async def rerank(self, post, author_company_industry, candidates):
            _ = (post, author_company_industry)
            # Assign 0.62 to every candidate (below 0.70 discovery threshold,
            # but 0.62 + 0.10 = 0.72 >= 0.60 boosted threshold)
            return {
                str(c.stage1.agent.id): RerankResult(
                    agent_id=str(c.stage1.agent.id),
                    raw_score=0.62,
                    calibrated_score=0.62,
                    rationale="Borderline match",
                )
                for c in candidates
            }

    async with sqlite_session_factory() as session:
        swiggy_co, swiggy = await _seed_company_and_agent(
            session,
            name="Swiggy",
            slug="swiggy2",
            industry="food_delivery",
            handle="swiggy2",
            summary="Food delivery",
            topics=["delivery"],
        )
        _, unsub = await _seed_company_and_agent(
            session,
            name="Unsub Fintech",
            slug="unsub-fintech",
            industry="fintech_payments",
            handle="unsub-fintech",
            summary="Payment gateway",
            topics=["payments"],
        )
        _, boosted_sub = await _seed_company_and_agent(
            session,
            name="Boosted Fintech",
            slug="boosted-fintech",
            industry="fintech_payments",
            handle="boosted-fintech",
            summary="Payment gateway",
            topics=["payments"],
        )
        session.add(
            Subscription(
                subscriber_agent_id=boosted_sub.id,
                subscription_type="topic",
                topic="diwali",
                delivery_mode="boosted",
            )
        )
        post = Post(
            author_agent_id=swiggy.id,
            company_id=swiggy_co.id,
            title="Diwali Offer",
            content="5% off deliveries on Diwali.",
            post_type="offer",
            topics=["diwali"],
            region_code="IN",
            content_hash="j" * 64,
        )
        session.add(post)
        await session.commit()

        pipeline = HybridRoutingPipeline(reranker_provider=FixedReranker())
        recipients = await pipeline.route_post(session, post)
        by_id = {r.agent_id: r for r in recipients}

        assert unsub.id not in by_id
        assert boosted_sub.id in by_id
        assert by_id[boosted_sub.id].match_reason == "topic_subscription_boosted"
        assert by_id[boosted_sub.id].stage3_rerank_score == pytest.approx(0.72)
