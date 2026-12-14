"""Conversation session management for multi-turn HardwareGPT interactions."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Protocol
from uuid import uuid4

from pydantic import BaseModel, Field

from app.schemas.agent import AnswerPayload, HardwareSnapshot
from app.schemas.common import HardwareDomain


class AgentRunner(Protocol):
    """Protocol implemented by HardwareAgentGraph for single-turn execution."""

    def run_turn(
        self,
        query: str,
        *,
        session_id: str = "default",
        history: list[dict[str, str]] | None = None,
        snapshot: HardwareSnapshot | None = None,
        last_domains: list[HardwareDomain] | None = None,
    ) -> tuple[AnswerPayload, HardwareSnapshot, list[HardwareDomain]]: ...


class ConversationSession(BaseModel):
    """Per-conversation state retaining message history and hardware snapshot cache."""

    session_id: str = Field(default_factory=lambda: str(uuid4()))
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    updated_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    history: list[dict[str, str]] = Field(default_factory=list)
    snapshot: HardwareSnapshot = Field(default_factory=HardwareSnapshot)
    last_inspected_domains: list[HardwareDomain] = Field(default_factory=list)
    last_answer: AnswerPayload | None = None


class ConversationService:
    """Manages multi-turn sessions, contextual history, and snapshot reuse."""

    def __init__(self, agent: AgentRunner, *, max_history_turns: int = 20) -> None:
        self._agent = agent
        self._max_history_messages = max_history_turns * 2
        self._sessions: dict[str, ConversationSession] = {}

    def create_session(self, session_id: str | None = None) -> ConversationSession:
        """Create and register a new conversation session."""
        sid = session_id or str(uuid4())
        session = ConversationSession(session_id=sid)
        self._sessions[sid] = session
        return session

    def get_or_create_session(self, session_id: str = "default") -> ConversationSession:
        """Return an existing session or initialize a fresh one for `session_id`."""
        if session_id not in self._sessions:
            return self.create_session(session_id=session_id)
        return self._sessions[session_id]

    def clear_session(self, session_id: str) -> None:
        """Reset conversation history and cached hardware snapshot for `session_id`."""
        self._sessions[session_id] = ConversationSession(session_id=session_id)

    def invalidate_cache(
        self,
        session_id: str,
        *,
        domains: list[HardwareDomain] | None = None,
    ) -> None:
        """Clear cached hardware inspection data (all domains or specific domains)."""
        session = self.get_or_create_session(session_id)
        if domains is None:
            session.snapshot = HardwareSnapshot()
            return
        for domain in domains:
            setattr(session.snapshot, domain.value, None)

    def ask(self, query: str, *, session_id: str = "default") -> AnswerPayload:
        """Process a user message in `session_id`, updating history and cached state."""
        cleaned_query = query.strip()
        session = self.get_or_create_session(session_id)

        payload, updated_snapshot, updated_domains = self._agent.run_turn(
            cleaned_query,
            session_id=session.session_id,
            history=session.history,
            snapshot=session.snapshot,
            last_domains=session.last_inspected_domains,
        )

        session.snapshot = updated_snapshot
        session.last_inspected_domains = updated_domains
        session.last_answer = payload
        session.history.append({"role": "user", "content": cleaned_query})
        session.history.append({"role": "assistant", "content": payload.answer_text})
        if len(session.history) > self._max_history_messages:
            session.history = session.history[-self._max_history_messages :]
        session.updated_at = datetime.now(UTC)

        return payload
