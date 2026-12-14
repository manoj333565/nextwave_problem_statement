"""Unit tests for all Linux hardware output parsers."""

from __future__ import annotations

import pytest

from app.core.errors import ParseError
from app.parsers import (
    bytes_to_gb,
    parse_dmidecode_baseboard,
    parse_dmidecode_bios,
    parse_dmidecode_memory,
    parse_free_bytes,
    parse_lsblk_json,
    parse_lscpu_json,
    parse_lscpu_text,
    parse_lspci_kernel,
    parse_lspci_vmm,
    parse_os_release,
    parse_proc_cpuinfo,
    parse_proc_meminfo,
    parse_proc_uptime,
)
from tests.fixtures.linux_profiles import (
    DMIDECODE_BASEBOARD,
    DMIDECODE_BIOS,
    DMIDECODE_MEM_1_OF_2,
    FREE_BYTES_16G,
    LSBLK_JSON_NVME_SATA,
    LSCPU_JSON_INTEL,
    LSCPU_TEXT_AMD,
    LSPCI_NNK_HYBRID,
    LSPCI_VMM_HYBRID,
    OS_RELEASE_UBUNTU,
    PROC_CPUINFO_INTEL,
    PROC_MEMINFO_16G,
)


@pytest.mark.unit
def test_lscpu_and_proc_cpuinfo_parsers() -> None:
    cpu = parse_lscpu_json(LSCPU_JSON_INTEL)
    assert cpu.manufacturer == "GenuineIntel"
    assert cpu.model == "13th Gen Intel(R) Core(TM) i7-1360P"
    assert cpu.architecture == "x86_64"
    assert cpu.physical_cores == 12
    assert cpu.logical_cores == 16
    assert cpu.max_freq_mhz == 5000.0
    assert cpu.virtualization_supported is True
    assert cpu.virtualization_type == "VT-x"

    amd_cpu = parse_lscpu_text(LSCPU_TEXT_AMD)
    assert amd_cpu.manufacturer == "AuthenticAMD"
    assert amd_cpu.max_freq_mhz == 5132.0
    assert amd_cpu.virtualization_type == "AMD-V"

    proc_cpu = parse_proc_cpuinfo(PROC_CPUINFO_INTEL)
    assert proc_cpu.model == "Intel(R) Core(TM) i5-1240P"
    assert proc_cpu.physical_cores == 2
    assert proc_cpu.logical_cores == 3
    assert proc_cpu.virtualization_type == "VT-x"

    with pytest.raises(ParseError):
        parse_lscpu_json("{not valid json")


@pytest.mark.unit
def test_memory_parsers() -> None:
    free_totals = parse_free_bytes(FREE_BYTES_16G)
    assert free_totals.total_bytes == 16_834_162_688
    assert free_totals.available_bytes == 10_600_000_000
    assert free_totals.swap_total_bytes == 4_294_967_296
    assert bytes_to_gb(free_totals.total_bytes) == 15.68

    meminfo_totals = parse_proc_meminfo(PROC_MEMINFO_16G)
    assert meminfo_totals.total_bytes == 16_439_612 * 1024
    assert meminfo_totals.available_bytes == 10_351_562 * 1024

    dmi_mem = parse_dmidecode_memory(DMIDECODE_MEM_1_OF_2)
    assert dmi_mem.max_capacity_gb == 64.0
    assert dmi_mem.slots_total == 2
    assert len(dmi_mem.modules) == 1
    assert dmi_mem.modules[0].memory_type == "DDR5"
    assert dmi_mem.modules[0].speed_mts == 4800
    assert dmi_mem.modules[0].size_gb == 16.0


@pytest.mark.unit
def test_lsblk_parser_distinguishes_nvme_and_sata_and_skips_loop() -> None:
    devices = parse_lsblk_json(LSBLK_JSON_NVME_SATA)
    assert len(devices) == 2

    nvme = devices[0]
    assert nvme.name == "nvme0n1"
    assert nvme.transport == "nvme"
    assert nvme.disk_type == "ssd"
    assert len(nvme.partitions) == 2
    assert nvme.partitions[1].mountpoint == "/"

    sata_hdd = devices[1]
    assert sata_hdd.name == "sda"
    assert sata_hdd.transport == "sata"
    assert sata_hdd.disk_type == "hdd"
    assert sata_hdd.rotational is True

    with pytest.raises(ParseError):
        parse_lsblk_json('{"unexpected": []}')


@pytest.mark.unit
def test_lspci_dmi_and_system_parsers() -> None:
    gpus = parse_lspci_vmm(LSPCI_VMM_HYBRID)
    assert len(gpus) == 2
    assert gpus[0].manufacturer == "Intel Corporation"
    assert gpus[0].gpu_class == "integrated"
    assert gpus[1].manufacturer == "NVIDIA Corporation"
    assert gpus[1].gpu_class == "dedicated"

    kernel_map = parse_lspci_kernel(LSPCI_NNK_HYBRID)
    assert kernel_map["00:02.0"][0] == "i915"
    assert kernel_map["01:00.0"][0] == "nvidia"

    bb = parse_dmidecode_baseboard(DMIDECODE_BASEBOARD)
    assert bb.manufacturer == "LENOVO"
    assert bb.product == "21HMCTO1WW"

    bios = parse_dmidecode_bios(DMIDECODE_BIOS)
    assert bios.vendor == "LENOVO"
    assert bios.version == "N3XET50W (1.25 )"

    os_rel = parse_os_release(OS_RELEASE_UBUNTU)
    assert os_rel.name == "Ubuntu"
    assert os_rel.version == "24.04"
    assert os_rel.pretty_name == "Ubuntu 24.04.1 LTS"

    assert parse_proc_uptime("4321.50 12000.00\n") == 4321.5
    assert parse_proc_uptime("bad") is None
