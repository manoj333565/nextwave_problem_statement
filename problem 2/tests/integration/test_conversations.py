"""Integration tests for multi-turn ConversationService, follow-ups, and cache TTLs."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from app.agents import HardwareAgentGraph, MockLLMProvider
from app.core.config import Settings
from app.inspectors import CommandResponse
from app.schemas import HardwareDomain
from app.services import ConversationService, InspectionService
from app.tools import ToolRegistry
from tests.fixtures.linux_profiles import (
    DMIDECODE_MEM_1_OF_2,
    FREE_BYTES_16G,
    LSBLK_JSON_NVME_SATA,
    LSCPU_JSON_INTEL,
    LSPCI_NNK_HYBRID,
    LSPCI_VMM_HYBRID,
    FakeCommandExecutor,
    build_linux_sys_env,
)


class CountingCommandExecutor(FakeCommandExecutor):
    """Tracks exact command execution counts to verify cache reuse vs refresh."""

    def __init__(self, responses: dict[str, CommandResponse]) -> None:
        super().__init__(responses)
        self.calls: list[str] = []

    def execute(self, tool_id: str) -> CommandResponse:
        self.calls.append(tool_id)
        return super().execute(tool_id)


def _build_conversation_service(
    tmp_path: Path,
    *,
    dynamic_ttl: int = 60,
    static_ttl: int = 300,
) -> tuple[ConversationService, CountingCommandExecutor]:
    env = build_linux_sys_env(tmp_path)
    executor = CountingCommandExecutor(
        {
            "lscpu_json": CommandResponse(tool_id="lscpu_json", stdout=LSCPU_JSON_INTEL),
            "free_bytes": CommandResponse(tool_id="free_bytes", stdout=FREE_BYTES_16G),
            "lsblk_json": CommandResponse(tool_id="lsblk_json", stdout=LSBLK_JSON_NVME_SATA),
            "lspci_vmm": CommandResponse(tool_id="lspci_vmm", stdout=LSPCI_VMM_HYBRID),
            "lspci_kernel": CommandResponse(tool_id="lspci_kernel", stdout=LSPCI_NNK_HYBRID),
            "dmidecode_mem": CommandResponse(tool_id="dmidecode_mem", stdout=DMIDECODE_MEM_1_OF_2),
        }
    )
    registry = ToolRegistry(executor=executor, env=env)
    settings = Settings(
        _env_file=None,
        llm_provider="mock",
        dynamic_cache_ttl_sec=dynamic_ttl,
        static_cache_ttl_sec=static_ttl,
    )
    inspection = InspectionService(registry, settings=settings)
    agent = HardwareAgentGraph(
        inspection_service=inspection,
        provider=MockLLMProvider(),
        settings=settings,
    )
    return ConversationService(agent), executor


@pytest.mark.integration
def test_multi_turn_followup_flow_and_cache_reuse(tmp_path: Path) -> None:
    svc, executor = _build_conversation_service(tmp_path)

    # Turn 1: RAM question -> inspects MEMORY
    p1 = svc.ask("How much RAM do I have?", session_id="s1")
    assert p1.domains_used == [HardwareDomain.MEMORY]
    assert "15.68 GiB" in p1.answer_text
    assert p1.tool_executions[0].cached is False
    mem_calls_after_t1 = executor.calls.count("free_bytes")
    assert mem_calls_after_t1 == 1

    # Turn 2: Follow-up on RAM upgrade ("Can I upgrade it?")
    # Reuses cached MEMORY and runs MOTHERBOARD.
    p2 = svc.ask("Can I upgrade it?", session_id="s1")
    assert HardwareDomain.MEMORY in p2.domains_used
    assert HardwareDomain.MOTHERBOARD in p2.domains_used
    assert "1 of 2 memory slots occupied" in p2.answer_text
    assert "64.0 GB" in p2.answer_text
    mem_exec = next(r for r in p2.tool_executions if HardwareDomain.MEMORY in r.domains)
    assert mem_exec.cached is True
    assert executor.calls.count("free_bytes") == 1  # not re-executed

    # Turn 3: Switch topic ("What about my processor?") -> inspects CPU only
    p3 = svc.ask("What about my processor?", session_id="s1")
    assert p3.domains_used == [HardwareDomain.CPU]
    assert "i7-1360P" in p3.answer_text

    # Turn 4: Switch to GPU + follow-up on driver ("What driver does it use?")
    p4 = svc.ask("And what about the GPU?", session_id="s1")
    assert p4.domains_used == [HardwareDomain.GPU]
    lspci_calls_after_t4 = executor.calls.count("lspci_vmm")
    assert lspci_calls_after_t4 == 1

    p5 = svc.ask("What driver does it use?", session_id="s1")
    assert p5.domains_used == [HardwareDomain.GPU]
    assert "nvidia" in p5.answer_text
    assert p5.tool_executions[0].cached is True
    assert executor.calls.count("lspci_vmm") == 1


@pytest.mark.integration
def test_stale_snapshot_and_explicit_refresh(tmp_path: Path) -> None:
    svc, executor = _build_conversation_service(tmp_path, dynamic_ttl=30)

    # Initial inspection
    svc.ask("How much RAM do I have?", session_id="s2")
    assert executor.calls.count("free_bytes") == 1

    # Explicit refresh bypasses cache even within TTL
    p_refresh = svc.ask("Refresh my RAM usage now", session_id="s2")
    assert p_refresh.tool_executions[0].cached is False
    assert executor.calls.count("free_bytes") == 2

    # Simulate stale memory snapshot (>30s old) -> next follow-up refreshes automatically
    session = svc.get_or_create_session("s2")
    assert session.snapshot.memory is not None
    session.snapshot.memory.collected_at = datetime.now(UTC) - timedelta(seconds=120)

    p_stale = svc.ask("How much RAM is available?", session_id="s2")
    assert p_stale.tool_executions[0].cached is False
    assert executor.calls.count("free_bytes") == 3


@pytest.mark.integration
def test_session_isolation_and_clear(tmp_path: Path) -> None:
    svc, _ = _build_conversation_service(tmp_path)

    svc.ask("How much RAM do I have?", session_id="alpha")
    s_alpha = svc.get_or_create_session("alpha")
    s_beta = svc.get_or_create_session("beta")

    assert len(s_alpha.history) == 2
    assert s_alpha.snapshot.memory is not None
    assert len(s_beta.history) == 0
    assert s_beta.snapshot.memory is None

    svc.clear_session("alpha")
    s_alpha_cleared = svc.get_or_create_session("alpha")
    assert len(s_alpha_cleared.history) == 0
    assert s_alpha_cleared.snapshot.memory is None
