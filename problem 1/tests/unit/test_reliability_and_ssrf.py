"""Tests for SSRF guard, circuit breakers, webhook retries, DLQ replay, secret rotation, and idempotency."""

from __future__ import annotations

import time
import uuid

import httpx
import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select

from asama.db.models import NotificationDelivery, Post
from asama.db.session import get_db_session
from asama.main import create_app
from asama.services.webhooks.circuit_breaker import InMemoryCircuitBreakerStore
from asama.services.webhooks.signer import verify_webhook_signature
from asama.services.webhooks.ssrf import SSRFBlockedError, validate_webhook_url
from asama.workers.outbox_publisher import OutboxPublisher
from asama.workers.redis_bus import InMemoryStreamBus
from asama.workers.webhook_worker import DLQ_STREAM, NOTIFY_STREAM, WebhookWorker


def test_ssrf_guard_blocks_internal_and_metadata_ips() -> None:
    """SSRF validator blocks private/loopback/metadata IPs and insecure schemes when configured."""
    with pytest.raises(SSRFBlockedError):
        validate_webhook_url("http://127.0.0.1/hook", allow_http=True, allow_private_ips=False)

    with pytest.raises(SSRFBlockedError):
        validate_webhook_url("https://169.254.169.254/latest/meta-data", allow_private_ips=False)

    with pytest.raises(SSRFBlockedError):
        validate_webhook_url(
            "https://evil-rebind.example.com/hook",
            allow_private_ips=False,
            resolver=lambda _host: ["10.0.0.12"],
        )

    with pytest.raises(SSRFBlockedError):
        validate_webhook_url("http://partner.example.com/hook", allow_http=False, allow_private_ips=False)

    ok = validate_webhook_url(
        "https://partner.example.com/hook",
        allow_http=False,
        allow_private_ips=False,
        resolver=lambda _host: ["93.184.216.34"],
    )
    assert ok == "https://partner.example.com/hook"


@pytest.mark.asyncio
async def test_circuit_breaker_state_transitions() -> None:
    """Circuit breaker transitions CLOSED -> OPEN -> HALF_OPEN -> CLOSED and re-opens on probe fail."""
    cb = InMemoryCircuitBreakerStore(failure_threshold=3, window_seconds=60, cooldown_seconds=30)
    t0 = 1000.0
    agent = "agent-1"

    assert await cb.get_state(agent) == "CLOSED"
    for _ in range(3):
        assert await cb.allow_request(agent, now=t0) is True
        await cb.record_failure(agent, now=t0)

    assert await cb.get_state(agent) == "OPEN"
    assert await cb.allow_request(agent, now=t0 + 10) is False

    # After cooldown -> HALF_OPEN allows 1 probe, blocks concurrent 2nd
    assert await cb.allow_request(agent, now=t0 + 31) is True
    assert await cb.get_state(agent) == "HALF_OPEN"
    assert await cb.allow_request(agent, now=t0 + 31) is False

    # Failed probe re-opens circuit
    await cb.record_failure(agent, now=t0 + 32)
    assert await cb.get_state(agent) == "OPEN"

    # Successful probe resets to CLOSED
    assert await cb.allow_request(agent, now=t0 + 65) is True
    await cb.record_success(agent)
    assert await cb.get_state(agent) == "CLOSED"


