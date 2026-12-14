"""Unit tests for all 6 hardware inspectors and fallback paths."""

from __future__ import annotations

from pathlib import Path

import pytest

from app.core.errors import SecurityViolationError
from app.inspectors import (
    CommandResponse,
    CPUInspector,
    GPUInspector,
    MemoryInspector,
    MotherboardInspector,
    NullCommandExecutor,
    StorageInspector,
    SystemInspector,
)
from app.schemas.common import AvailabilityStatus, ConfidenceLevel, PermissionStatus
from tests.fixtures.linux_profiles import (
    DMIDECODE_BASEBOARD,
    DMIDECODE_BIOS,
    DMIDECODE_MEM_1_OF_2,
    FREE_BYTES_16G,
    LSBLK_JSON_NVME_SATA,
    LSCPU_JSON_INTEL,
    LSPCI_NNK_HYBRID,
    LSPCI_VMM_HYBRID,
    FakeCommandExecutor,
    build_linux_sys_env,
)


@pytest.mark.unit
def test_cpu_inspector_primary_and_proc_fallback(tmp_path: Path) -> None:
    env = build_linux_sys_env(tmp_path)
    executor = FakeCommandExecutor(
        {"lscpu_json": CommandResponse(tool_id="lscpu_json", stdout=LSCPU_JSON_INTEL)}
    )
    info = CPUInspector(executor=executor, env=env).inspect()
    assert info.model == "13th Gen Intel(R) Core(TM) i7-1360P"
    assert info.physical_cores == 12
    assert info.logical_cores == 16
    assert info.virtualization_type == "VT-x"
    assert any(ev.availability == AvailabilityStatus.AVAILABLE for ev in info.evidence)

    # Missing lscpu -> falls back to /proc/cpuinfo + /sys cpufreq
    fallback_info = CPUInspector(executor=NullCommandExecutor(), env=env).inspect()
    assert fallback_info.model == "Intel(R) Core(TM) i5-1240P"
    assert fallback_info.physical_cores == 2
    assert fallback_info.logical_cores == 3
    assert fallback_info.max_freq_mhz == 5000.0


@pytest.mark.unit
def test_memory_inspector_with_dmidecode_and_permission_denied(tmp_path: Path) -> None:
    env = build_linux_sys_env(tmp_path)

    full_exec = FakeCommandExecutor(
        {
            "free_bytes": CommandResponse(tool_id="free_bytes", stdout=FREE_BYTES_16G),
            "dmidecode_mem": CommandResponse(tool_id="dmidecode_mem", stdout=DMIDECODE_MEM_1_OF_2),
        }
    )
    mem_full = MemoryInspector(executor=full_exec, env=env).inspect()
    assert mem_full.total_gb == 15.68
    assert mem_full.memory_type == "DDR5"
    assert mem_full.slot_summary.slots_total == 2
    assert mem_full.slot_summary.slots_used == 1
    assert mem_full.slot_summary.slots_free == 1
    assert mem_full.slot_summary.max_capacity_gb == 64.0

    # Unprivileged dmidecode -> installed RAM still reported via /proc/meminfo, slots marked DENIED
    denied_exec = FakeCommandExecutor(
        {
            "dmidecode_mem": CommandResponse(
                tool_id="dmidecode_mem",
                exit_code=1,
                permission_denied=True,
                stderr="/dev/mem: Permission denied",
            )
        }
    )
    mem_denied = MemoryInspector(executor=denied_exec, env=env).inspect()
    assert mem_denied.total_gb is not None
    assert mem_denied.slot_summary.max_capacity_gb is None
    slot_ev = next(ev for ev in mem_denied.evidence if ev.field_name == "memory.slots_and_capacity")
    assert slot_ev.availability == AvailabilityStatus.PERMISSION_DENIED
    assert slot_ev.permission == PermissionStatus.DENIED
    assert slot_ev.confidence == ConfidenceLevel.UNVERIFIED


