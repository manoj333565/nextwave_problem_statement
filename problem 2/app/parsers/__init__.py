"""Parsers normalizing raw Linux CLI and procfs/sysfs outputs."""

from app.parsers.dmi import (
    ParsedBaseboard,
    ParsedBIOS,
    parse_dmidecode_baseboard,
    parse_dmidecode_bios,
)
from app.parsers.lsblk import parse_lsblk_json
from app.parsers.lscpu import ParsedCPU, parse_lscpu_json, parse_lscpu_text, parse_proc_cpuinfo
from app.parsers.lspci import parse_lspci_kernel, parse_lspci_vmm
from app.parsers.memory import (
    ParsedDMIMemory,
    ParsedMemoryTotals,
    bytes_to_gb,
    parse_dmidecode_memory,
    parse_free_bytes,
    parse_proc_meminfo,
)
from app.parsers.system import ParsedOSRelease, parse_os_release, parse_proc_uptime

__all__ = [
    "ParsedBIOS",
    "ParsedBaseboard",
    "ParsedCPU",
    "ParsedDMIMemory",
    "ParsedMemoryTotals",
    "ParsedOSRelease",
    "bytes_to_gb",
    "parse_dmidecode_baseboard",
    "parse_dmidecode_bios",
    "parse_dmidecode_memory",
    "parse_free_bytes",
    "parse_lsblk_json",
    "parse_lscpu_json",
    "parse_lscpu_text",
    "parse_lspci_kernel",
    "parse_lspci_vmm",
    "parse_os_release",
    "parse_proc_cpuinfo",
    "parse_proc_uptime",
    "parse_proc_meminfo",
]
