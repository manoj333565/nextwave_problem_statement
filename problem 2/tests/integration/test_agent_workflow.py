"""Integration tests for LangGraph agent, tool selection, grounding, and privacy."""

from __future__ import annotations

from pathlib import Path

import pytest

from app.agents import (
    HardwareAgentGraph,
    MockLLMProvider,
    OllamaProvider,
    ToolPlanDecision,
    create_llm_provider,
)
from app.core.config import Settings
from app.core.errors import ConfigurationError
from app.inspectors import CommandResponse
from app.schemas import HardwareDomain, HardwareSnapshot, SystemInfo, ToolRequest
from app.services import InspectionService, PrivacyService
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


def _build_agent(
    tmp_path: Path,
    *,
    dmidecode_denied: bool = False,
    provider: MockLLMProvider | None = None,
) -> HardwareAgentGraph:
    env = build_linux_sys_env(tmp_path)
    responses = {
        "lscpu_json": CommandResponse(tool_id="lscpu_json", stdout=LSCPU_JSON_INTEL),
        "free_bytes": CommandResponse(tool_id="free_bytes", stdout=FREE_BYTES_16G),
        "lsblk_json": CommandResponse(tool_id="lsblk_json", stdout=LSBLK_JSON_NVME_SATA),
        "lspci_vmm": CommandResponse(tool_id="lspci_vmm", stdout=LSPCI_VMM_HYBRID),
        "lspci_kernel": CommandResponse(tool_id="lspci_kernel", stdout=LSPCI_NNK_HYBRID),
        "dmidecode_mem": (
            CommandResponse(
                tool_id="dmidecode_mem",
                exit_code=1,
                permission_denied=True,
                stderr="/dev/mem: Permission denied",
            )
            if dmidecode_denied
            else CommandResponse(tool_id="dmidecode_mem", stdout=DMIDECODE_MEM_1_OF_2)
        ),
    }
    registry = ToolRegistry(executor=FakeCommandExecutor(responses), env=env)
    settings = Settings(_env_file=None, llm_provider="mock", privacy_mode="strict")
    inspection = InspectionService(registry, settings=settings)
    return HardwareAgentGraph(
        inspection_service=inspection,
        provider=provider or MockLLMProvider(),
        settings=settings,
    )


@pytest.mark.integration
def test_agent_relevance_routing_selects_minimal_domains(tmp_path: Path) -> None:
    agent = _build_agent(tmp_path)

    ram_payload, _, domains = agent.run_turn("How much RAM do I have?")
    assert domains == [HardwareDomain.MEMORY]
    assert "15.68 GiB" in ram_payload.answer_text
    assert len(ram_payload.tool_executions) == 1
    assert ram_payload.tool_executions[0].tool_name == "inspect_memory"

    ssd_payload, _, ssd_domains = agent.run_turn("Is my SSD NVMe?")
    assert ssd_domains == [HardwareDomain.STORAGE]
    assert "nvme" in ssd_payload.answer_text.lower()
    assert "Samsung SSD 980 PRO 1TB" in ssd_payload.answer_text


@pytest.mark.integration
def test_agent_upgrade_reasoning_confirmed_vs_permission_denied(tmp_path: Path) -> None:
    agent_full = _build_agent(tmp_path / "full", dmidecode_denied=False)
    payload_full, _, _ = agent_full.run_turn("Can I upgrade my RAM?")
    assert "Confirmed facts:" in payload_full.answer_text
    assert "1 of 2 memory slots occupied" in payload_full.answer_text
    assert "64.0 GB" in payload_full.answer_text
    assert payload_full.permission_warnings == []

    agent_denied = _build_agent(tmp_path / "denied", dmidecode_denied=True)
    payload_denied, _, _ = agent_denied.run_turn("Can I upgrade my RAM?")
    assert "Confirmed facts:" in payload_denied.answer_text
    assert "I could not verify this information from the available system data." in (
        payload_denied.answer_text
    )
    assert len(payload_denied.permission_warnings) >= 1


@pytest.mark.integration
def test_agent_unknown_vram_refuses_to_hallucinate(tmp_path: Path) -> None:
    agent = _build_agent(tmp_path)
    payload, _, domains = agent.run_turn("How much VRAM does my NVIDIA GPU have?")
    assert domains == [HardwareDomain.GPU]
    assert "GeForce RTX 3050 Mobile" in payload.answer_text
    assert "I could not verify this information from the available system data" in (
        payload.answer_text
    )


@pytest.mark.integration
def test_agent_blocks_unsupported_llm_tool_requests(tmp_path: Path) -> None:
    malicious_provider = MockLLMProvider(
        scripted_tool_planner=lambda _q: ToolPlanDecision(
            selected_tools=[
                ToolRequest(tool_name="run_arbitrary_bash", arguments={"cmd": "cat /etc/passwd"}),
                ToolRequest(tool_name="inspect_cpu", arguments={"flags": "--bad"}),
            ]
        )
    )
    agent = _build_agent(tmp_path, provider=malicious_provider)
    payload, _, domains = agent.run_turn("What CPU do I have?")

    assert domains == []
    assert len(payload.tool_executions) == 2
    assert all(rec.succeeded is False for rec in payload.tool_executions)
    assert "I could not verify this information from the available system data." in (
        payload.answer_text
    )


@pytest.mark.integration
def test_privacy_service_redacts_cloud_payload_and_neutralizes_tags() -> None:
    snap = HardwareSnapshot(
        system=SystemInfo(
            distro_name="Ubuntu",
            hostname="alice-laptop",
            kernel_release="6.8.0",
        )
    )
    snap.system.evidence = []
    privacy = PrivacyService(strict_privacy=True)
    framed = privacy.serialize_snapshot(snap, domains=[HardwareDomain.SYSTEM], apply_redaction=True)
    assert "alice-laptop" not in framed
    assert "[REDACTED_HOST]" in framed
    assert framed.startswith("<hardware_evidence_json>\n")
    assert framed.endswith("\n</hardware_evidence_json>")

    # Empty domains list should serialize empty {} rather than all domains
    empty_framed = privacy.serialize_snapshot(snap, domains=[], apply_redaction=True)
    assert "{}" in empty_framed


@pytest.mark.unit
def test_provider_factory_validation() -> None:
    with pytest.raises(ConfigurationError):
        create_llm_provider(Settings(_env_file=None, llm_provider="gemini"))

    ollama = create_llm_provider(Settings(_env_file=None, llm_provider="ollama"))
    assert isinstance(ollama, OllamaProvider)
    assert ollama.requires_cloud_privacy is False

    mock = create_llm_provider(Settings(_env_file=None, llm_provider="mock"))
    assert isinstance(mock, MockLLMProvider)
