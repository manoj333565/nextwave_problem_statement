"""Isolated webhook delivery worker with SSRF checks, circuit breakers, retries, and DLQ."""

from __future__ import annotations

import asyncio
import json
import logging
import random
import time
import uuid
from datetime import UTC, datetime, timedelta

import httpx
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from asama.config import get_settings
from asama.db.models import Agent, Company, NotificationDelivery, Post
from asama.db.models.company import utcnow
from asama.db.session import get_session_factory
from asama.services.auth import decrypt_secret
from asama.services.webhooks.circuit_breaker import (
    CircuitBreakerStore,
    InMemoryCircuitBreakerStore,
    RedisCircuitBreakerStore,
)
from asama.services.webhooks.signer import sign_webhook_payload
from asama.services.webhooks.ssrf import SSRFBlockedError, validate_webhook_url
from asama.workers.redis_bus import RedisStreamBus, StreamBus, StreamMessage

logger = logging.getLogger(__name__)

NOTIFY_STREAM = "asama:events:notify"
RETRY_ZSET = "asama:retry:notify"
DLQ_STREAM = "asama:dlq:notifications"
WEBHOOK_GROUP = "webhook-workers"

_NON_RETRYABLE_HTTP = {400, 401, 403, 404, 410}


def compute_backoff_seconds(attempt: int, *, jitter: bool = True) -> float:
    """Compute exponential backoff with full jitter: 5s, 15s, 45s, 135s, 405s (capped 600s)."""
    ceiling = min(600.0, 5.0 * (3 ** max(0, attempt - 1)))
    if not jitter:
        return ceiling
    return random.uniform(max(1.0, ceiling * 0.25), ceiling)


