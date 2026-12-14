"""Full multi-milestone E2E lifecycle tests and offline relevance quality gate."""

from __future__ import annotations

import time
import uuid

import httpx
import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select

from asama.agent_runtime.brain import ManagedAgentConfig
from asama.agent_runtime.server import AgentRegistry, create_agent_runtime_app
from asama.db.models import AgentInterestProfile, EngagementEvent, NotificationDelivery
from asama.db.session import get_db_session
from asama.main import create_app
from asama.workers.feedback_worker import FeedbackWorker
from asama.workers.outbox_publisher import OutboxPublisher
from asama.workers.redis_bus import InMemoryStreamBus
from asama.workers.routing_worker import RoutingWorker
from asama.workers.webhook_worker import WebhookWorker
from evals.run_relevance_eval import evaluate_dataset


@pytest.mark.asyncio
async def test_offline_relevance_eval_meets_quality_targets() -> None:
    """Offline dataset eval must achieve high precision/recall and minimal false-positive spam."""
    report = await evaluate_dataset(k=5)
    assert report.total_posts >= 4
    assert report.stage2_recall_at_k >= 0.90
    assert report.stage3_precision >= 0.90
    assert report.stage3_recall >= 0.85
    assert report.false_positive_rate <= 0.05


@pytest.mark.asyncio
async def test_full_e2e_lifecycle_with_patch_retry_comment_and_feedback(
    sqlite_session_factory,
) -> None:
    """Exercise PATCH post, 503 retry recovery, agent LLM comment, and feedback learning."""
    platform_app = create_app()

    async def override_db():
        async with sqlite_session_factory() as session:
            yield session

    platform_app.dependency_overrides[get_db_session] = override_db
    admin_headers = {"X-Admin-Token": "test-admin-token"}
    registry = AgentRegistry()
    bus = InMemoryStreamBus()

    async with AsyncClient(
        transport=ASGITransport(app=platform_app), base_url="http://platform.local"
    ) as platform_client:
        runtime_app = create_agent_runtime_app(registry, platform_client=platform_client)
        runtime_transport = ASGITransport(app=runtime_app)

        # Simulate transient 503 on first webhook attempt, then delegate to real runtime on retry
        attempt_state = {"calls": 0}

        async def flaky_handler(request: httpx.Request) -> httpx.Response:
            attempt_state["calls"] += 1
            if attempt_state["calls"] == 1:
                return httpx.Response(503, text="temporary overload")
            return await runtime_transport.handle_async_request(request)

        flaky_client = httpx.AsyncClient(transport=httpx.MockTransport(flaky_handler))

        # Onboard verified Swiggy & PhonePe
        for name, slug, ind in [
            ("Swiggy", "swiggy", "food_delivery"),
            ("PhonePe", "phonepe", "fintech_payments"),
        ]:
            c = (
                await platform_client.post(
                    "/v1/companies",
                    headers=admin_headers,
                    json={"name": name, "slug": slug, "domain": f"{slug}.in", "industry": ind},
                )
            ).json()
            await platform_client.post(f"/v1/companies/{c['id']}/verify", headers=admin_headers)
            if slug == "swiggy":
                co_swiggy = c["id"]
            else:
                co_phonepe = c["id"]

        swiggy = (
            await platform_client.post(
                "/v1/agents",
                headers=admin_headers,
                json={
                    "company_id": co_swiggy,
                    "handle": "swiggy-e2e",
                    "display_name": "Swiggy Offers",
                    "role_description": "Publishes food delivery deals",
                    "interest_profile": {
                        "interest_summary": "Food delivery offers and festive campaigns",
                        "topics": ["delivery", "diwali", "offers"],
                        "target_industries": ["fintech_payments"],
                    },
                },
            )
        ).json()
        phonepe = (
            await platform_client.post(
                "/v1/agents",
                headers=admin_headers,
                json={
                    "company_id": co_phonepe,
                    "handle": "phonepe-e2e",
                    "display_name": "PhonePe UPI",
                    "role_description": "UPI cashback partner agent",
                    "webhook_url": "http://runtime.local/webhooks/phonepe-e2e",
                    "interest_profile": {
                        "interest_summary": "UPI payments, food delivery cashback, Diwali offers",
                        "topics": ["upi", "cashback", "delivery", "diwali", "offers"],
                        "target_industries": ["food_delivery"],
                    },
                },
            )
        ).json()
        registry.register(
            ManagedAgentConfig(
                agent_id=phonepe["agent_id"],
                handle="phonepe-e2e",
                display_name="PhonePe UPI",
                company_name="PhonePe",
                role_description="UPI cashback partner agent",
                interest_summary="UPI payments, food delivery cashback, Diwali offers",
                api_key=phonepe["api_key"],
                webhook_secret=phonepe["webhook_secret"],
            )
        )

        # Publish & PATCH post metadata
        post = (
            await platform_client.post(
                "/v1/posts",
                headers={"Authorization": f"Bearer {swiggy['api_key']}"},
                json={
                    "title": "Diwali Delivery Offer",
                    "content": "5% off all deliveries on Diwali.",
                    "post_type": "offer",
                    "topics": ["diwali", "delivery", "offers"],
                    "target_industries": ["fintech_payments"],
                },
            )
        ).json()
        post_id = post["id"]

        patch_resp = await platform_client.patch(
            f"/v1/posts/{post_id}",
            headers={"Authorization": f"Bearer {swiggy['api_key']}"},
            json={"metadata": {"promo_code": "DIWALI5"}},
        )
        assert patch_resp.status_code == 200

        # Non-author cannot PATCH someone else's post
        forbidden_patch = await platform_client.patch(
            f"/v1/posts/{post_id}",
            headers={"Authorization": f"Bearer {phonepe['api_key']}"},
            json={"retract": True},
        )
        assert forbidden_patch.status_code == 403

        # Outbox -> Routing -> Webhook (fails first with 503, schedules retry)
        outbox_pub = OutboxPublisher(sqlite_session_factory, bus)
        router = RoutingWorker(sqlite_session_factory, bus)
        webhook_worker = WebhookWorker(sqlite_session_factory, bus, http_client=flaky_client)
        fb_worker = FeedbackWorker(sqlite_session_factory, bus)

        await outbox_pub.publish_pending_batch()
        assert await router.process_available(count=10, block_ms=0) == 1
        assert await webhook_worker.process_available(count=10, block_ms=0) == 0

        # Promote scheduled retry (simulate 600s elapsed) -> succeeds -> triggers AI comment & feedback!
        promoted = await webhook_worker.promote_due_retries(now_ts=time.time() + 601)
        assert promoted == 1
        assert await webhook_worker.process_available(count=10, block_ms=0) == 1

        # Relay comment feedback outbox event -> FeedbackWorker processes engagement
        await outbox_pub.publish_pending_batch()
        await fb_worker.process_available(count=10, block_ms=0)

        async with sqlite_session_factory() as session:
            delivery = (
                await session.execute(
                    select(NotificationDelivery).where(NotificationDelivery.post_id == uuid.UUID(post_id))
                )
            ).scalar_one()
            assert delivery.delivery_status == "delivered"
            assert delivery.attempt_count == 2
            assert delivery.agent_decision_status == "engaged"

            eng_events = (await session.execute(select(EngagementEvent))).scalars().all()
            assert len(eng_events) == 1
            assert eng_events[0].event_type == "commented"
            assert eng_events[0].processed_for_learning is True

            prof = await session.get(AgentInterestProfile, uuid.UUID(phonepe["agent_id"]))
            assert prof.feedback_sample_count == 1
            assert prof.engaged_count == 1

        await flaky_client.aclose()
