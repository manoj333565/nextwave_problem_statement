"""Deterministic Linux hardware fixtures and fake OS adapters for tests."""

from __future__ import annotations

from pathlib import Path

from app.inspectors.base import (
    CommandResponse,
    CpuFreqSnapshot,
    SwapSnapshot,
    SystemEnvironment,
    VirtualMemorySnapshot,
)

LSCPU_JSON_INTEL = """{
  "lscpu": [
    {"field": "Architecture:", "data": "x86_64"},
    {"field": "CPU(s):", "data": "16"},
    {"field": "Vendor ID:", "data": "GenuineIntel"},
    {"field": "Model name:", "data": "13th Gen Intel(R) Core(TM) i7-1360P"},
    {"field": "Core(s) per socket:", "data": "12"},
    {"field": "Socket(s):", "data": "1"},
    {"field": "CPU max MHz:", "data": "5000.0000"},
    {"field": "CPU min MHz:", "data": "400.0000"},
    {"field": "Virtualization:", "data": "VT-x"}
  ]
}"""

LSCPU_TEXT_AMD = """Architecture:          x86_64
CPU(s):                16
Vendor ID:             AuthenticAMD
Model name:            AMD Ryzen 7 7840U w/ Radeon 780M Graphics
Core(s) per socket:    8
Socket(s):             1
CPU max MHz:           5132,0000
CPU min MHz:           400,0000
Virtualization:        AMD-V
"""

PROC_CPUINFO_INTEL = """processor\t: 0
vendor_id\t: GenuineIntel
model name\t: Intel(R) Core(TM) i5-1240P
cpu MHz\t\t: 1800.123
physical id\t: 0
core id\t\t: 0
cpu cores\t: 2
flags\t\t: fpu vme de pse vmx avx2

processor\t: 1
vendor_id\t: GenuineIntel
model name\t: Intel(R) Core(TM) i5-1240P
cpu MHz\t\t: 2000.456
physical id\t: 0
core id\t\t: 0
cpu cores\t: 2
flags\t\t: fpu vme de pse vmx avx2

processor\t: 2
vendor_id\t: GenuineIntel
model name\t: Intel(R) Core(TM) i5-1240P
cpu MHz\t\t: 1900.000
physical id\t: 0
core id\t\t: 1
cpu cores\t: 2
flags\t\t: fpu vme de pse vmx avx2
"""

FREE_BYTES_16G = """               total        used        free      shared  buff/cache   available
Mem:     16834162688  6234162688  4000000000   512000000  6600000000 10600000000
Swap:     4294967296   104857600  4190109696
"""

PROC_MEMINFO_16G = """MemTotal:       16439612 kB
MemFree:         3906250 kB
MemAvailable:   10351562 kB
Buffers:          250000 kB
Cached:          5000000 kB
SwapTotal:       4194304 kB
SwapFree:        4091904 kB
"""

DMIDECODE_MEM_1_OF_2 = """# dmidecode 3.5
Getting SMBIOS data from sysfs.
SMBIOS 3.4 present.

Handle 0x0010, DMI type 16, 23 bytes
Physical Memory Array
\tLocation: System Board Or Motherboard
\tUse: System Memory
\tMaximum Capacity: 64 GB
\tNumber Of Devices: 2

Handle 0x0011, DMI type 17, 92 bytes
Memory Device
\tTotal Width: 64 bits
\tData Width: 64 bits
\tSize: 16 GB
\tForm Factor: SODIMM
\tLocator: Controller0-ChannelA-DIMM0
\tType: DDR5
\tSpeed: 4800 MT/s
\tManufacturer: Samsung
\tPart Number: M425R2GA3BB0-CQKOL
\tConfigured Memory Speed: 4800 MT/s

Handle 0x0012, DMI type 17, 92 bytes
Memory Device
\tTotal Width: Unknown
\tData Width: Unknown
\tSize: No Module Installed
\tForm Factor: Unknown
\tLocator: Controller1-ChannelB-DIMM0
\tType: Unknown
\tManufacturer: Unknown
\tPart Number: NO DIMM
"""

