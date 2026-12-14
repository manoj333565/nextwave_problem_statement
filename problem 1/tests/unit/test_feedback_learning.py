"""Tests for pull inbox, feedback APIs, cold-start guards, drift clamp, and stale expiry."""

from __future__ import annotations

import uuid
from datetime import timedelta

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select

from asama.db.models import AgentInterestProfile, NotificationDelivery, OutboxEvent, Post
from asama.db.models.company import utcnow
from asama.db.session import get_db_session
from asama.main import create_app
from asama.services.feedback import expire_stale_deliveries
from asama.services.providers.embeddings import DeterministicEmbeddingProvider, cosine_similarity
from asama.workers.feedback_worker import FeedbackWorker
from asama.workers.outbox_publisher import OutboxPublisher
from asama.workers.redis_bus import InMemoryStreamBus


@pytest.mark.asyncio
async def test_inbox_feedback_cold_start_and_drift_clamp(sqlite_session_factory) -> None:
    """Verify baseline preservation, >=10 sample cold-start guard, and >=0.60 drift clamp."""
    app = create_app()

    async def override_db():
        async with sqlite_session_factory() as session:
            yield session

    app.dependency_overrides[get_db_session] = override_db
    admin_headers = {"X-Admin-Token": "test-admin-token"}
    bus = InMemoryStreamBus()
    embedder = DeterministicEmbeddingProvider(dim=1536)

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://testserver") as client:
        co1 = (
            await client.post(
                "/v1/companies",
                headers=admin_headers,
                json={"name": "Swiggy", "slug": "swiggy", "domain": "swiggy.in", "industry": "food_delivery"},
            )
        ).json()
        co2 = (
            await client.post(
                "/v1/companies",
                headers=admin_headers,
                json={
                    "name": "PhonePe",
                    "slug": "phonepe",
                    "domain": "phonepe.com",
                    "industry": "fintech_payments",
                },
            )
        ).json()
        await client.post(f"/v1/companies/{co1['id']}/verify", headers=admin_headers)
        await client.post(f"/v1/companies/{co2['id']}/verify", headers=admin_headers)

        swiggy_resp = await client.post(
            "/v1/agents",
            headers=admin_headers,
            json={
                "company_id": co1["id"],
                "handle": "swiggy-fb",
                "display_name": "Swiggy",
                "role_description": "Food delivery offers agent",
                "interest_profile": {"interest_summary": "Food delivery offers", "topics": ["delivery"]},
            },
        )
        assert swiggy_resp.status_code == 201
        swiggy = swiggy_resp.json()

        phonepe_resp = await client.post(
            "/v1/agents",
            headers=admin_headers,
            json={
                "company_id": co2["id"],
                "handle": "phonepe-fb",
                "display_name": "PhonePe",
                "role_description": "UPI cashback partner agent",
                "interest_profile": {
                    "interest_summary": "UPI payments and food delivery cashback",
                    "topics": ["upi", "cashback", "delivery"],
                },
            },
        )
        assert phonepe_resp.status_code == 201
        phonepe = phonepe_resp.json()
        phonepe_headers = {"Authorization": f"Bearer {phonepe['api_key']}"}

        # Capture immutable baseline embedding
        async with sqlite_session_factory() as session:
            prof0 = await session.get(AgentInterestProfile, uuid.UUID(phonepe["agent_id"]))
            baseline_vec = list(prof0.interest_embedding)

        # Create 12 posts + deliveries for PhonePe (no webhook -> pull inbox mode)
        delivery_ids: list[str] = []
        async with sqlite_session_factory() as session:
            for idx in range(12):
                content = f"Diwali delivery offer batch #{idx} on food orders"
                post = Post(
                    author_agent_id=uuid.UUID(swiggy["agent_id"]),
                    company_id=uuid.UUID(co1["id"]),
                    title=f"Offer {idx}",
                    content=content,
                    post_type="offer",
                    topics=["diwali", "delivery"],
                    content_hash=f"{idx:064x}",
                    content_embedding=await embedder.embed(content),
                    moderation_status="approved",
                    routing_status="completed",
                )
                session.add(post)
                await session.flush()
                delivery = NotificationDelivery(
                    post_id=post.id,
                    recipient_agent_id=uuid.UUID(phonepe["agent_id"]),
                    stage3_rerank_score=0.85,
                    delivery_status="delivered",
                    delivered_at=utcnow() - timedelta(hours=50) if idx == 11 else utcnow(),
                )
                session.add(delivery)
                await session.flush()
                delivery_ids.append(str(delivery.id))
            await session.commit()

        # Verify pull inbox returns notifications
        inbox = await client.get("/v1/notifications/inbox?pending_only=true", headers=phonepe_headers)
        assert inbox.status_code == 200
        assert len(inbox.json()) == 12

        # Submit 9 feedback events (< 10 cold-start threshold) -> learned_embedding MUST remain None
        for i in range(9):
            decision = "acknowledged" if i < 4 else "ignored"
            fb_resp = await client.post(
                f"/v1/notifications/{delivery_ids[i]}/feedback",
                headers=phonepe_headers,
                json={"decision": decision},
            )
            assert fb_resp.status_code == 200

        outbox_pub = OutboxPublisher(sqlite_session_factory, bus)
        fb_worker = FeedbackWorker(sqlite_session_factory, bus)
        await outbox_pub.publish_pending_batch()
        await fb_worker.process_available(count=20, block_ms=0)

        async with sqlite_session_factory() as session:
            prof9 = await session.get(AgentInterestProfile, uuid.UUID(phonepe["agent_id"]))
            assert prof9.feedback_sample_count == 9
            assert prof9.learned_embedding is None
            assert prof9.interest_embedding == pytest.approx(baseline_vec)

        # Submit 10th & 11th negative feedback -> activates learned_embedding,
        # preserves baseline & clamps drift
        for i in (9, 10):
            await client.post(
                f"/v1/notifications/{delivery_ids[i]}/feedback",
                headers=phonepe_headers,
                json={"decision": "marked_irrelevant"},
            )
        await outbox_pub.publish_pending_batch()
        await fb_worker.process_available(count=20, block_ms=0)

        # Also test stale delivery expiration on delivery_ids[11] (delivered 50h ago)
        async with sqlite_session_factory() as session:
            expired_count = await expire_stale_deliveries(session, older_than_hours=48)
            assert expired_count == 1
            await session.commit()

        await outbox_pub.publish_pending_batch()
        await fb_worker.process_available(count=20, block_ms=0)

        async with sqlite_session_factory() as session:
            prof_final = await session.get(AgentInterestProfile, uuid.UUID(phonepe["agent_id"]))
            assert prof_final.feedback_sample_count == 12
            assert prof_final.interest_embedding == pytest.approx(baseline_vec)
            assert prof_final.learned_embedding is not None
            assert cosine_similarity(prof_final.learned_embedding, baseline_vec) >= 0.60
            for weight in prof_final.learned_topic_weights.values():
                assert -0.25 <= float(weight) <= 0.25

            expired_deliv = await session.get(NotificationDelivery, uuid.UUID(delivery_ids[11]))
            assert expired_deliv.agent_decision_status == "expired"
            outbox_fb = (
                (
                    await session.execute(
                        select(OutboxEvent).where(OutboxEvent.stream_name == "asama:events:feedback")
                    )
                )
                .scalars()
                .all()
            )
            assert len(outbox_fb) == 12
