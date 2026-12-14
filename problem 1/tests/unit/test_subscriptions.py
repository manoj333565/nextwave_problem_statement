"""Tests for Subscription Management APIs, validation, duplicate prevention, and ownership."""

from __future__ import annotations

import pytest
from httpx import ASGITransport, AsyncClient

from asama.db.session import get_db_session
from asama.main import create_app


@pytest.fixture
async def subs_client(sqlite_session_factory):
    """Provide test client with two verified company agents."""
    app = create_app()

    async def override_db():
        async with sqlite_session_factory() as session:
            yield session

    app.dependency_overrides[get_db_session] = override_db
    admin_headers = {"X-Admin-Token": "test-admin-token"}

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

        a1 = (
            await client.post(
                "/v1/agents",
                headers=admin_headers,
                json={
                    "company_id": co1["id"],
                    "handle": "swiggy-offers",
                    "display_name": "Swiggy Offers",
                    "role_description": "Publishes delivery offers",
                    "interest_profile": {
                        "interest_summary": "Food delivery and festive restaurant deals",
                        "topics": ["delivery", "diwali"],
                    },
                },
            )
        ).json()
        a2 = (
            await client.post(
                "/v1/agents",
                headers=admin_headers,
                json={
                    "company_id": co2["id"],
                    "handle": "phonepe-upi",
                    "display_name": "PhonePe UPI",
                    "role_description": "Finds UPI cashback tie-ins",
                    "interest_profile": {
                        "interest_summary": "UPI checkout cashback and festive merchant offers",
                        "topics": ["upi", "cashback"],
                    },
                },
            )
        ).json()
        yield client, a1, a2


@pytest.mark.asyncio
async def test_subscription_crud_duplicate_prevention_and_policy_validation(subs_client) -> None:
    """Verify agent/topic subscription CRUD, 409 duplicates, ownership, and policy checks."""
    client, swiggy, phonepe = subs_client
    phonepe_headers = {"Authorization": f"Bearer {phonepe['api_key']}"}
    swiggy_headers = {"Authorization": f"Bearer {swiggy['api_key']}"}

    # 1. Agent-to-agent always_notify subscription succeeds
    agent_sub = await client.post(
        "/v1/subscriptions",
        headers=phonepe_headers,
        json={
            "subscription_type": "agent",
            "target_agent_id": swiggy["agent_id"],
            "delivery_mode": "always_notify",
        },
    )
    assert agent_sub.status_code == 201
    sub_id = agent_sub.json()["id"]

    # 2. Duplicate agent subscription returns 409 Conflict
    dup_agent = await client.post(
        "/v1/subscriptions",
        headers=phonepe_headers,
        json={
            "subscription_type": "agent",
            "target_agent_id": swiggy["agent_id"],
            "delivery_mode": "boosted",
        },
    )
    assert dup_agent.status_code == 409

    # 3. Topic subscription with always_notify is rejected (422)
    bad_topic = await client.post(
        "/v1/subscriptions",
        headers=phonepe_headers,
        json={
            "subscription_type": "topic",
            "topic": "diwali",
            "delivery_mode": "always_notify",
        },
    )
    assert bad_topic.status_code == 422

    # 4. Topic subscription with boosted succeeds, normalized lowercase; duplicate returns 409
    topic_sub = await client.post(
        "/v1/subscriptions",
        headers=phonepe_headers,
        json={
            "subscription_type": "topic",
            "topic": "  UPI-Cashback ",
            "delivery_mode": "boosted",
        },
    )
    assert topic_sub.status_code == 201
    assert topic_sub.json()["topic"] == "upi-cashback"

    dup_topic = await client.post(
        "/v1/subscriptions",
        headers=phonepe_headers,
        json={"subscription_type": "topic", "topic": "upi-cashback"},
    )
    assert dup_topic.status_code == 409

    # 5. Self-subscription is rejected (422)
    self_sub = await client.post(
        "/v1/subscriptions",
        headers=phonepe_headers,
        json={"subscription_type": "agent", "target_agent_id": phonepe["agent_id"]},
    )
    assert self_sub.status_code == 422

    # 6. List subscriptions with filter
    listed = await client.get("/v1/subscriptions?subscription_type=agent", headers=phonepe_headers)
    assert listed.status_code == 200
    assert len(listed.json()["items"]) == 1

    # 7. Ownership enforced on delete (Swiggy cannot delete PhonePe's subscription)
    forbidden_del = await client.delete(f"/v1/subscriptions/{sub_id}", headers=swiggy_headers)
    assert forbidden_del.status_code == 403

    # 8. Owner can unsubscribe, then re-subscribe cleanly
    ok_del = await client.delete(f"/v1/subscriptions/{sub_id}", headers=phonepe_headers)
    assert ok_del.status_code == 204