LSBLK_JSON_NVME_SATA = """{
  "blockdevices": [
    {
      "name": "nvme0n1",
      "model": "Samsung SSD 980 PRO 1TB",
      "size": 1000204886016,
      "rota": false,
      "tran": "nvme",
      "type": "disk",
      "fstype": null,
      "mountpoint": null,
      "pkname": null,
      "children": [
        {
          "name": "nvme0n1p1",
          "model": null,
          "size": 536870912,
          "rota": false,
          "tran": "nvme",
          "type": "part",
          "fstype": "vfat",
          "mountpoint": "/boot/efi",
          "pkname": "nvme0n1"
        },
        {
          "name": "nvme0n1p2",
          "model": null,
          "size": 999666966528,
          "rota": false,
          "tran": "nvme",
          "type": "part",
          "fstype": "ext4",
          "mountpoint": "/",
          "pkname": "nvme0n1"
        }
      ]
    },
    {
      "name": "sda",
      "model": "ST1000LM049-2GH172",
      "size": 1000204886016,
      "rota": true,
      "tran": "sata",
      "type": "disk",
      "fstype": null,
      "mountpoint": null,
      "pkname": null,
      "children": [
        {
          "name": "sda1",
          "model": null,
          "size": 1000203837440,
          "rota": true,
          "tran": "sata",
          "type": "part",
          "fstype": "ext4",
          "mountpoint": "/mnt/data",
          "pkname": "sda"
        }
      ]
    },
    {
      "name": "loop0",
      "model": null,
      "size": 67108864,
      "rota": false,
      "tran": null,
      "type": "loop",
      "fstype": "squashfs",
      "mountpoint": "/snap/core22/1",
      "pkname": null
    }
  ]
}"""

LSPCI_VMM_HYBRID = """Slot:\t00:02.0
Class:\tVGA compatible controller [0300]
Vendor:\tIntel Corporation [8086]
Device:\tRaptor Lake-P [Iris Xe Graphics] [a7a0]
SVendor:\tLenovo [17aa]
SDevice:\tDevice [2300]

Slot:\t01:00.0
Class:\t3D controller [0302]
Vendor:\tNVIDIA Corporation [10de]
Device:\tGA107M [GeForce RTX 3050 Mobile] [25a2]
SVendor:\tLenovo [17aa]
SDevice:\tDevice [2301]

Slot:\t00:14.3
Class:\tNetwork controller [0280]
Vendor:\tIntel Corporation [8086]
Device:\tWi-Fi 6E AX211 [51f1]
"""

LSPCI_NNK_HYBRID = """00:02.0 VGA compatible controller [0300]: Intel Corporation [8086:a7a0] (rev 04)
\tSubsystem: Lenovo [17aa:2300]
\tKernel driver in use: i915
\tKernel modules: i915, xe
01:00.0 3D controller [0302]: NVIDIA Corporation GA107M [GeForce RTX 3050 Mobile] [10de:25a2] (rev a1)
\tSubsystem: Lenovo [17aa:2301]
\tKernel driver in use: nvidia
\tKernel modules: nvidiafb, nouveau, nvidia_drm, nvidia
"""

DMIDECODE_BASEBOARD = """# dmidecode 3.5
Handle 0x0002, DMI type 2, 15 bytes
Base Board Information
\tManufacturer: LENOVO
\tProduct Name: 21HMCTO1WW
\tVersion: SDK0T76461 WIN
"""

DMIDECODE_BIOS = """# dmidecode 3.5
Handle 0x0000, DMI type 0, 26 bytes
BIOS Information
\tVendor: LENOVO
\tVersion: N3XET50W (1.25 )
\tRelease Date: 03/14/2024
"""

OS_RELEASE_UBUNTU = """PRETTY_NAME="Ubuntu 24.04.1 LTS"
NAME="Ubuntu"
VERSION_ID="24.04"
VERSION="24.04.1 LTS (Noble Numbat)"
ID=ubuntu
"""


class FakeCommandExecutor:
    """Deterministic command executor backed by canned CommandResponse entries."""

    def __init__(self, responses: dict[str, CommandResponse]) -> None:
        self._responses = responses

    def execute(self, tool_id: str) -> CommandResponse:
        if tool_id in self._responses:
            return self._responses[tool_id]
        return CommandResponse(
            tool_id=tool_id,
            exit_code=127,
            available=False,
            stderr=f"{tool_id}: command not found",
        )


