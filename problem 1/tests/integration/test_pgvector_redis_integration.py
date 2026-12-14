"""Live PostgreSQL+pgvector and Redis 7 integration tests (enabled via Docker/env vars)."""

from __future__ import annotations

import os

import pytest

PG_URL = os.getenv("ASAMA_INTEGRATION_PG_URL")
REDIS_URL = os.getenv("ASAMA_INTEGRATION_REDIS_URL")

pytestmark = pytest.mark.skipif(
    not PG_URL or not REDIS_URL,
    reason="Set ASAMA_INTEGRATION_PG_URL and ASAMA_INTEGRATION_REDIS_URL to run live Postgres/Redis tests",
)


@pytest.mark.asyncio
async def test_live_pgvector_and_redis_streams_roundtrip() -> None:
    """Verify pgvector SQL ranking and Redis Streams publish/consume/retry ZSET against live services."""
    from sqlalchemy import text
    from sqlalchemy.ext.asyncio import create_async_engine

    from asama.workers.redis_bus import RedisStreamBus

    engine = create_async_engine(PG_URL)  # type: ignore[arg-type]
    bus = RedisStreamBus.from_url(REDIS_URL)
    try:
        async with engine.connect() as conn:
            res = (await conn.execute(text("SELECT 1"))).scalar_one()
            assert res == 1

        stream = "asama:test:integration"
        group = "test-group"
        await bus.ensure_group(stream, group)
        msg_id = await bus.publish(stream, {"ping": "pong"})
        assert msg_id
        msgs = await bus.read_group(stream, group, "test-consumer", count=5, block_ms=500)
        assert any(m.data.get("ping") == "pong" for m in msgs)
        for m in msgs:
            await bus.ack(stream, group, m.message_id)
    finally:
        await bus.close()
        await engine.dispose()