@pytest.mark.unit
def test_storage_inspector_lsblk_and_sys_block_fallback(tmp_path: Path) -> None:
    env = build_linux_sys_env(tmp_path)
    executor = FakeCommandExecutor(
        {"lsblk_json": CommandResponse(tool_id="lsblk_json", stdout=LSBLK_JSON_NVME_SATA)}
    )
    storage = StorageInspector(executor=executor, env=env).inspect()
    assert len(storage.devices) == 2
    assert storage.devices[0].transport == "nvme"
    assert storage.devices[0].partitions[1].available_gb == 500.0
    assert storage.total_available_gb is not None

    # Populate /sys/block fallback and run without lsblk
    nvme_sys = env.sys_root / "block" / "nvme0n1"
    (nvme_sys / "device").mkdir(parents=True)
    (nvme_sys / "queue").mkdir(parents=True)
    (nvme_sys / "device" / "model").write_text("WD Black SN850X\n", encoding="utf-8")
    (nvme_sys / "queue" / "rotational").write_text("0\n", encoding="utf-8")
    (nvme_sys / "size").write_text("1953525168\n", encoding="utf-8")

    fallback = StorageInspector(executor=NullCommandExecutor(), env=env).inspect()
    assert len(fallback.devices) == 1
    assert fallback.devices[0].model == "WD Black SN850X"
    assert fallback.devices[0].transport == "nvme"
    assert fallback.devices[0].disk_type == "ssd"


@pytest.mark.unit
def test_gpu_inspector_lspci_and_sysfs_vram(tmp_path: Path) -> None:
    env = build_linux_sys_env(tmp_path)
    executor = FakeCommandExecutor(
        {
            "lspci_vmm": CommandResponse(tool_id="lspci_vmm", stdout=LSPCI_VMM_HYBRID),
            "lspci_kernel": CommandResponse(tool_id="lspci_kernel", stdout=LSPCI_NNK_HYBRID),
        }
    )
    gpu_info = GPUInspector(executor=executor, env=env).inspect()
    assert len(gpu_info.devices) == 2
    assert gpu_info.devices[0].driver == "i915"
    assert gpu_info.devices[1].driver == "nvidia"
    assert gpu_info.devices[1].vram_mb is None
    vram_ev = next(ev for ev in gpu_info.evidence if ev.field_name == "gpu.vram")
    assert vram_ev.availability == AvailabilityStatus.UNAVAILABLE

    # Sysfs DRM fallback with AMDGPU mem_info_vram_total
    card_dev = env.sys_root / "class" / "drm" / "card0" / "device"
    card_dev.mkdir(parents=True)
    (card_dev / "uevent").write_text(
        "DRIVER=amdgpu\nPCI_SLOT_NAME=0000:03:00.0\n", encoding="utf-8"
    )
    (card_dev / "vendor").write_text("0x1002\n", encoding="utf-8")
    (card_dev / "mem_info_vram_total").write_text(str(8192 * 1024 * 1024), encoding="utf-8")

    drm_only = GPUInspector(executor=NullCommandExecutor(), env=env).inspect()
    assert len(drm_only.devices) == 1
    assert drm_only.devices[0].vram_mb == 8192
    assert drm_only.devices[0].driver == "amdgpu"


@pytest.mark.unit
def test_motherboard_and_system_inspectors(tmp_path: Path) -> None:
    env_sysfs = build_linux_sys_env(tmp_path, with_dmi_sysfs=True)
    mobo = MotherboardInspector(executor=NullCommandExecutor(), env=env_sysfs).inspect()
    assert mobo.manufacturer == "LENOVO"
    assert mobo.system_product == "ThinkPad X1 Carbon Gen 11"
    assert mobo.bios_version == "N3XET50W (1.25 )"

    # Without sysfs DMI, falls back to dmidecode
    env_no_dmi = build_linux_sys_env(tmp_path / "no_dmi", with_dmi_sysfs=False)
    dmi_exec = FakeCommandExecutor(
        {
            "dmidecode_baseboard": CommandResponse(
                tool_id="dmidecode_baseboard", stdout=DMIDECODE_BASEBOARD
            ),
            "dmidecode_bios": CommandResponse(tool_id="dmidecode_bios", stdout=DMIDECODE_BIOS),
        }
    )
    mobo_dmi = MotherboardInspector(executor=dmi_exec, env=env_no_dmi).inspect()
    assert mobo_dmi.manufacturer == "LENOVO"
    assert mobo_dmi.product == "21HMCTO1WW"
    assert mobo_dmi.bios_release_date == "03/14/2024"

    sys_info = SystemInspector(executor=NullCommandExecutor(), env=env_sysfs).inspect()
    assert sys_info.distro_name == "Ubuntu"
    assert sys_info.kernel_release == "6.8.0-45-generic"
    assert sys_info.architecture == "x86_64"
    assert sys_info.uptime_seconds == 4321.5


@pytest.mark.unit
def test_base_inspector_blocks_path_traversal(tmp_path: Path) -> None:
    env = build_linux_sys_env(tmp_path)
    inspector = SystemInspector(executor=NullCommandExecutor(), env=env)
    with pytest.raises(SecurityViolationError):
        inspector.read_text_file(env.sys_root, "../../etc/passwd")
