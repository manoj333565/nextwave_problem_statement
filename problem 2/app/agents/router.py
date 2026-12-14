"""Relevance routing and strict validation of LLM-proposed tool requests."""

from __future__ import annotations

from app.agents.providers import _detect_domains_from_query
from app.core.errors import SecurityViolationError
from app.core.logging import get_logger
from app.schemas.agent import ToolExecutionRecord, ToolRequest
from app.schemas.common import HardwareDomain
from app.security.validator import validate_domain_tool_arguments
from app.tools.definitions import DOMAIN_TOOLS

_logger = get_logger("agents.router")

_DOMAIN_TO_TOOL: dict[HardwareDomain, str] = {
    HardwareDomain.CPU: "inspect_cpu",
    HardwareDomain.MEMORY: "inspect_memory",
    HardwareDomain.STORAGE: "inspect_storage",
    HardwareDomain.GPU: "inspect_gpu",
    HardwareDomain.MOTHERBOARD: "inspect_motherboard",
    HardwareDomain.SYSTEM: "inspect_system",
}


def fallback_tool_requests(
    query: str,
    last_domains: list[HardwareDomain],
) -> list[ToolRequest]:
    """Deterministically route a query when an LLM returns no tool calls."""
    domains, refresh = _detect_domains_from_query(query, last_domains)
    if not domains:
        return []
    if set(domains) == set(HardwareDomain):
        return [ToolRequest(tool_name="inspect_all_hardware", arguments={"refresh": refresh})]
    return [
        ToolRequest(tool_name=_DOMAIN_TO_TOOL[d], arguments={"refresh": refresh}) for d in domains
    ]


def validate_planned_requests(
    requests: list[ToolRequest],
) -> tuple[list[ToolRequest], list[ToolExecutionRecord]]:
    """Filter and validate LLM tool calls against the allow-listed DOMAIN_TOOLS."""
    valid: list[ToolRequest] = []
    rejected_records: list[ToolExecutionRecord] = []
    seen: set[tuple[str, bool]] = set()

    for req in requests:
        spec = DOMAIN_TOOLS.get(req.tool_name)
        if spec is None:
            _logger.warning("Blocked unlisted LLM tool request: %s", req.tool_name)
            rejected_records.append(
                ToolExecutionRecord(
                    tool_name=req.tool_name,
                    domains=[],
                    cached=False,
                    succeeded=False,
                    error=f"Security policy blocked unlisted tool '{req.tool_name}'.",
                )
            )
            continue

        try:
            clean_args = validate_domain_tool_arguments(req.tool_name, req.arguments)
        except SecurityViolationError as exc:
            _logger.warning(
                "Blocked invalid tool arguments for %s: %s",
                req.tool_name,
                exc.message,
            )
            rejected_records.append(
                ToolExecutionRecord(
                    tool_name=req.tool_name,
                    domains=list(spec.domains),
                    cached=False,
                    succeeded=False,
                    error=str(exc),
                )
            )
            continue

        dedupe_key = (req.tool_name, clean_args["refresh"])
        if dedupe_key in seen:
            continue
        seen.add(dedupe_key)
        valid.append(ToolRequest(tool_name=req.tool_name, arguments=clean_args))

    return valid, rejected_records
