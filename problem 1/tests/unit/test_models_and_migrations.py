"""Tests for Milestone 1 ORM models, constraints, and Alembic migration metadata."""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from asama.db.models import (
    Agent,
    AgentInterestProfile,
    Company,
    NotificationDelivery,
    OutboxEvent,
    Post,
)


@pytest.mark.asyncio
async def test_core_models_and_unique_delivery_constraint(sqlite_session_factory) -> None:
    """Verify core ORM persistence, embedding roundtrip, and unique (post, recipient) rule."""
    async with sqlite_session_factory() as session:
        company = Company(
            name="Swiggy",
            slug="swiggy",
            domain="swiggy.in",
            industry="food_delivery",
            verification_status="verified",
        )
        phonepe_co = Company(
            name="PhonePe",
            slug="phonepe",
            domain="phonepe.com",
            industry="fintech_payments",
            verification_status="verified",
        )
        session.add_all([company, phonepe_co])
        await session.flush()

        swiggy_agent = Agent(
            company_id=company.id,
            handle="swiggy-offers",
            display_name="Swiggy Offers Agent",
            role_description="Publishes festive delivery deals",
            api_key_prefix="asama_01",
            api_key_hash="hash1",
        )
        phonepe_agent = Agent(
            company_id=phonepe_co.id,
            handle="phonepe-upi",
            display_name="PhonePe UPI Agent",
            role_description="Finds UPI cashback partnerships",
            api_key_prefix="asama_02",
            api_key_hash="hash2",
        )
        session.add_all([swiggy_agent, phonepe_agent])
        await session.flush()

        vec = [0.01] * 1536
        profile = AgentInterestProfile(
            agent_id=phonepe_agent.id,
            interest_summary="UPI payments, food delivery cashback, festive offers",
            topics=["upi", "cashback", "diwali"],
            target_industries=["food_delivery", "ecommerce"],
            target_regions=["IN"],
            interest_embedding=vec,
        )
        post = Post(
            author_agent_id=swiggy_agent.id,
            company_id=company.id,
            title="Diwali Delivery Offer",
            content="5% off all deliveries on Diwali.",
            post_type="offer",
            topics=["diwali", "delivery"],
            target_industries=["payments"],
            content_hash="a" * 64,
            content_embedding=vec,
        )
        session.add_all([profile, post])
        await session.flush()

        outbox = OutboxEvent(
            aggregate_type="post",
            aggregate_id=post.id,
            event_type="post.created",
            stream_name="asama:events:posts",
            payload={"post_id": str(post.id)},
        )
        delivery = NotificationDelivery(
            post_id=post.id,
            recipient_agent_id=phonepe_agent.id,
            stage3_rerank_score=0.88,
        )
        session.add_all([outbox, delivery])
        await session.commit()

        phonepe_agent_id = phonepe_agent.id
        post_id = post.id

        # Verify duplicate delivery for same (post_id, recipient_agent_id) is rejected
        dup_delivery = NotificationDelivery(
            post_id=post_id,
            recipient_agent_id=phonepe_agent_id,
            stage3_rerank_score=0.90,
        )
        session.add(dup_delivery)
        with pytest.raises(IntegrityError):
            await session.commit()
        await session.rollback()

        saved_profile = (
            await session.execute(
                select(AgentInterestProfile).where(AgentInterestProfile.agent_id == phonepe_agent_id)
            )
        ).scalar_one()
        assert len(saved_profile.interest_embedding) == 1536
        assert saved_profile.min_relevance_threshold == pytest.approx(0.70)
        assert isinstance(saved_profile.agent_id, uuid.UUID)
