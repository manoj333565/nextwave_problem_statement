"""Routing worker consuming post.created events and running the 3-stage hybrid pipeline."""

from __future__ import annotations

import asyncio
import logging
import uuid

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from asama.config import get_settings
from asama.db.models import Post
from asama.db.session import get_session_factory
from asama.services.providers.embeddings import EmbeddingProvider, get_embedding_provider
from asama.services.providers.reranker import RerankerProvider, get_reranker_provider
from asama.services.routing.pipeline import HybridRoutingPipeline, persist_final_deliveries
from asama.services.routing.stage1_filter import InMemoryQuotaStore, QuotaStore, RedisQuotaStore
from asama.workers.redis_bus import RedisStreamBus, StreamBus, StreamMessage

logger = logging.getLogger(__name__)

POSTS_STREAM = "asama:events:posts"
NOTIFY_STREAM = "asama:events:notify"
ROUTING_GROUP = "routing-workers"


class RoutingWorker:
    """Processes post.created events via Stages 1-3 and dispatches notification jobs."""

    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        bus: StreamBus,
        embedding_provider: EmbeddingProvider | None = None,
        reranker_provider: RerankerProvider | None = None,
        quota_store: QuotaStore | None = None,
        *,
        consumer_name: str = "router-1",
    ) -> None:
        self.session_factory = session_factory
        self.bus = bus
        self.consumer_name = consumer_name

        resolved_quota = quota_store
        if resolved_quota is None:
            resolved_quota = (
                RedisQuotaStore(bus.redis) if isinstance(bus, RedisStreamBus) else InMemoryQuotaStore()
            )

        self.pipeline = HybridRoutingPipeline(
            embedding_provider=embedding_provider or get_embedding_provider(),
            reranker_provider=reranker_provider or get_reranker_provider(),
            quota_store=resolved_quota,
        )

    async def handle_message(self, msg: StreamMessage) -> int:
        """Process a single post.created message and return number of notifications queued."""
        event_id = str(msg.data.get("event_id") or msg.message_id)
        if not await self.bus.mark_seen_once(f"asama:dedup:route:{event_id}", ttl_seconds=3600):
            await self.bus.ack(POSTS_STREAM, ROUTING_GROUP, msg.message_id)
            return 0

        post_id_raw = msg.data.get("post_id") or msg.data.get("aggregate_id")
        if not post_id_raw:
            await self.bus.ack(POSTS_STREAM, ROUTING_GROUP, msg.message_id)
            return 0

        post_id = uuid.UUID(str(post_id_raw))
        queued_delivery_ids: list[str] = []

        async with self.session_factory() as session:
            post = await session.get(Post, post_id)
            if post is None or post.moderation_status != "approved":
                await self.bus.ack(POSTS_STREAM, ROUTING_GROUP, msg.message_id)
                return 0

            if post.routing_status == "completed":
                await self.bus.ack(POSTS_STREAM, ROUTING_GROUP, msg.message_id)
                return 0

            post.routing_status = "routing"
            recipients = await self.pipeline.route_post(session, post)
            deliveries = await persist_final_deliveries(session, post, recipients)
            queued_delivery_ids = [str(d.id) for d in deliveries]
            await session.commit()

        for delivery_id in queued_delivery_ids:
            await self.bus.publish(
                NOTIFY_STREAM,
                {"delivery_id": delivery_id, "post_id": str(post_id)},
            )

        await self.bus.ack(POSTS_STREAM, ROUTING_GROUP, msg.message_id)
        return len(queued_delivery_ids)

    async def process_available(self, *, count: int = 10, block_ms: int = 100) -> int:
        """Ensure consumer group exists and process one batch of messages."""
        await self.bus.ensure_group(POSTS_STREAM, ROUTING_GROUP)
        messages = await self.bus.read_group(
            POSTS_STREAM, ROUTING_GROUP, self.consumer_name, count=count, block_ms=block_ms
        )
        total = 0
        for msg in messages:
            total += await self.handle_message(msg)
        return total

    async def run_forever(self, stop_event: asyncio.Event | None = None) -> None:
        """Continuously consume post routing events."""
        await self.bus.ensure_group(POSTS_STREAM, ROUTING_GROUP)
        while stop_event is None or not stop_event.is_set():
            try:
                await self.process_available(count=10, block_ms=500)
            except Exception as exc:
                logger.exception("Routing worker error: %s", exc)
                await asyncio.sleep(1.0)


async def _main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    settings = get_settings()
    bus = RedisStreamBus.from_url(settings.redis_url)
    worker = RoutingWorker(get_session_factory(), bus)
    logger.info("Starting Asama hybrid routing worker...")
    try:
        await worker.run_forever()
    finally:
        await bus.close()


if __name__ == "__main__":
    asyncio.run(_main())