class WebhookWorker:
    """Delivers HMAC-signed post notifications with circuit breakers, backoff retries, and DLQ."""

    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        bus: StreamBus,
        *,
        http_client: httpx.AsyncClient | None = None,
        circuit_breaker: CircuitBreakerStore | None = None,
        consumer_name: str = "webhook-1",
    ) -> None:
        self.session_factory = session_factory
        self.bus = bus
        self._external_client = http_client
        self.consumer_name = consumer_name

        settings = get_settings()
        if circuit_breaker is not None:
            self.cb = circuit_breaker
        elif isinstance(bus, RedisStreamBus):
            self.cb = RedisCircuitBreakerStore(
                bus.redis,
                failure_threshold=settings.circuit_breaker_failure_threshold,
                window_seconds=settings.circuit_breaker_window_seconds,
                cooldown_seconds=settings.circuit_breaker_cooldown_seconds,
            )
        else:
            self.cb = InMemoryCircuitBreakerStore(
                failure_threshold=settings.circuit_breaker_failure_threshold,
                window_seconds=settings.circuit_breaker_window_seconds,
                cooldown_seconds=settings.circuit_breaker_cooldown_seconds,
            )

    async def handle_message(self, msg: StreamMessage) -> bool:
        """Deliver one notification webhook. Returns True if delivered (2xx)."""
        settings = get_settings()
        delivery_id_raw = msg.data.get("delivery_id")
        if not delivery_id_raw:
            await self.bus.ack(NOTIFY_STREAM, WEBHOOK_GROUP, msg.message_id)
            return False

        delivery_id = uuid.UUID(str(delivery_id_raw))
        now = utcnow()

        async with self.session_factory() as session:
            delivery = await session.get(NotificationDelivery, delivery_id)
            if delivery is None or delivery.delivery_status == "delivered":
                await self.bus.ack(NOTIFY_STREAM, WEBHOOK_GROUP, msg.message_id)
                return False

            recipient = await session.get(Agent, delivery.recipient_agent_id)
            post = await session.get(Post, delivery.post_id)
            if recipient is None or post is None:
                await self.bus.ack(NOTIFY_STREAM, WEBHOOK_GROUP, msg.message_id)
                return False

            author = await session.get(Agent, post.author_agent_id)
            author_company = await session.get(Company, post.company_id)

            if not recipient.webhook_url or not recipient.webhook_secret_enc:
                delivery.delivery_status = "pending"
                await session.commit()
                await self.bus.ack(NOTIFY_STREAM, WEBHOOK_GROUP, msg.message_id)
                return False

            recipient_id_str = str(recipient.id)

            # Check per-endpoint circuit breaker before sending
            if not await self.cb.allow_request(recipient_id_str):
                defer_ts = time.time() + settings.circuit_breaker_cooldown_seconds
                delivery.delivery_status = "circuit_open_deferred"
                delivery.next_retry_at = datetime.fromtimestamp(defer_ts, tz=UTC)
                delivery.last_error = "Circuit breaker OPEN; delivery deferred"
                await session.commit()
                await self.bus.schedule_retry(RETRY_ZSET, str(delivery_id), defer_ts)
                await self.bus.ack(NOTIFY_STREAM, WEBHOOK_GROUP, msg.message_id)
                return False

            # SSRF egress check before opening connection
            try:
                validate_webhook_url(recipient.webhook_url)
            except SSRFBlockedError as exc:
                delivery.delivery_status = "dead_lettered"
                delivery.last_error = str(exc)
                await session.commit()
                await self.bus.publish(
                    DLQ_STREAM,
                    {
                        "delivery_id": str(delivery_id),
                        "post_id": str(delivery.post_id),
                        "reason": str(exc),
                    },
                )
                await self.bus.ack(NOTIFY_STREAM, WEBHOOK_GROUP, msg.message_id)
                return False

            delivery.delivery_status = "delivering"
            delivery.attempt_count += 1
            current_attempt = delivery.attempt_count
            await session.commit()

            webhook_url = recipient.webhook_url
            secret = decrypt_secret(recipient.webhook_secret_enc)
            prev_secret: str | None = None
            if (
                recipient.webhook_secret_prev_enc
                and recipient.secret_grace_expires_at is not None
                and recipient.secret_grace_expires_at.replace(tzinfo=UTC) > now
            ):
                prev_secret = decrypt_secret(recipient.webhook_secret_prev_enc)

            payload_obj = {
                "event_type": "post.notification",
                "delivery_id": str(delivery.id),
                "recipient_agent_id": recipient_id_str,
                "recipient_handle": recipient.handle,
                "relevance_score": delivery.stage3_rerank_score,
                "match_reason": delivery.match_reason,
                "post": {
                    "id": str(post.id),
                    "title": post.title,
                    "content": post.content,
                    "post_type": post.post_type,
                    "topics": post.topics,
                    "region_code": post.region_code,
                    "author_handle": author.handle if author else "unknown",
                    "company_name": author_company.name if author_company else "unknown",
                },
            }

        body_bytes = json.dumps(payload_obj, separators=(",", ":"), sort_keys=True).encode("utf-8")
        timestamp = int(time.time())
        sig_header = sign_webhook_payload(
            secret, timestamp, str(delivery_id), body_bytes, prev_secret=prev_secret
        )
        headers = {
            "Content-Type": "application/json",
            "X-Asama-Delivery-Id": str(delivery_id),
            "X-Asama-Timestamp": str(timestamp),
            "X-Asama-Signature": sig_header,
        }

        status_code: int | None = None
        error_msg: str | None = None
        delivered = False

        try:
            if self._external_client is not None:
                resp = await self._external_client.post(webhook_url, content=body_bytes, headers=headers)
            else:
                timeout = httpx.Timeout(settings.webhook_timeout_seconds, connect=3.0)
                async with httpx.AsyncClient(timeout=timeout, follow_redirects=False) as client:
                    resp = await client.post(webhook_url, content=body_bytes, headers=headers)
            status_code = resp.status_code
            delivered = 200 <= status_code < 300
            if not delivered:
                error_msg = f"HTTP {status_code}: {resp.text[:300]}"
        except Exception as exc:
            error_msg = str(exc)[:500]

        send_to_dlq = False
        retry_ts: float | None = None

        async with self.session_factory() as session:
            delivery = await session.get(NotificationDelivery, delivery_id)
            if delivery is not None:
                delivery.last_http_status = status_code
                delivery.last_error = error_msg
                if delivered:
                    delivery.delivery_status = "delivered"
                    delivery.delivered_at = utcnow()
                    delivery.next_retry_at = None
                elif status_code in _NON_RETRYABLE_HTTP or current_attempt >= settings.webhook_max_attempts:
                    delivery.delivery_status = "dead_lettered"
                    delivery.next_retry_at = None
                    send_to_dlq = True
                else:
                    delay = compute_backoff_seconds(current_attempt)
                    retry_dt = utcnow() + timedelta(seconds=delay)
                    delivery.delivery_status = "retrying"
                    delivery.next_retry_at = retry_dt
                    retry_ts = retry_dt.timestamp()
                await session.commit()

        if delivered:
            await self.cb.record_success(recipient_id_str)
        else:
            if status_code not in _NON_RETRYABLE_HTTP:
                await self.cb.record_failure(recipient_id_str)
            if retry_ts is not None:
                await self.bus.schedule_retry(RETRY_ZSET, str(delivery_id), retry_ts)
            if send_to_dlq:
                await self.bus.publish(
                    DLQ_STREAM,
                    {
                        "delivery_id": str(delivery_id),
                        "attempt_count": current_attempt,
                        "last_http_status": status_code,
                        "last_error": error_msg or "Permanent failure",
                    },
                )

        await self.bus.ack(NOTIFY_STREAM, WEBHOOK_GROUP, msg.message_id)
        return delivered

    async def promote_due_retries(self, *, now_ts: float | None = None) -> int:
        """Move due items from retry ZSET back onto the notification delivery stream."""
        ts = time.time() if now_ts is None else now_ts
        due_ids = await self.bus.pop_due_retries(RETRY_ZSET, ts, limit=50)
        for delivery_id in due_ids:
            await self.bus.publish(NOTIFY_STREAM, {"delivery_id": delivery_id, "retry": "true"})
        return len(due_ids)

    async def process_available(self, *, count: int = 10, block_ms: int = 100) -> int:
        """Promote due retries and process available notification jobs."""
        await self.promote_due_retries()
        await self.bus.ensure_group(NOTIFY_STREAM, WEBHOOK_GROUP)
        messages = await self.bus.read_group(
            NOTIFY_STREAM, WEBHOOK_GROUP, self.consumer_name, count=count, block_ms=block_ms
        )
        delivered = 0
        for msg in messages:
            if await self.handle_message(msg):
                delivered += 1
        return delivered

    async def run_forever(self, stop_event: asyncio.Event | None = None) -> None:
        """Continuously process notification delivery jobs and retry promotions."""
        await self.bus.ensure_group(NOTIFY_STREAM, WEBHOOK_GROUP)
        while stop_event is None or not stop_event.is_set():
            try:
                await self.process_available(count=10, block_ms=500)
            except Exception as exc:
                logger.exception("Webhook worker error: %s", exc)
                await asyncio.sleep(1.0)


async def _main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    settings = get_settings()
    bus = RedisStreamBus.from_url(settings.redis_url)
    worker = WebhookWorker(get_session_factory(), bus)
    logger.info("Starting Asama webhook worker...")
    try:
        await worker.run_forever()
    finally:
        await bus.close()


if __name__ == "__main__":
    asyncio.run(_main())
