"""Tests for transactional outbox publisher and Redis stream bus semantics."""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import select

from asama.db.models import OutboxEvent
from asama.workers.outbox_publisher import OutboxPublisher
from asama.workers.redis_bus import InMemoryStreamBus


@pytest.mark.asyncio
async def test_outbox_publisher_relays_pending_events(sqlite_session_factory) -> None:
    """OutboxPublisher claims pending rows, publishes to stream, and marks them published."""
    bus = InMemoryStreamBus()
    agg_id = uuid.uuid4()

    async with sqlite_session_factory() as session:
        session.add(
            OutboxEvent(
                aggregate_type="post",
                aggregate_id=agg_id,
                event_type="post.created",
                stream_name="asama:events:posts",
                payload={"post_id": str(agg_id)},
            )
        )
        await session.commit()

    publisher = OutboxPublisher(sqlite_session_factory, bus)
    count = await publisher.publish_pending_batch()
    assert count == 1

    # Second run finds nothing pending
    assert await publisher.publish_pending_batch() == 0

    await bus.ensure_group("asama:events:posts", "routing-workers")
    msgs = await bus.read_group("asama:events:posts", "routing-workers", "worker-1", block_ms=0)
    assert len(msgs) == 1
    assert msgs[0].data["post_id"] == str(agg_id)
    assert msgs[0].data["event_type"] == "post.created"

    async with sqlite_session_factory() as session:
        row = (await session.execute(select(OutboxEvent))).scalar_one()
        assert row.status == "published"
        assert row.published_at is not None


@pytest.mark.asyncio
async def test_outbox_publisher_backs_off_on_bus_failure(sqlite_session_factory) -> None:
    """Transient publish errors keep row pending with incremented attempt_count and backoff."""

    class FailingBus(InMemoryStreamBus):
        async def publish(self, stream: str, data: dict) -> str:
            raise ConnectionError("Redis unavailable")

    async with sqlite_session_factory() as session:
        session.add(
            OutboxEvent(
                aggregate_type="post",
                aggregate_id=uuid.uuid4(),
                event_type="post.created",
                stream_name="asama:events:posts",
                payload={"post_id": "123"},
            )
        )
        await session.commit()

    publisher = OutboxPublisher(sqlite_session_factory, FailingBus())
    count = await publisher.publish_pending_batch()
    assert count == 0

    async with sqlite_session_factory() as session:
        row = (await session.execute(select(OutboxEvent))).scalar_one()
        assert row.status == "pending"
        assert row.attempt_count == 1
        assert "Redis unavailable" in (row.last_error or "")
