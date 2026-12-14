"""LangGraph state definition for HardwareGPT conversations."""

from __future__ import annotations

from typing import TypedDict

from app.schemas.agent import (
    AnswerPayload,
    HardwareSnapshot,
    ToolExecutionRecord,
    ToolRequest,
)
from app.schemas.common import HardwareDomain


class AgentState(TypedDict):
    """Typed state passed across LangGraph agent nodes."""

    session_id: str
    user_query: str
    history: list[dict[str, str]]
    last_inspected_domains: list[HardwareDomain]
    hardware_snapshot: HardwareSnapshot
    planned_requests: list[ToolRequest]
    active_domains: list[HardwareDomain]
    tool_executions: list[ToolExecutionRecord]
    framed_evidence: str
    answer_payload: AnswerPayload | None
