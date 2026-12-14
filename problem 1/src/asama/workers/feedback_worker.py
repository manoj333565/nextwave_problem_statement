"""Feedback worker consuming engagement events and updating guarded learned preferences."""

from __future__ import annotations

import asyncio
import logging
import uuid

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from asama.config import get_settings
from asama.db.session import get_session_factory
from asama.services.feedback import apply_engagement_feedback
from asama.workers.redis_bus import RedisStreamBus, StreamBus, StreamMessage

logger = logging.getLogger(__name__)

FEEDBACK_STREAM = "asama:events:feedback"
FEEDBACK_GROUP = "feedback-workers"


class FeedbackWorker:
    """Processes engagement events and applies guarded EMA preference updates."""

    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        bus: StreamBus,
        *,
        consumer_name: str = "feedback-1",
    ) -> None:
        self.session_factory = session_factory
        self.bus = bus
        self.consumer_name = consumer_name

    async def handle_message(self, msg: StreamMessage) -> bool:
        """Process a single feedback.recorded message."""
        event_id = str(msg.data.get("event_id") or msg.message_id)
        if not await self.bus.mark_seen_once(f"asama:dedup:fb:{event_id}", ttl_seconds=3600):
            await self.bus.ack(FEEDBACK_STREAM, FEEDBACK_GROUP, msg.message_id)
            return False

        eng_raw = msg.data.get("engagement_event_id") or msg.data.get("aggregate_id")
        if not eng_raw:
            await self.bus.ack(FEEDBACK_STREAM, FEEDBACK_GROUP, msg.message_id)
            return False

        eng_id = uuid.UUID(str(eng_raw))
        async with self.session_factory() as session:
            updated = await apply_engagement_feedback(session, eng_id)
            await session.commit()

        await self.bus.ack(FEEDBACK_STREAM, FEEDBACK_GROUP, msg.message_id)
        return updated

    async def process_available(self, *, count: int = 20, block_ms: int = 100) -> int:
        """Process available feedback events; returns count of learned-embedding updates."""
        await self.bus.ensure_group(FEEDBACK_STREAM, FEEDBACK_GROUP)
        messages = await self.bus.read_group(
            FEEDBACK_STREAM, FEEDBACK_GROUP, self.consumer_name, count=count, block_ms=block_ms
        )
        updates = 0
        for msg in messages:
            if await self.handle_message(msg):
                updates += 1
        return updates

    async def run_forever(self, stop_event: asyncio.Event | None = None) -> None:
        """Continuously consume feedback learning events."""
        await self.bus.ensure_group(FEEDBACK_STREAM, FEEDBACK_GROUP)
        while stop_event is None or not stop_event.is_set():
            try:
                await self.process_available(count=20, block_ms=500)
            except Exception as exc:
                logger.exception("Feedback worker error: %s", exc)
                await asyncio.sleep(1.0)


async def _main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    settings = get_settings()
    bus = RedisStreamBus.from_url(settings.redis_url)
    worker = FeedbackWorker(get_session_factory(), bus)
    logger.info("Starting Asama feedback worker...")
    try:
        await worker.run_forever()
    finally:
        await bus.close()


if __name__ == "__main__":
    asyncio.run(_main())
