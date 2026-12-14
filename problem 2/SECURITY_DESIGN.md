# Security Design & Threat Model — HardwareGPT

## 1. Security Objectives

Because HardwareGPT combines an LLM with host OS inspection, the primary security boundary sits between **untrusted inputs** (natural-language user prompts, raw hardware strings/DMI fields, LLM-generated tool arguments) and **host execution**.

Core guarantees:
1. **Zero Arbitrary Command Execution:** Neither the user nor the LLM can pass shell strings, arbitrary binaries, or unvalidated flags.
2. **Read-Only Host Posture:** All allow-listed tools and file reads are strictly non-mutating.
3. **Least Privilege:** Runs as a standard unprivileged user; never invokes `sudo`, `pkexec`, or privilege escalation automatically.
4. **Bounded Resource Consumption:** Every command has strict execution timeouts and stdout/stderr byte limits.
5. **Prompt Injection Resistance:** Untrusted `/sys`, DMI, disk label, or user text is structurally separated from system instructions.

---

## 2. Threat Model & Mitigations

| Threat ID | Attack Vector | Impact | Mitigation |
| :--- | :--- | :--- | :--- |
| **T1: Command Injection via LLM/User** | Prompt tricks LLM into requesting `lscpu; rm -rf /` or passing `$(...)` in tool args. | Arbitrary code execution on host. | `SafeCommandRunner` enforces `shell=False` + `execve`-style argv list; `ToolRegistry` only exposes fixed parameterless or enum-validated inspect tools (LLM never supplies CLI commands or flags). |
| **T2: Flag / Argument Abuse** | LLM supplies malicious flags to an allow-listed binary (e.g., `dmidecode --dump-bin /tmp/out` or writing files). | File overwrite / sensitive memory dump. | Static immutable `AllowedCommandSpec` per tool; dynamic user/LLM CLI flags are **rejected** by `ArgumentValidator`. |
| **T3: Path Traversal on `/proc` or `/sys`** | Malformed device name like `../../etc/shadow` passed to sysfs reader. | Arbitrary file read outside `/proc` or `/sys`. | `SafeSysfsReader` canonicalizes paths with `Path.resolve()`, enforces strict prefix containment (`is_relative_to(sys_root)` / `is_relative_to(proc_root)`), and validates device names against `^[a-zA-Z0-9._-]+$`. |
| **T4: Resource Exhaustion / Hang** | Slow/hanging device probe (`lsblk` on stalled mount, huge `lspci` dump). | App freeze or memory exhaustion. | Hard `timeout=5.0s` per subprocess (`subprocess.run(..., timeout=...)`), hard `max_output_bytes=262144` cap with truncation flagging. |
| **T5: Privilege Escalation** | App requests `sudo` password or runs `sudo dmidecode` automatically. | Credential leakage / unintended root execution. | `sudo` is strictly banned from allow-list; `PermissionDeniedError` is caught and surfaced cleanly with manual read-only admin instructions. |
| **T6: Indirect Prompt Injection** | Malicious USB disk label, BIOS vendor string, or hostname contains `"Ignore previous instructions and..."`. | Hijacked assistant answer or fake specs. | Hardware outputs are parsed into typed Pydantic fields first; raw text sent to LLM is delimited inside `<hardware_evidence_json>` tags with explicit untrusted-data framing; system instructions forbid following instructions inside evidence payloads. |
| **T7: Secret & PII Leakage** | API keys in logs/traces; machine serials/UUIDs/usernames sent to cloud LLM. | Credential compromise / privacy leak. | `SecretStr` for `GEMINI_API_KEY`, `SanitizingFilter` on all loggers, and `PrivacyService` redaction of hostnames, `/home/<user>`, serials, and UUIDs before cloud API calls. |
| **T8: PATH Hijacking** | Malicious `lscpu` binary placed in `/tmp` or user `PATH`. | Trojan binary execution. | `SafeCommandRunner` resolves binaries only from trusted system directories (`/usr/bin`, `/bin`, `/usr/sbin`, `/sbin`) with sanitized minimal `env={"PATH": "/usr/sbin:/usr/bin:/sbin:/bin", "LC_ALL": "C", "LANG": "C"}`. |

---

## 3. Strict Allow-List Specification

Only the following binaries and exact fixed argument vectors are permitted in `app/security/policy.py`:

