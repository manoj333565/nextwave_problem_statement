"""Transactional outbox publisher relaying committed DB events to Redis Streams."""

from __future__ import annotations

import asyncio
import logging
from datetime import timedelta

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from asama.config import get_settings
from asama.db.models import OutboxEvent
from asama.db.models.company import utcnow
from asama.db.session import get_session_factory
from asama.workers.redis_bus import RedisStreamBus, StreamBus

logger = logging.getLogger(__name__)


class OutboxPublisher:
    """Polls pending outbox_events and publishes them reliably to Redis Streams."""

    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        bus: StreamBus,
        *,
        batch_size: int = 100,
    ) -> None:
        self.session_factory = session_factory
        self.bus = bus
        self.batch_size = batch_size

    async def publish_pending_batch(self) -> int:
        """Claim and publish up to batch_size pending outbox events."""
        published_count = 0
        now = utcnow()

        async with self.session_factory() as session:
            dialect = session.bind.dialect.name if session.bind is not None else "postgresql"
            stmt = (
                select(OutboxEvent)
                .where(OutboxEvent.status == "pending", OutboxEvent.available_at <= now)
                .order_by(OutboxEvent.created_at.asc())
                .limit(self.batch_size)
            )
            if dialect == "postgresql":
                stmt = stmt.with_for_update(skip_locked=True)

            rows = list((await session.execute(stmt)).scalars().all())
            for row in rows:
                envelope = {
                    "event_id": str(row.id),
                    "event_type": row.event_type,
                    "aggregate_type": row.aggregate_type,
                    "aggregate_id": str(row.aggregate_id),
                    **row.payload,
                }
                try:
                    await self.bus.publish(row.stream_name, envelope)
                    row.status = "published"
                    row.published_at = utcnow()
                    row.last_error = None
                    published_count += 1
                except Exception as exc:
                    row.attempt_count += 1
                    row.last_error = str(exc)[:500]
                    backoff_sec = min(60, 2 ** min(row.attempt_count, 6))
                    row.available_at = utcnow() + timedelta(seconds=backoff_sec)
                    logger.warning("Outbox publish failed for event %s: %s", row.id, exc)

            await session.commit()

        return published_count

    async def run_forever(self, stop_event: asyncio.Event | None = None) -> None:
        """Continuously relay outbox events until stop_event is set."""
        poll_interval = get_settings().outbox_poll_interval_seconds
        while stop_event is None or not stop_event.is_set():
            try:
                count = await self.publish_pending_batch()
                if count == 0:
                    await asyncio.sleep(poll_interval)
            except Exception as exc:
                logger.exception("Outbox publisher loop error: %s", exc)
                await asyncio.sleep(1.0)


async def _main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    settings = get_settings()
    bus = RedisStreamBus.from_url(settings.redis_url)
    publisher = OutboxPublisher(
        get_session_factory(),
        bus,
        batch_size=settings.outbox_batch_size,
    )
    logger.info("Starting Asama outbox publisher...")
    try:
        await publisher.run_forever()
    finally:
        await bus.close()


if __name__ == "__main__":
    asyncio.run(_main())
