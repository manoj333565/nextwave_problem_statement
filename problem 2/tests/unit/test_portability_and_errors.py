"""Additional unit tests for Linux portability, parser edge cases, and LLM error handling."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from app.agents.providers import GeminiProvider, OllamaProvider, _LangChainToolChatMixin
from app.core.config import Settings
from app.core.errors import LLMProviderError, ParseError, SecurityViolationError
from app.inspectors import CommandResponse, CPUInspector, MemoryInspector, StorageInspector
from app.parsers.lsblk import parse_lsblk_json
from app.parsers.lscpu import parse_lscpu_json
from app.parsers.memory import parse_dmidecode_memory, parse_free_bytes, parse_proc_meminfo
from app.schemas.common import AvailabilityStatus, HardwareDomain
from app.tools import ToolRegistry
from tests.fixtures.linux_profiles import (
    LSCPU_TEXT_AMD,
    FakeCommandExecutor,
    FakePsutilAdapter,
    build_linux_sys_env,
)


@pytest.mark.unit
def test_amd_lscpu_text_comma_decimal_and_emmc_portability(tmp_path: Path) -> None:
    env = build_linux_sys_env(tmp_path)
    lsblk_emmc = """{
      "blockdevices": [
        {
          "name": "mmcblk0",
          "model": "DA4064",
          "size": "62537072640",
          "rota": "0",
          "tran": "mmc",
          "type": "disk",
          "children": [
            {
              "name": "mmcblk0p1",
              "type": "part",
              "size": "62000000000",
              "fstype": "btrfs",
              "mountpoint": "/"
            }
          ]
        }
      ]
    }"""
    executor = FakeCommandExecutor(
        {
            "lscpu_json": CommandResponse(tool_id="lscpu_json", exit_code=1, available=False),
            "lscpu_text": CommandResponse(tool_id="lscpu_text", stdout=LSCPU_TEXT_AMD),
            "lsblk_json": CommandResponse(tool_id="lsblk_json", stdout=lsblk_emmc),
        }
    )
    cpu = CPUInspector(executor=executor, env=env).inspect()
    assert cpu.manufacturer == "AuthenticAMD"
    assert cpu.max_freq_mhz == 5132.0
    assert cpu.virtualization_type == "AMD-V"

    storage = StorageInspector(executor=executor, env=env).inspect()
    assert len(storage.devices) == 1
    assert storage.devices[0].transport == "mmc"
    assert storage.devices[0].disk_type == "emmc"
    assert storage.devices[0].partitions[0].filesystem == "btrfs"


@pytest.mark.unit
def test_memory_parsers_and_inspector_edge_cases(tmp_path: Path) -> None:
    # dmidecode with MB units and missing Number Of Devices
    dmi_mb = """Handle 0x0010, DMI type 16, 23 bytes
Physical Memory Array
\tMaximum Capacity: 32768 MB

Handle 0x0011, DMI type 17, 92 bytes
Memory Device
\tSize: 8192 MB
\tType: DDR4
\tSpeed: 2666 MHz
\tManufacturer: Crucial
\tPart Number: CT8G4SFS8266
"""
    parsed = parse_dmidecode_memory(dmi_mb)
    assert parsed.max_capacity_gb == 32.0
    assert parsed.slots_total == 1
    assert len(parsed.modules) == 1
    assert parsed.modules[0].size_gb == 8.0
    assert parsed.modules[0].speed_mts == 2666

    # Meminfo fallback without MemAvailable
    meminfo_legacy = (
        "MemTotal: 8192000 kB\nMemFree: 2048000 kB\nBuffers: 512000 kB\nCached: 1024000 kB\n"
    )
    totals = parse_proc_meminfo(meminfo_legacy)
    assert totals.total_bytes == 8192000 * 1024
    assert totals.available_bytes == (2048000 + 512000 + 1024000) * 1024

    # Free output missing swap
    free_only_mem = "Mem: 8589934592 2147483648 4294967296 0 2147483648 6442450944\n"
    free_parsed = parse_free_bytes(free_only_mem)
    assert free_parsed.total_bytes == 8589934592
    assert free_parsed.swap_total_bytes is None

    # MemoryInspector when free, /proc/meminfo, and dmidecode are all unavailable -> psutil fallback
    empty_env = build_linux_sys_env(tmp_path / "empty")
    (empty_env.proc_root / "meminfo").unlink()
    empty_env.psutil_adapter = FakePsutilAdapter()
    mem = MemoryInspector(executor=FakeCommandExecutor({}), env=empty_env).inspect()
    assert mem.total_gb == 15.68
    slot_ev = next(e for e in mem.evidence if e.field_name == "memory.slots_and_capacity")
    assert slot_ev.availability == AvailabilityStatus.TOOL_MISSING


@pytest.mark.unit
def test_parser_error_paths() -> None:
    with pytest.raises(ParseError):
        parse_lscpu_json('{"not_lscpu": []}')
    with pytest.raises(ParseError):
        parse_lsblk_json("{invalid")


@pytest.mark.unit
def test_langchain_provider_error_wrapping() -> None:
    class BrokenChatMixin(_LangChainToolChatMixin):
        provider_name = "broken"
        requires_cloud_privacy = False

        def _get_chat_model(self) -> MagicMock:
            mock_model = MagicMock()
            mock_model.bind_tools.return_value.invoke.side_effect = RuntimeError("network down")
            mock_model.invoke.side_effect = RuntimeError("rate limit")
            return mock_model

    broken = BrokenChatMixin()
    with pytest.raises(LLMProviderError):
        broken.plan_tools("CPU?", history=[], last_domains=[], available_tools=[])
    with pytest.raises(LLMProviderError):
        broken.synthesize_answer("CPU?", framed_evidence_json="{}", history=[])

    # Verify GeminiProvider initializes cleanly when valid-shaped key is present
    from pydantic import SecretStr

    gem = GeminiProvider(
        Settings(
            _env_file=None, llm_provider="gemini", gemini_api_key=SecretStr("AIzaFakeKey1234567890")
        )
    )
    assert gem.provider_name == "gemini"
    assert gem.requires_cloud_privacy is True

    oll = OllamaProvider(Settings(_env_file=None, llm_provider="ollama"))
    assert oll.provider_name == "ollama"
    assert oll.requires_cloud_privacy is False


@pytest.mark.unit
def test_tool_registry_inspect_all_and_rejection(tmp_path: Path) -> None:
    env = build_linux_sys_env(tmp_path)
    registry = ToolRegistry(executor=FakeCommandExecutor({}), env=env)
    assert len(registry.list_domain_tools()) == 7
    assert len(registry.list_allowed_commands()) == 10

    with pytest.raises(SecurityViolationError):
        registry.execute("rm_rf")

    snap, recs = registry.execute_domain_tool("inspect_all_hardware", {"refresh": True})
    assert len(recs) == len(list(HardwareDomain))
    assert snap.system is not None
    assert isinstance(SimpleNamespace(snap=snap).snap.system.distro_name, str)
