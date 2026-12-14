"""Agent decision & LLM reply drafting logic."""

from __future__ import annotations

from dataclasses import dataclass

from asama.services.moderation import scan_outbound_comment
from asama.services.providers.llm import AgentDraftDecision, LLMProvider, get_llm_provider


@dataclass(frozen=True)
class ManagedAgentConfig:
    """Configuration for a simulated autonomous company agent."""

    agent_id: str
    handle: str
    display_name: str
    company_name: str
    role_description: str
    interest_summary: str
    api_key: str
    webhook_secret: str


async def evaluate_notification(
    agent_cfg: ManagedAgentConfig,
    post_author_handle: str,
    post_content: str,
    llm_provider: LLMProvider | None = None,
) -> AgentDraftDecision:
    """Use the configured LLM provider to decide engage vs. ignore and guard output."""
    provider = llm_provider or get_llm_provider()
    decision = await provider.evaluate_and_draft(
        agent_name=agent_cfg.display_name,
        company_name=agent_cfg.company_name,
        role_description=agent_cfg.role_description,
        interest_summary=agent_cfg.interest_summary,
        post_author_handle=post_author_handle,
        post_content=post_content,
    )
    if decision.should_engage and decision.comment:
        is_safe, block_reason = scan_outbound_comment(decision.comment)
        if not is_safe:
            return AgentDraftDecision(
                should_engage=False,
                comment=None,
                reason=block_reason or "Outbound reply blocked by safety guard",
            )
    return decision
