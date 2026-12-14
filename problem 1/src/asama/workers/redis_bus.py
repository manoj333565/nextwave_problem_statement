"""Redis Streams abstraction with production Redis and in-memory test implementations."""

from __future__ import annotations

import asyncio
import json
import time
from collections import defaultdict
from dataclasses import dataclass
from typing import Any, Protocol

import redis.asyncio as aioredis
from redis.exceptions import ResponseError

from asama.config import get_settings


@dataclass(frozen=True)
class StreamMessage:
    """Normalized message read from a stream."""

    stream: str
    message_id: str
    data: dict[str, Any]


class StreamBus(Protocol):
    """Protocol for stream-based async event processing."""

    async def publish(self, stream: str, data: dict[str, Any]) -> str:
        """Publish an event dict to a stream and return its message ID."""

    async def ensure_group(self, stream: str, group: str) -> None:
        """Create consumer group and stream if missing."""

    async def read_group(
        self,
        stream: str,
        group: str,
        consumer: str,
        *,
        count: int = 10,
        block_ms: int = 1000,
    ) -> list[StreamMessage]:
        """Read pending/new messages for a consumer group."""

    async def ack(self, stream: str, group: str, message_id: str) -> None:
        """Acknowledge message processing."""

    async def mark_seen_once(self, key: str, ttl_seconds: int = 3600) -> bool:
        """Return True on first observation of key within TTL, False if already seen."""

    async def schedule_retry(self, zset_key: str, member: str, ready_at_ts: float) -> None:
        """Schedule an item for delayed retry in a sorted set."""

    async def pop_due_retries(self, zset_key: str, now_ts: float, *, limit: int = 50) -> list[str]:
        """Atomically pop retry items whose score <= now_ts."""

    async def read_stream_all(self, stream: str, *, count: int = 100) -> list[StreamMessage]:
        """Inspect recent entries in a stream (e.g., DLQ inspection/replay)."""


class RedisStreamBus:
    """Production Redis Streams implementation using redis.asyncio."""

    def __init__(self, redis_client: aioredis.Redis) -> None:
        self.redis = redis_client

    @classmethod
    def from_url(cls, url: str | None = None) -> RedisStreamBus:
        client = aioredis.from_url(url or get_settings().redis_url, decode_responses=True)
        return cls(client)

    async def publish(self, stream: str, data: dict[str, Any]) -> str:
        serialized = {k: (json.dumps(v) if isinstance(v, (dict, list)) else str(v)) for k, v in data.items()}
        msg_id = await self.redis.xadd(stream, serialized)
        return str(msg_id)

    async def ensure_group(self, stream: str, group: str) -> None:
        try:
            await self.redis.xgroup_create(stream, group, id="0", mkstream=True)
        except ResponseError as exc:
            if "BUSYGROUP" not in str(exc):
                raise

    async def read_group(
        self,
        stream: str,
        group: str,
        consumer: str,
        *,
        count: int = 10,
        block_ms: int = 1000,
    ) -> list[StreamMessage]:
        raw = await self.redis.xreadgroup(
            groupname=group,
            consumername=consumer,
            streams={stream: ">"},
            count=count,
            block=block_ms,
        )
        messages: list[StreamMessage] = []
        for stream_name, entries in raw:
            for msg_id, fields in entries:
                parsed: dict[str, Any] = {}
                for k, v in fields.items():
                    if isinstance(v, str) and v.startswith(("{", "[")):
                        try:
                            parsed[k] = json.loads(v)
                            continue
                        except json.JSONDecodeError:
                            pass
                    parsed[k] = v
                messages.append(StreamMessage(stream=stream_name, message_id=msg_id, data=parsed))
        return messages

    async def ack(self, stream: str, group: str, message_id: str) -> None:
        await self.redis.xack(stream, group, message_id)

    async def mark_seen_once(self, key: str, ttl_seconds: int = 3600) -> bool:
        was_set = await self.redis.set(key, "1", ex=ttl_seconds, nx=True)
        return bool(was_set)

    async def schedule_retry(self, zset_key: str, member: str, ready_at_ts: float) -> None:
        await self.redis.zadd(zset_key, {member: ready_at_ts})

    async def pop_due_retries(self, zset_key: str, now_ts: float, *, limit: int = 50) -> list[str]:
        due = await self.redis.zrangebyscore(zset_key, "-inf", now_ts, start=0, num=limit)
        if due:
            await self.redis.zrem(zset_key, *due)
        return [str(item) for item in due]

    async def read_stream_all(self, stream: str, *, count: int = 100) -> list[StreamMessage]:
        entries = await self.redis.xrange(stream, min="-", max="+", count=count)
        return [StreamMessage(stream=stream, message_id=mid, data=dict(fields)) for mid, fields in entries]

    async def close(self) -> None:
        await self.redis.aclose()


class InMemoryStreamBus:
    """In-memory Redis Streams double for fast deterministic unit and E2E tests."""

    def __init__(self) -> None:
        self._streams: dict[str, list[tuple[str, dict[str, Any]]]] = defaultdict(list)
        self._cursors: dict[tuple[str, str], int] = defaultdict(int)
        self._dedup: dict[str, float] = {}
        self._zsets: dict[str, dict[str, float]] = defaultdict(dict)
        self._seq = 0

    async def publish(self, stream: str, data: dict[str, Any]) -> str:
        self._seq += 1
        msg_id = f"{self._seq}-0"
        self._streams[stream].append((msg_id, dict(data)))
        return msg_id

    async def ensure_group(self, stream: str, group: str) -> None:
        _ = self._cursors[(stream, group)]

    async def read_group(
        self,
        stream: str,
        group: str,
        consumer: str,
        *,
        count: int = 10,
        block_ms: int = 1000,
    ) -> list[StreamMessage]:
        _ = consumer
        entries = self._streams.get(stream, [])
        idx = self._cursors[(stream, group)]
        if idx >= len(entries) and block_ms > 0:
            await asyncio.sleep(min(block_ms / 1000.0, 0.01))
        batch = entries[idx : idx + count]
        self._cursors[(stream, group)] = idx + len(batch)
        return [StreamMessage(stream=stream, message_id=mid, data=dict(fields)) for mid, fields in batch]

    async def ack(self, stream: str, group: str, message_id: str) -> None:
        _ = (stream, group, message_id)

    async def mark_seen_once(self, key: str, ttl_seconds: int = 3600) -> bool:
        now = time.monotonic()
        exp = self._dedup.get(key)
        if exp is not None and exp > now:
            return False
        self._dedup[key] = now + ttl_seconds
        return True

    async def schedule_retry(self, zset_key: str, member: str, ready_at_ts: float) -> None:
        self._zsets[zset_key][member] = ready_at_ts

    async def pop_due_retries(self, zset_key: str, now_ts: float, *, limit: int = 50) -> list[str]:
        bucket = self._zsets.get(zset_key, {})
        due = sorted(
            [(score, member) for member, score in bucket.items() if score <= now_ts],
            key=lambda x: x[0],
        )[:limit]
        result = [member for _, member in due]
        for member in result:
            bucket.pop(member, None)
        return result

    async def read_stream_all(self, stream: str, *, count: int = 100) -> list[StreamMessage]:
        entries = self._streams.get(stream, [])[:count]
        return [StreamMessage(stream=stream, message_id=mid, data=dict(fields)) for mid, fields in entries]
