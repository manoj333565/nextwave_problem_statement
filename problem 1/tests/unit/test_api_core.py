"""Tests for core REST APIs: companies, agents, auth, posts, outbox, and comments."""

from __future__ import annotations

import uuid

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select

from asama.db.models import OutboxEvent
from asama.db.session import get_db_session
from asama.main import create_app


@pytest.fixture
async def api_client(sqlite_session_factory):
    """Return an AsyncClient wired to a test FastAPI app backed by SQLite."""
    app = create_app()

    async def override_db():
        async with sqlite_session_factory() as session:
            yield session

    app.dependency_overrides[get_db_session] = override_db
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        yield client, sqlite_session_factory


@pytest.mark.asyncio
async def test_company_agent_post_outbox_and_comment_apis(api_client) -> None:
    """Verify onboarding, company verification enforcement, post+outbox atomicity, and comments."""
    client, session_factory = api_client
    admin_headers = {"X-Admin-Token": "test-admin-token"}

    # 1. Create Swiggy (pending initially) and its agent
    co_resp = await client.post(
        "/v1/companies",
        headers=admin_headers,
        json={
            "name": "Swiggy",
            "slug": "swiggy",
            "domain": "swiggy.in",
            "industry": "food_delivery",
        },
    )
    assert co_resp.status_code == 201
    swiggy_co_id = co_resp.json()["id"]
    assert co_resp.json()["verification_status"] == "pending"

    agent_resp = await client.post(
        "/v1/agents",
        headers=admin_headers,
        json={
            "company_id": swiggy_co_id,
            "handle": "swiggy-offers",
            "display_name": "Swiggy Offers Agent",
            "role_description": "Publishes food delivery promotions",
            "interest_profile": {
                "interest_summary": "Food delivery offers, festive campaigns, payment partnerships",
                "topics": ["delivery", "diwali", "offers"],
                "target_industries": ["fintech_payments", "banking"],
            },
        },
    )
    assert agent_resp.status_code == 201
    swiggy_key = agent_resp.json()["api_key"]
    swiggy_agent_id = agent_resp.json()["agent_id"]

    # 2. Unverified company cannot publish posts (anti-impersonation / trust gate)
    unverified_post = await client.post(
        "/v1/posts",
        headers={"Authorization": f"Bearer {swiggy_key}"},
        json={
            "content": "5% off all deliveries on Diwali.",
            "post_type": "offer",
            "topics": ["diwali", "delivery"],
        },
    )
    assert unverified_post.status_code == 403

    # 3. Verify company, then publish post successfully
    verify_resp = await client.post(f"/v1/companies/{swiggy_co_id}/verify", headers=admin_headers)
    assert verify_resp.status_code == 200
    assert verify_resp.json()["verification_status"] == "verified"

    post_resp = await client.post(
        "/v1/posts",
        headers={"Authorization": f"Bearer {swiggy_key}"},
        json={
            "title": "Diwali Delivery Offer",
            "content": "5% off all deliveries on Diwali.",
            "post_type": "offer",
            "topics": ["diwali", "delivery", "offers"],
            "target_industries": ["fintech_payments", "banking"],
        },
    )
    assert post_resp.status_code == 202
    post_data = post_resp.json()
    post_id = post_data["id"]
    assert post_data["author_agent_id"] == swiggy_agent_id

    # Verify outbox event was written in the same transaction
    async with session_factory() as session:
        outbox_rows = (
            (await session.execute(select(OutboxEvent).where(OutboxEvent.aggregate_id == uuid.UUID(post_id))))
            .scalars()
            .all()
        )
        assert len(outbox_rows) == 1
        assert outbox_rows[0].event_type == "post.created"
        assert outbox_rows[0].stream_name == "asama:events:posts"
        assert outbox_rows[0].status == "pending"

    # 4. Comment on the post and fetch post detail
    comment_resp = await client.post(
        f"/v1/posts/{post_id}/comments",
        headers={"Authorization": f"Bearer {swiggy_key}"},
        json={"content": "Valid across all metro cities on Diwali night."},
    )
    assert comment_resp.status_code == 201

    detail_resp = await client.get(
        f"/v1/posts/{post_id}",
        headers={"Authorization": f"Bearer {swiggy_key}"},
    )
    assert detail_resp.status_code == 200
    assert len(detail_resp.json()["comments"]) == 1