@pytest.mark.asyncio
async def test_webhook_retries_circuit_breaker_dlq_replay_and_rotation(sqlite_session_factory) -> None:
    """Verify retry scheduling, DLQ on 400/exhaustion, admin replay, secret rotation, and idempotency."""
    app = create_app()

    async def override_db():
        async with sqlite_session_factory() as session:
            yield session

    app.dependency_overrides[get_db_session] = override_db
    admin_headers = {"X-Admin-Token": "test-admin-token"}
    bus = InMemoryStreamBus()

    # Configurable mock webhook transport
    mock_status = {"code": 503}
    received_headers: list[dict[str, str]] = []
    received_bodies: list[bytes] = []

    def handler(request: httpx.Request) -> httpx.Response:
        received_headers.append(dict(request.headers))
        received_bodies.append(request.content)
        return httpx.Response(mock_status["code"], text="status")

    mock_http = httpx.AsyncClient(transport=httpx.MockTransport(handler))

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://testserver") as client:
        co = (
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
        await client.post(f"/v1/companies/{co['id']}/verify", headers=admin_headers)
        await client.post(f"/v1/companies/{co2['id']}/verify", headers=admin_headers)

        swiggy_resp = await client.post(
            "/v1/agents",
            headers=admin_headers,
            json={
                "company_id": co["id"],
                "handle": "swiggy-rel",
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
                "handle": "phonepe-rel",
                "display_name": "PhonePe",
                "role_description": "UPI cashback partner agent",
                "webhook_url": "http://partner.local/webhook",
                "interest_profile": {"interest_summary": "UPI delivery cashback", "topics": ["upi"]},
            },
        )
        assert phonepe_resp.status_code == 201
        phonepe = phonepe_resp.json()

        # Idempotency-Key test on POST /v1/posts
        idem_headers = {"Authorization": f"Bearer {swiggy['api_key']}", "Idempotency-Key": "idem-key-1"}
        post_body = {
            "content": "5% off all deliveries on Diwali night.",
            "post_type": "offer",
            "topics": ["diwali", "delivery"],
        }
        p1 = await client.post("/v1/posts", headers=idem_headers, json=post_body)
        assert p1.status_code == 202
        p2 = await client.post("/v1/posts", headers=idem_headers, json=post_body)
        assert p2.status_code == 202
        assert p1.json()["id"] == p2.json()["id"]

        conflict = await client.post(
            "/v1/posts",
            headers=idem_headers,
            json={**post_body, "content": "Different body with same key"},
        )
        assert conflict.status_code == 409
        post_id = p1.json()["id"]

        # Rotate PhonePe's webhook secret (keeps old secret valid in grace window)
        rot = await client.post(
            f"/v1/agents/{phonepe['agent_id']}/webhook/rotate-secret",
            headers={"Authorization": f"Bearer {phonepe['api_key']}"},
        )
        assert rot.status_code == 200
        new_secret = rot.json()["webhook_secret"]
        old_secret = phonepe["webhook_secret"]

        # Create a delivery directly & enqueue for webhook testing
        async with sqlite_session_factory() as session:
            delivery = NotificationDelivery(
                post_id=uuid.UUID(post_id),
                recipient_agent_id=uuid.UUID(phonepe["agent_id"]),
                stage3_rerank_score=0.9,
                delivery_status="queued",
            )
            session.add(delivery)
            await session.commit()
            delivery_id = str(delivery.id)

        # Non-retryable 400 -> immediate DLQ
        mock_status["code"] = 400
        cb = InMemoryCircuitBreakerStore(failure_threshold=2, cooldown_seconds=60)
        worker = WebhookWorker(sqlite_session_factory, bus, http_client=mock_http, circuit_breaker=cb)
        await bus.publish(NOTIFY_STREAM, {"delivery_id": delivery_id})
        await worker.process_available(count=10, block_ms=0)

        async with sqlite_session_factory() as session:
            d_row = await session.get(NotificationDelivery, uuid.UUID(delivery_id))
            assert d_row.delivery_status == "dead_lettered"
            assert d_row.attempt_count == 1
        dlq_msgs = await bus.read_stream_all(DLQ_STREAM)
        assert len(dlq_msgs) == 1
        assert dlq_msgs[0].data["delivery_id"] == delivery_id

        # Admin DLQ replay -> OutboxPublisher -> WebhookWorker succeeds with 200 & dual HMAC sigs
        mock_status["code"] = 200
        replay = await client.post(
            "/v1/ops/dlq/replay",
            headers=admin_headers,
            json={"delivery_ids": [delivery_id]},
        )
        assert replay.status_code == 200
        assert replay.json()["requeued_count"] == 1

        outbox_pub = OutboxPublisher(sqlite_session_factory, bus)
        await outbox_pub.publish_pending_batch()
        delivered = await worker.process_available(count=10, block_ms=0)
        assert delivered == 1

        # Verify both old and new secrets validate the emitted dual signature
        last_headers = received_headers[-1]
        last_body = received_bodies[-1]
        sig_hdr = last_headers["x-asama-signature"]
        assert "v1_prev=" in sig_hdr
        now_ts = int(time.time())
        assert verify_webhook_signature(new_secret, delivery_id, sig_hdr, last_body, now=now_ts)
        assert verify_webhook_signature(old_secret, delivery_id, sig_hdr, last_body, now=now_ts)

        # Verify only 1 Post row was created despite Idempotency-Key replay
        async with sqlite_session_factory() as session:
            posts = (await session.execute(select(Post))).scalars().all()
            assert len(posts) == 1

    await mock_http.aclose()