class FakePsutilAdapter:
    """Deterministic psutil replacement for host-independent tests."""

    def __init__(
        self,
        *,
        logical_cores: int | None = 16,
        physical_cores: int | None = 12,
        freq: CpuFreqSnapshot | None = None,
        vm: VirtualMemorySnapshot | None = None,
        swap: SwapSnapshot | None = None,
        mount_free_bytes: dict[str, int] | None = None,
        boot_ts: float | None = 1_700_000_000.0,
    ) -> None:
        self._logical = logical_cores
        self._physical = physical_cores
        self._freq = freq or CpuFreqSnapshot(current=2400.0, min=400.0, max=5000.0)
        self._vm = vm or VirtualMemorySnapshot(
            total=16_834_162_688,
            available=10_600_000_000,
            used=6_234_162_688,
            percent=37.0,
        )
        self._swap = swap or SwapSnapshot(total=4_294_967_296, used=104_857_600)
        self._mounts = mount_free_bytes or {
            "/": 500 * 1024**3,
            "/boot/efi": 400 * 1024**2,
            "/mnt/data": 800 * 1024**3,
        }
        self._boot_ts = boot_ts

    def cpu_count_logical(self) -> int | None:
        return self._logical

    def cpu_count_physical(self) -> int | None:
        return self._physical

    def cpu_freq(self) -> CpuFreqSnapshot | None:
        return self._freq

    def virtual_memory(self) -> VirtualMemorySnapshot | None:
        return self._vm

    def swap_memory(self) -> SwapSnapshot | None:
        return self._swap

    def disk_free_bytes(self, mountpoint: str) -> int | None:
        return self._mounts.get(mountpoint)

    def boot_time(self) -> float | None:
        return self._boot_ts


def build_linux_sys_env(tmp_path: Path, *, with_dmi_sysfs: bool = True) -> SystemEnvironment:
    """Create a realistic virtual /proc, /sys, and /etc directory tree under tmp_path."""
    proc_root = tmp_path / "proc"
    sys_root = tmp_path / "sys"
    etc_root = tmp_path / "etc"
    proc_root.mkdir(parents=True, exist_ok=True)
    sys_root.mkdir(parents=True, exist_ok=True)
    etc_root.mkdir(parents=True, exist_ok=True)

    (proc_root / "cpuinfo").write_text(PROC_CPUINFO_INTEL, encoding="utf-8")
    (proc_root / "meminfo").write_text(PROC_MEMINFO_16G, encoding="utf-8")
    (proc_root / "uptime").write_text("4321.50 12000.00\n", encoding="utf-8")
    (etc_root / "os-release").write_text(OS_RELEASE_UBUNTU, encoding="utf-8")

    cpufreq_dir = sys_root / "devices" / "system" / "cpu" / "cpu0" / "cpufreq"
    cpufreq_dir.mkdir(parents=True, exist_ok=True)
    (cpufreq_dir / "cpuinfo_min_freq").write_text("400000\n", encoding="utf-8")
    (cpufreq_dir / "cpuinfo_max_freq").write_text("5000000\n", encoding="utf-8")
    (cpufreq_dir / "scaling_cur_freq").write_text("2400000\n", encoding="utf-8")

    if with_dmi_sysfs:
        dmi_dir = sys_root / "class" / "dmi" / "id"
        dmi_dir.mkdir(parents=True, exist_ok=True)
        (dmi_dir / "board_vendor").write_text("LENOVO\n", encoding="utf-8")
        (dmi_dir / "board_name").write_text("21HMCTO1WW\n", encoding="utf-8")
        (dmi_dir / "board_version").write_text("SDK0T76461 WIN\n", encoding="utf-8")
        (dmi_dir / "sys_vendor").write_text("LENOVO\n", encoding="utf-8")
        (dmi_dir / "product_name").write_text("ThinkPad X1 Carbon Gen 11\n", encoding="utf-8")
        (dmi_dir / "bios_vendor").write_text("LENOVO\n", encoding="utf-8")
        (dmi_dir / "bios_version").write_text("N3XET50W (1.25 )\n", encoding="utf-8")
        (dmi_dir / "bios_date").write_text("03/14/2024\n", encoding="utf-8")

    return SystemEnvironment(
        proc_root=proc_root,
        sys_root=sys_root,
        etc_root=etc_root,
        psutil_adapter=FakePsutilAdapter(),
        uname_fn=lambda: (
            "Linux",
            "laptop-dev",
            "6.8.0-45-generic",
            "#45-Ubuntu SMP",
            "x86_64",
        ),
    )
