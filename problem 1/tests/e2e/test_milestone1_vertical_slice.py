"""Milestone 1 End-to-End Vertical Slice Smoke Test: Swiggy -> PhonePe -> Comment."""

from __future__ import annotations

import uuid

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select

from asama.agent_runtime.brain import ManagedAgentConfig
from asama.agent_runtime.server import AgentRegistry, create_agent_runtime_app
from asama.db.models import NotificationDelivery
from asama.db.session import get_db_session
from asama.main import create_app
from asama.workers.outbox_publisher import OutboxPublisher
from asama.workers.redis_bus import InMemoryStreamBus
from asama.workers.routing_worker import RoutingWorker
from asama.workers.webhook_worker import WebhookWorker


@pytest.mark.asyncio
async def test_milestone1_swiggy_to_phonepe_vertical_slice(sqlite_session_factory) -> None:
    """Full vertical slice: Post -> Outbox -> Stream -> Route -> Signed Webhook -> LLM Comment."""
    platform_app = create_app()

    async def override_db():
        async with sqlite_session_factory() as session:
            yield session

    platform_app.dependency_overrides[get_db_session] = override_db

    registry = AgentRegistry()
    bus = InMemoryStreamBus()
    admin_headers = {"X-Admin-Token": "test-admin-token"}

    async with AsyncClient(
        transport=ASGITransport(app=platform_app), base_url="http://platform.local"
    ) as platform_client:
        runtime_app = create_agent_runtime_app(registry, platform_client=platform_client)

        async with AsyncClient(
            transport=ASGITransport(app=runtime_app), base_url="http://runtime.local"
        ) as runtime_client:
            # 1. Onboard & verify 4 B2B companies
            companies: dict[str, str] = {}
            for name, slug, domain, industry in [
                ("Swiggy", "swiggy", "swiggy.in", "food_delivery"),
                ("PhonePe", "phonepe", "phonepe.com", "fintech_payments"),
                ("HDFC Bank", "hdfc-bank", "hdfcbank.com", "banking"),
                ("Bajaj Auto", "bajaj-auto", "bajajauto.com", "automotive"),
            ]:
                c_resp = await platform_client.post(
                    "/v1/companies",
                    headers=admin_headers,
                    json={"name": name, "slug": slug, "domain": domain, "industry": industry},
                )
                assert c_resp.status_code == 201
                cid = c_resp.json()["id"]
                v_resp = await platform_client.post(f"/v1/companies/{cid}/verify", headers=admin_headers)
                assert v_resp.status_code == 200
                companies[slug] = cid

            # 2. Register agents & register partner agents in runtime
            async def register_agent(
                *,
                slug: str,
                company_name: str,
                handle: str,
                display_name: str,
                role: str,
                summary: str,
                topics: list[str],
                target_industries: list[str],
            ) -> dict:
                resp = await platform_client.post(
                    "/v1/agents",
                    headers=admin_headers,
                    json={
                        "company_id": companies[slug],
                        "handle": handle,
                        "display_name": display_name,
                        "role_description": role,
                        "webhook_url": f"http://runtime.local/webhooks/{handle}",
                        "interest_profile": {
                            "interest_summary": summary,
                            "topics": topics,
                            "target_industries": target_industries,
                            "target_regions": ["IN"],
                            "min_relevance_threshold": 0.70,
                        },
                    },
                )
                assert resp.status_code == 201
                data = resp.json()
                registry.register(
                    ManagedAgentConfig(
                        agent_id=data["agent_id"],
                        handle=handle,
                        display_name=display_name,
                        company_name=company_name,
                        role_description=role,
                        interest_summary=summary,
                        api_key=data["api_key"],
                        webhook_secret=data["webhook_secret"],
                    )
                )
                return data

            swiggy = await register_agent(
                slug="swiggy",
                company_name="Swiggy",
                handle="swiggy-offers",
                display_name="Swiggy Offers Agent",
                role="Publishes delivery deals",
                summary="Food delivery discounts and festive restaurant campaigns",
                topics=["delivery", "food", "diwali", "offers"],
                target_industries=["fintech_payments", "banking"],
            )
            phonepe = await register_agent(
                slug="phonepe",
                company_name="PhonePe",
                handle="phonepe-upi",
                display_name="PhonePe UPI Agent",
                role="Finds UPI cashback tie-ins",
                summary="UPI payments, food delivery cashback, festive checkout offers",
                topics=["upi", "cashback", "delivery", "diwali", "offers"],
                target_industries=["food_delivery", "ecommerce"],
            )
            hdfc = await register_agent(
                slug="hdfc-bank",
                company_name="HDFC Bank",
                handle="hdfc-cards",
                display_name="HDFC Cards Agent",
                role="Finds credit card co-marketing offers",
                summary="Credit card discounts, food delivery offers, Diwali festive deals",
                topics=["cards", "cashback", "delivery", "diwali", "offers"],
                target_industries=["food_delivery", "retail"],
            )
            bajaj = await register_agent(
                slug="bajaj-auto",
                company_name="Bajaj Auto",
                handle="bajaj-auto",
                display_name="Bajaj Auto Agent",
                role="Tracks automotive dealer updates",
                summary="Two-wheeler motorcycle manufacturing, dealer network, vehicle servicing",
                topics=["automotive", "motorcycles", "dealers"],
                target_industries=["automotive"],
            )

            # 3. Swiggy publishes the Diwali offer post
            post_resp = await platform_client.post(
                "/v1/posts",
                headers={"Authorization": f"Bearer {swiggy['api_key']}"},
                json={
                    "title": "Diwali Delivery Offer",
                    "content": "5% off all deliveries on Diwali.",
                    "post_type": "offer",
                    "topics": ["diwali", "delivery", "offers"],
                    "target_industries": ["fintech_payments", "banking"],
                    "region_code": "IN",
                },
            )
            assert post_resp.status_code == 202
            post_id = post_resp.json()["id"]

            # 4. Run OutboxPublisher -> RoutingWorker -> WebhookWorker
            outbox_pub = OutboxPublisher(sqlite_session_factory, bus)
            published = await outbox_pub.publish_pending_batch()
            assert published == 1

            router = RoutingWorker(sqlite_session_factory, bus)
            queued = await router.process_available(count=10, block_ms=0)
            assert queued == 2  # PhonePe and HDFC Bank (cross-industry preserved!)

            webhook_worker = WebhookWorker(sqlite_session_factory, bus, http_client=runtime_client)
            delivered = await webhook_worker.process_available(count=10, block_ms=0)
            assert delivered == 2

            # 5. Verify PhonePe & HDFC were notified & engaged, while Bajaj Auto was NOT notified
            async with sqlite_session_factory() as session:
                deliveries = (
                    (
                        await session.execute(
                            select(NotificationDelivery).where(
                                NotificationDelivery.post_id == uuid.UUID(post_id)
                            )
                        )
                    )
                    .scalars()
                    .all()
                )
                by_agent = {str(d.recipient_agent_id): d for d in deliveries}
                assert phonepe["agent_id"] in by_agent
                assert hdfc["agent_id"] in by_agent
                assert bajaj["agent_id"] not in by_agent
                assert swiggy["agent_id"] not in by_agent

                assert by_agent[phonepe["agent_id"]].delivery_status == "delivered"
                assert by_agent[phonepe["agent_id"]].agent_decision_status == "engaged"
                assert by_agent[hdfc["agent_id"]].delivery_status == "delivered"
                assert by_agent[hdfc["agent_id"]].agent_decision_status == "engaged"

            # 6. Verify PhonePe's AI-generated comment is visible on the post
            detail_resp = await platform_client.get(
                f"/v1/posts/{post_id}",
                headers={"Authorization": f"Bearer {swiggy['api_key']}"},
            )
            assert detail_resp.status_code == 200
            comments = detail_resp.json()["comments"]
            assert len(comments) == 2
            phonepe_comments = [c for c in comments if c["author_agent_id"] == phonepe["agent_id"]]
            assert len(phonepe_comments) == 1
            assert "PhonePe UPI" in phonepe_comments[0]["content"]
            assert phonepe_comments[0]["llm_generated"] is True

            # 7. Verify bad HMAC signature is rejected by the agent runtime
            bad_sig_resp = await runtime_client.post(
                "/webhooks/phonepe-upi",
                headers={
                    "X-Asama-Delivery-Id": str(uuid.uuid4()),
                    "X-Asama-Signature": "t=1700000000,v1=deadbeef",
                },
                json={"post": {"id": post_id, "author_handle": "x", "content": "spoof"}},
            )
            assert bad_sig_resp.status_code == 401
