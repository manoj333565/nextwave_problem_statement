"""Shared runtime dependency wiring for CLI, FastAPI, and Streamlit interfaces."""

from __future__ import annotations

from dataclasses import dataclass

from app.agents import HardwareAgentGraph, LLMProvider, create_llm_provider
from app.core.config import LLMProviderType, Settings, get_settings
from app.core.logging import configure_logging
from app.inspectors import CommandExecutor, SystemEnvironment
from app.security import SafeCommandRunner
from app.services import ConversationService, InspectionService, PrivacyService
from app.tools import ToolRegistry


@dataclass
class AppRuntime:
    """Bundled runtime services shared across all UI entrypoints."""

    settings: Settings
    registry: ToolRegistry
    inspection_service: InspectionService
    provider: LLMProvider
    agent: HardwareAgentGraph
    conversation_service: ConversationService


def build_runtime(
    *,
    settings: Settings | None = None,
    provider_override: LLMProviderType | None = None,
    executor: CommandExecutor | None = None,
    env: SystemEnvironment | None = None,
    provider: LLMProvider | None = None,
) -> AppRuntime:
    """Construct the end-to-end HardwareGPT application runtime."""
    base_settings = settings or get_settings()
    if provider_override is not None and provider_override != base_settings.llm_provider:
        base_settings = base_settings.model_copy(update={"llm_provider": provider_override})

    configure_logging(base_settings)

    runner = executor or SafeCommandRunner(
        timeout_sec=base_settings.command_timeout_sec,
        max_output_bytes=base_settings.max_output_bytes,
    )
    registry = ToolRegistry(executor=runner, env=env)
    inspection_service = InspectionService(registry, settings=base_settings)
    llm_provider = provider or create_llm_provider(base_settings)
    privacy_service = PrivacyService(strict_privacy=base_settings.privacy_mode == "strict")
    agent = HardwareAgentGraph(
        inspection_service=inspection_service,
        provider=llm_provider,
        privacy_service=privacy_service,
        settings=base_settings,
    )
    conversation_service = ConversationService(agent)

    return AppRuntime(
        settings=base_settings,
        registry=registry,
        inspection_service=inspection_service,
        provider=llm_provider,
        agent=agent,
        conversation_service=conversation_service,
    )