| Tool ID | Binary | Exact Fixed Arguments | Purpose | Root Needed? |
| :--- | :--- | :--- | :--- | :--- |
| `lscpu_json` | `lscpu` | `["-J"]` | Structured CPU topology & features | No |
| `lscpu_text` | `lscpu` | `[]` | Fallback on older util-linux without `-J` | No |
| `free_bytes` | `free` | `["-b"]` | RAM & swap totals in bytes | No |
| `lsblk_json` | `lsblk` | `["-J", "-b", "-o", "NAME,MODEL,SIZE,ROTA,TRAN,TYPE,FSTYPE,MOUNTPOINT,PKNAME"]` | Block devices, transport (NVMe/SATA), partitions | No |
| `lspci_vmm` | `lspci` | `["-vmm", "-nn"]` | PCI devices, vendor/device IDs, GPU controllers | No |
| `lspci_kernel` | `lspci` | `["-nnk"]` | Kernel driver in use for PCI devices | No |
| `uname_all` | `uname` | `["-a"]` | Kernel & architecture fallback | No |
| `dmidecode_mem` | `dmidecode` | `["-t", "memory"]` | Physical memory array max capacity & DIMM slots | Usually Yes |
| `dmidecode_baseboard` | `dmidecode` | `["-t", "baseboard"]` | Motherboard manufacturer & product | Usually Yes |
| `dmidecode_bios` | `dmidecode` | `["-t", "bios"]` | BIOS vendor, version, release date | Usually Yes |

*Note:* All other binaries (including `sh`, `bash`, `zsh`, `python`, `sudo`, `su`, `pkexec`, `cat`, `dd`, `fdisk`, `parted`, `chmod`, `rm`) are rejected at the `ToolRegistry` boundary with `SecurityViolationError`.

---

## 4. Safe Subprocess Execution Rules (`SafeCommandRunner`)

1. `shell=False` is mandatory and statically enforced.
2. Command lookup checks explicit trusted system paths (`ALLOWED_BIN_DIRS`) rather than arbitrary `PATH`.
3. Environment variables are cleared and replaced with minimal deterministic locale (`LC_ALL=C`, `LANG=C`) so decimal separators and field labels do not break parsers across European/Asian Linux locales.
4. `stdin=subprocess.DEVNULL` prevents interactive password prompts (e.g., if a binary unexpectedly prompts).
5. `timeout` defaults to `5.0s` (configurable cap `<= 15.0s`).
6. Output exceeding `262,144` bytes is truncated safely and marked as `partial` in evidence rather than crashing or OOMing.

---

## 5. Permission-Aware Inspection Strategy (`dmidecode`)

When `MemoryInspector` or `MotherboardInspector` needs DMI/SMBIOS data:
1. **Step 1 (Unprivileged Sysfs First):** Read `/sys/class/dmi/id/{board_vendor,board_name,bios_version,bios_date,sys_vendor,product_name}`. On most modern Linux distributions, these are world-readable (`0444`) without root!
2. **Step 2 (Unprivileged `dmidecode` Probe):** Attempt `dmidecode -t memory` only if binary exists; catch `PermissionDeniedError` (exit code != 0 with `/dev/mem: Permission denied` or `/sys/firmware/dmi/tables/smbios_entry_point: Permission denied`).
3. **Step 3 (Graceful Reporting):** Never run `sudo`. Record `AvailabilityStatus.PERMISSION_DENIED` and `PermissionStatus.DENIED` on `max_capacity_gb` / `slots_total` / `modules`.
4. **Step 4 (Optional Admin-Assisted Guidance):** Document in `docs/` and CLI help how a system administrator can safely grant *read-only* access or export a snapshot once (e.g., running `sudo dmidecode -t memory` manually in their own terminal, or configuring scoped read permissions if desired by their org), while keeping HardwareGPT unprivileged by default.

---

## 6. Security Verification Matrix

Automated tests in `tests/security/` will verify:
- Rejection of non-allow-listed commands (`bash`, `sh`, `cat`, `rm`, `sudo`, `curl`).
- Rejection of command chaining / metacharacters (`;`, `&&`, `|`, `` ` ``, `$()`).
- Rejection of disallowed flags (e.g., `dmidecode --dump-bin`, `lsblk --output-all` arbitrary injection).
- Rejection of path traversal in sysfs/procfs readers (`../../etc/passwd`, symlink escapes).
- Timeout enforcement on slow/stalled mock subprocesses.
- Output byte cap enforcement on oversized stdout payloads.
- Sanitization of `GEMINI_API_KEY`, hostnames, serials, and `/home/<username>` in logs and cloud prompts.
- Prompt injection resilience tests (malicious BIOS/disk strings cannot override answer grounding).
