"""LangGraph workflow orchestrating planning, safe tool execution, and grounded synthesis."""

from __future__ import annotations

from typing import Any

from langgraph.graph import END, START, StateGraph

from app.agents.providers import LLMProvider, MockLLMProvider
from app.agents.router import fallback_tool_requests, validate_planned_requests
from app.agents.state import AgentState
from app.core.config import Settings
from app.schemas.agent import AnswerPayload, HardwareSnapshot, ToolExecutionRecord
from app.schemas.common import AvailabilityStatus, EvidenceRecord, HardwareDomain
from app.services.inspection_service import InspectionService
from app.services.privacy_service import PrivacyService
from app.tools.definitions import DOMAIN_TOOLS


def _summarize_evidence(
    snapshot: HardwareSnapshot,
    domains: list[HardwareDomain],
) -> tuple[list[str], list[str], list[str], list[EvidenceRecord]]:
    confirmed: list[str] = []
    unknown: list[str] = []
    warnings: list[str] = []
    records: list[EvidenceRecord] = []

    for domain in domains:
        model = snapshot.get_domain(domain)
        if model is None or not hasattr(model, "evidence"):
            continue
        for ev in model.evidence:
            if not isinstance(ev, EvidenceRecord):
                continue
            records.append(ev)
            if ev.availability == AvailabilityStatus.AVAILABLE and ev.value_summary:
                confirmed.append(f"{ev.field_name}: {ev.value_summary} (via {ev.source})")
            elif ev.availability == AvailabilityStatus.PERMISSION_DENIED:
                msg = ev.notes or f"{ev.field_name} requires elevated privileges ({ev.source})."
                warnings.append(msg)
                unknown.append(f"{ev.field_name}: permission denied")
            elif ev.availability in {
                AvailabilityStatus.UNAVAILABLE,
                AvailabilityStatus.TOOL_MISSING,
            }:
                unknown.append(ev.notes or f"{ev.field_name}: unavailable")

    return confirmed, unknown, warnings, records


class HardwareAgentGraph:
    """Compiled LangGraph agent for grounded Linux hardware Q&A."""

    def __init__(
        self,
        *,
        inspection_service: InspectionService,
        provider: LLMProvider | None = None,
        privacy_service: PrivacyService | None = None,
        settings: Settings | None = None,
    ) -> None:
        self._inspection = inspection_service
        self._settings = settings or Settings()
        self._provider: LLMProvider = provider or MockLLMProvider()
        self._privacy = privacy_service or PrivacyService(
            strict_privacy=self._settings.privacy_mode == "strict"
        )
        self._graph = self._compile_graph()

    def _node_plan_tools(self, state: AgentState) -> dict[str, Any]:
        decision = self._provider.plan_tools(
            state["user_query"],
            history=state["history"],
            last_domains=state["last_inspected_domains"],
            available_tools=list(DOMAIN_TOOLS.values()),
        )
        requests = decision.selected_tools
        if not requests:
            requests = fallback_tool_requests(
                state["user_query"],
                state["last_inspected_domains"],
            )
        return {"planned_requests": requests}

    def _node_execute_tools(self, state: AgentState) -> dict[str, Any]:
        valid_requests, rejected_records = validate_planned_requests(state["planned_requests"])
        snapshot = state["hardware_snapshot"]
        executions: list[ToolExecutionRecord] = list(rejected_records)
        active_domains: list[HardwareDomain] = []

        for req in valid_requests:
            snapshot, records = self._inspection.execute_tool_request(req, snapshot=snapshot)
            executions.extend(records)
            for rec in records:
                for dom in rec.domains:
                    if dom not in active_domains:
                        active_domains.append(dom)

        # If all proposed tools were blocked and none succeeded, do not reuse stale unrelated data.
        updated_last_domains = active_domains if active_domains else state["last_inspected_domains"]
        return {
            "hardware_snapshot": snapshot,
            "active_domains": active_domains,
            "tool_executions": executions,
            "last_inspected_domains": updated_last_domains,
        }

    def _node_synthesize_answer(self, state: AgentState) -> dict[str, Any]:
        active_domains = state["active_domains"]
        snapshot = state["hardware_snapshot"]

        if not active_domains:
            framed = self._privacy.serialize_snapshot(
                HardwareSnapshot(),
                domains=[],
                apply_redaction=self._provider.requires_cloud_privacy,
            )
        else:
            framed = self._privacy.serialize_snapshot(
                snapshot,
                domains=active_domains,
                apply_redaction=self._provider.requires_cloud_privacy,
            )

        answer_text = self._provider.synthesize_answer(
            state["user_query"],
            framed_evidence_json=framed,
            history=state["history"],
        )

        confirmed, unknown, warnings, evidence = _summarize_evidence(snapshot, active_domains)
        if not active_domains and "could not verify" not in answer_text.lower():
            answer_text = (
                "I could not verify this information from the available system data.\n"
                + answer_text
            )

        payload = AnswerPayload(
            answer_text=answer_text,
            domains_used=active_domains,
            confirmed_facts=confirmed,
            unknown_items=unknown,
            permission_warnings=warnings,
            evidence=evidence,
            tool_executions=state["tool_executions"],
        )
        return {
            "framed_evidence": framed,
            "answer_payload": payload,
        }

    def _compile_graph(self) -> Any:
        builder: StateGraph[AgentState] = StateGraph(AgentState)
        builder.add_node("plan_tools", self._node_plan_tools)
        builder.add_node("execute_tools", self._node_execute_tools)
        builder.add_node("synthesize_answer", self._node_synthesize_answer)

        builder.add_edge(START, "plan_tools")
        builder.add_edge("plan_tools", "execute_tools")
        builder.add_edge("execute_tools", "synthesize_answer")
        builder.add_edge("synthesize_answer", END)
        return builder.compile()

    def run_turn(
        self,
        query: str,
        *,
        session_id: str = "default",
        history: list[dict[str, str]] | None = None,
        snapshot: HardwareSnapshot | None = None,
        last_domains: list[HardwareDomain] | None = None,
    ) -> tuple[AnswerPayload, HardwareSnapshot, list[HardwareDomain]]:
        """Execute a single user turn through the compiled LangGraph workflow."""
        initial_state: AgentState = {
            "session_id": session_id,
            "user_query": query,
            "history": list(history or []),
            "last_inspected_domains": list(last_domains or []),
            "hardware_snapshot": snapshot or HardwareSnapshot(),
            "planned_requests": [],
            "active_domains": [],
            "tool_executions": [],
            "framed_evidence": "",
            "answer_payload": None,
        }
        result: dict[str, Any] = self._graph.invoke(initial_state)
        payload = result["answer_payload"]
        assert isinstance(payload, AnswerPayload)
        return (
            payload,
            result["hardware_snapshot"],
            result["last_inspected_domains"],
        )
