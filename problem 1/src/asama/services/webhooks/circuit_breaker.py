"""Per-endpoint webhook circuit breakers (CLOSED / OPEN / HALF_OPEN)."""

from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Protocol


@dataclass
class CircuitState:
    """Circuit breaker snapshot for one agent webhook endpoint."""

    state: str = "CLOSED"  # CLOSED | OPEN | HALF_OPEN
    failures: int = 0
    window_start: float = 0.0
    opened_at: float = 0.0
    probe_in_flight: bool = False


class CircuitBreakerStore(Protocol):
    """Protocol for per-agent webhook circuit breaker state."""

    async def allow_request(self, agent_id: str, *, now: float | None = None) -> bool:
        """Return True if a delivery attempt is allowed right now."""

    async def record_success(self, agent_id: str) -> None:
        """Reset circuit breaker to CLOSED on successful delivery."""

    async def record_failure(self, agent_id: str, *, now: float | None = None) -> str:
        """Record delivery failure and return resulting state ('CLOSED' or 'OPEN')."""

    async def get_state(self, agent_id: str) -> str:
        """Inspect current state string."""


class InMemoryCircuitBreakerStore:
    """In-memory per-endpoint circuit breaker for deterministic unit & E2E tests."""

    def __init__(
        self,
        *,
        failure_threshold: int = 5,
        window_seconds: int = 60,
        cooldown_seconds: int = 120,
    ) -> None:
        self.failure_threshold = failure_threshold
        self.window_seconds = window_seconds
        self.cooldown_seconds = cooldown_seconds
        self._states: dict[str, CircuitState] = {}

    async def get_state(self, agent_id: str) -> str:
        return self._states.get(agent_id, CircuitState()).state

    async def allow_request(self, agent_id: str, *, now: float | None = None) -> bool:
        ts = time.time() if now is None else now
        entry = self._states.setdefault(agent_id, CircuitState())
        if entry.state == "CLOSED":
            return True
        if entry.state == "OPEN":
            if ts - entry.opened_at >= self.cooldown_seconds:
                entry.state = "HALF_OPEN"
                entry.probe_in_flight = True
                return True
            return False
        # HALF_OPEN: allow only 1 probe at a time
        if not entry.probe_in_flight:
            entry.probe_in_flight = True
            return True
        return False

    async def record_success(self, agent_id: str) -> None:
        self._states[agent_id] = CircuitState(state="CLOSED")

    async def record_failure(self, agent_id: str, *, now: float | None = None) -> str:
        ts = time.time() if now is None else now
        entry = self._states.setdefault(agent_id, CircuitState())

        if entry.state == "HALF_OPEN":
            entry.state = "OPEN"
            entry.opened_at = ts
            entry.probe_in_flight = False
            return "OPEN"

        if ts - entry.window_start > self.window_seconds:
            entry.window_start = ts
            entry.failures = 0

        entry.failures += 1
        if entry.failures >= self.failure_threshold:
            entry.state = "OPEN"
            entry.opened_at = ts
            entry.probe_in_flight = False
        return entry.state


class RedisCircuitBreakerStore:
    """Redis Hash-backed per-endpoint circuit breaker (asama:cb:{agent_id})."""

    def __init__(
        self,
        redis_client,
        *,
        failure_threshold: int = 5,
        window_seconds: int = 60,
        cooldown_seconds: int = 120,
    ) -> None:
        self.redis = redis_client
        self.failure_threshold = failure_threshold
        self.window_seconds = window_seconds
        self.cooldown_seconds = cooldown_seconds

    @staticmethod
    def _key(agent_id: str) -> str:
        return f"asama:cb:{agent_id}"

    async def get_state(self, agent_id: str) -> str:
        val = await self.redis.hget(self._key(agent_id), "state")
        return str(val or "CLOSED")

    async def allow_request(self, agent_id: str, *, now: float | None = None) -> bool:
        ts = time.time() if now is None else now
        key = self._key(agent_id)
        data = await self.redis.hgetall(key)
        state = data.get("state", "CLOSED")
        if state == "CLOSED":
            return True
        if state == "OPEN":
            opened_at = float(data.get("opened_at", 0.0))
            if ts - opened_at >= self.cooldown_seconds:
                await self.redis.hset(key, mapping={"state": "HALF_OPEN", "probe_in_flight": "1"})
                return True
            return False
        probe = data.get("probe_in_flight", "0")
        if probe != "1":
            await self.redis.hset(key, "probe_in_flight", "1")
            return True
        return False

    async def record_success(self, agent_id: str) -> None:
        await self.redis.hset(
            self._key(agent_id),
            mapping={"state": "CLOSED", "failures": "0", "probe_in_flight": "0"},
        )

    async def record_failure(self, agent_id: str, *, now: float | None = None) -> str:
        ts = time.time() if now is None else now
        key = self._key(agent_id)
        data = await self.redis.hgetall(key)
        state = data.get("state", "CLOSED")

        if state == "HALF_OPEN":
            await self.redis.hset(
                key,
                mapping={"state": "OPEN", "opened_at": str(ts), "probe_in_flight": "0"},
            )
            return "OPEN"

        window_start = float(data.get("window_start", 0.0))
        failures = int(data.get("failures", 0))
        if ts - window_start > self.window_seconds:
            window_start = ts
            failures = 0

        failures += 1
        new_state = "OPEN" if failures >= self.failure_threshold else "CLOSED"
        mapping = {
            "state": new_state,
            "failures": str(failures),
            "window_start": str(window_start),
            "probe_in_flight": "0",
        }
        if new_state == "OPEN":
            mapping["opened_at"] = str(ts)
        await self.redis.hset(key, mapping=mapping)
        return new_state
