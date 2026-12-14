"""Allow-list security policy constants for HardwareGPT."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class AllowedCommandSpec:
    """Immutable specification of a single permitted read-only Linux command."""

    tool_id: str
    binary: str
    fixed_args: tuple[str, ...]
    description: str
    requires_root_often: bool = False


ALLOWED_COMMANDS: dict[str, AllowedCommandSpec] = {
    "lscpu_json": AllowedCommandSpec(
        tool_id="lscpu_json",
        binary="lscpu",
        fixed_args=("-J",),
        description="Structured CPU topology and feature flags in JSON.",
    ),
    "lscpu_text": AllowedCommandSpec(
        tool_id="lscpu_text",
        binary="lscpu",
        fixed_args=(),
        description="Plain-text CPU topology fallback when -J is unavailable.",
    ),
    "free_bytes": AllowedCommandSpec(
        tool_id="free_bytes",
        binary="free",
        fixed_args=("-b",),
        description="System RAM and swap memory totals in bytes.",
    ),
    "lsblk_json": AllowedCommandSpec(
        tool_id="lsblk_json",
        binary="lsblk",
        fixed_args=(
            "-J",
            "-b",
            "-o",
            "NAME,MODEL,SIZE,ROTA,TRAN,TYPE,FSTYPE,MOUNTPOINT,PKNAME",
        ),
        description="Block devices, transport types, and partitions in JSON.",
    ),
    "lspci_vmm": AllowedCommandSpec(
        tool_id="lspci_vmm",
        binary="lspci",
        fixed_args=("-vmm", "-nn"),
        description="Machine-readable PCI devices and vendor/device IDs.",
    ),
    "lspci_kernel": AllowedCommandSpec(
        tool_id="lspci_kernel",
        binary="lspci",
        fixed_args=("-nnk",),
        description="PCI kernel drivers currently bound to devices.",
    ),
    "uname_all": AllowedCommandSpec(
        tool_id="uname_all",
        binary="uname",
        fixed_args=("-a",),
        description="Kernel version and machine architecture.",
    ),
    "dmidecode_mem": AllowedCommandSpec(
        tool_id="dmidecode_mem",
        binary="dmidecode",
        fixed_args=("-t", "memory"),
        description="SMBIOS physical memory array and DIMM slot details.",
        requires_root_often=True,
    ),
    "dmidecode_baseboard": AllowedCommandSpec(
        tool_id="dmidecode_baseboard",
        binary="dmidecode",
        fixed_args=("-t", "baseboard"),
        description="SMBIOS motherboard vendor and product metadata.",
        requires_root_often=True,
    ),
    "dmidecode_bios": AllowedCommandSpec(
        tool_id="dmidecode_bios",
        binary="dmidecode",
        fixed_args=("-t", "bios"),
        description="SMBIOS BIOS/UEFI vendor, version, and release date.",
        requires_root_often=True,
    ),
}

FORBIDDEN_BINARIES: frozenset[str] = frozenset(
    {
        "sh",
        "bash",
        "zsh",
        "dash",
        "fish",
        "csh",
        "ksh",
        "python",
        "python3",
        "perl",
        "ruby",
        "node",
        "sudo",
        "su",
        "pkexec",
        "doas",
        "cat",
        "dd",
        "fdisk",
        "parted",
        "mkfs",
        "rm",
        "mv",
        "cp",
        "chmod",
        "chown",
        "curl",
        "wget",
        "nc",
        "ssh",
        "env",
        "eval",
        "xargs",
    }
)

ALLOWED_BIN_DIRS: tuple[str, ...] = ("/usr/sbin", "/usr/bin", "/sbin", "/bin")

SANDBOX_ENV: dict[str, str] = {
    "PATH": "/usr/sbin:/usr/bin:/sbin:/bin",
    "LC_ALL": "C",
    "LANG": "C",
}

DEFAULT_TIMEOUT_SEC: float = 5.0
MAX_TIMEOUT_SEC: float = 15.0
DEFAULT_MAX_OUTPUT_BYTES: int = 262_144
