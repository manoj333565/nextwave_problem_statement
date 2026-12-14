# HardwareGPT — AI-Powered Hardware Q&A Assistant for Linux

## 1. Project Overview
**HardwareGPT** is a local-first, security-hardened AI assistant that answers natural-language questions about a Linux laptop's hardware in plain language. Instead of letting an LLM guess specifications or run shell commands, HardwareGPT routes questions to strictly allow-listed, read-only Linux inspection tools, parses outputs into Pydantic schemas with `EvidenceRecord` provenance, and synthesizes grounded answers across multi-turn conversations.

## 2. Problem Statement
Users often want quick, plain-language answers about their Linux machine (*"How much RAM do I have?"*, *"Is my SSD NVMe?"*, *"Can I upgrade my RAM?"*) without manually parsing `lscpu`, `lsblk`, `free`, `lspci`, `dmidecode`, `/proc`, and `/sys`. The engineering challenge is designing safe tool calling, handling root-restricted data gracefully, avoiding hallucinations when specs are unavailable, and protecting user privacy.

## 3. Features
- **Controlled Allow-Listed Tool Calling:** Fixed binary + argument specifications enforced via `ToolRegistry` and `SafeCommandRunner` (`shell=False`, timeouts, byte caps).
- **Six Modular Hardware Inspectors:** CPU, Memory (including DIMM slots & max capacity when permitted), Storage (NVMe/SATA/eMMC, partitions, free space), GPU (integrated vs. dedicated, driver, sysfs VRAM), Motherboard/BIOS, and Linux System/OS.
- **Multi-Source Linux Portability:** Combines CLI tools (`lscpu`, `lsblk`, `free`, `lspci`, `dmidecode`, `uname`) with `/proc`, `/sys`, and `psutil` fallbacks.
- **Permission-Aware Degradation:** Reads `/sys/class/dmi/id` unprivileged first and reports `PERMISSION_DENIED` cleanly when `dmidecode` requires root—never running `sudo` automatically.
- **Anti-Hallucination & Upgrade Reasoning:** Attaches `EvidenceRecord` metadata to every domain and separates **Confirmed Facts**, **Technical Inferences**, and **Unknown Information**.
- **Multi-Turn Follow-Ups & TTL Caching:** Maintains LangGraph conversation state for follow-ups (*"Can I upgrade it?"*, *"What driver does it use?"*) with separate TTLs for static specs and dynamic usage metrics.
- **Privacy & Pluggable Providers:** Supports cloud Gemini API (with `strict` hostname/UUID/MAC/`/home/<user>` redaction), 100% local Ollama inference, and an offline deterministic `mock` provider.
- **Three Decoupled Interfaces:** Rich interactive CLI, FastAPI local HTTP API, and Streamlit web chat interface.

## 4. Architecture
See [ARCHITECTURE.md](ARCHITECTURE.md) for the complete 12-component design. High-level request flow:

```text
User Question -> ConversationService -> LangGraph (plan_tools -> execute_tools -> synthesize_answer)
                                                        |                     ^
                                                        v                     |
                                                   ToolRegistry -> Security -> Inspectors -> Parsers -> Pydantic + EvidenceRecord
```

## 5. Technology Stack
- **Backend & Validation:** Python `>=3.11`, Pydantic v2, `pydantic-settings`, `psutil`, FastAPI, Uvicorn
- **Agent & LLMs:** LangGraph, `langchain-core`, `langchain-google-genai`, `langchain-ollama`
- **Interfaces:** Rich + `prompt_toolkit` (CLI), Streamlit (`1.68`)
- **Quality & Testing:** Pytest, `pytest-cov`, Ruff, MyPy (`strict = true`), `httpx`, `uv`

## 6. Project Structure

```text
hardwaregpt/
├── app/
│   ├── core/          # Settings, typed domain errors, sanitized logging
│   ├── schemas/       # Pydantic hardware models, EvidenceRecord, AnswerPayload
│   ├── parsers/       # Pure parsers for lscpu, lsblk, free, lspci, dmidecode, /proc, /etc
│   ├── inspectors/    # 6 domain inspectors with multi-source fallbacks
│   ├── security/      # Allow-list policy, validators, SafeCommandRunner, sanitizer
│   ├── tools/         # Declarative DomainToolSpecs and central ToolRegistry
│   ├── services/      # InspectionService, PrivacyService, ConversationService
│   ├── agents/        # LangGraph state, router, prompts, Gemini/Ollama/Mock providers
│   ├── interfaces/    # Shared runtime, Rich CLI, FastAPI, Streamlit web UI
│   └── main.py        # CLI entrypoint
├── tests/             # Unit, security, integration, eval suites + Linux fixtures
├── scripts/           # Offline eval runner & live Linux host verification script
├── docs/              # API reference and testing documentation
├── ARCHITECTURE.md
├── SECURITY_DESIGN.md
├── IMPLEMENTATION_PLAN.md
├── DEVELOPMENT_ROADMAP.md
├── pyproject.toml
└── .env.example
```

## 7. Installation Instructions

```bash
# Clone / enter the repository
cd hardwaregpt

# Install runtime and dev dependencies using uv
uv sync
```

## 8. Environment Setup

```bash
cp .env.example .env
```

Edit `.env` to choose your provider:
- **Cloud Gemini:** Set `HARDWAREGPT_LLM_PROVIDER=gemini` and `GEMINI_API_KEY=...` (keep `HARDWAREGPT_PRIVACY_MODE=strict`).
- **Local Private Ollama:** Set `HARDWAREGPT_LLM_PROVIDER=ollama` and `OLLAMA_MODEL=llama3.1:8b` (ensure Ollama is running locally).
- **Offline / No-Key Demo:** Set `HARDWAREGPT_LLM_PROVIDER=mock`.

Never commit `.env` to Git.

## 9. How to Run

### Interactive Rich CLI
```bash
uv run python -m app.main
# Or single-question mode with structured evidence table:
uv run python -m app.main --ask "Can I upgrade my RAM?" --evidence --provider mock
```
CLI slash commands: `/evidence`, `/refresh`, `/clear`, `/privacy`, `/help`, `/exit`.

### Streamlit Web Chat UI
```bash
uv run streamlit run app/interfaces/streamlit_app.py
```

### FastAPI Local HTTP Service
```bash
uv run uvicorn app.interfaces.api:create_app --factory --host 127.0.0.1 --port 8000
```
See [docs/api.md](docs/api.md) for endpoint details.

## 10. How Hardware Inspection Works
Each of the 6 inspectors prioritizes unprivileged, structured sources and degrades across fallbacks:
1. **CPU (`CPUInspector`):** `lscpu -J` -> `lscpu` text -> `/proc/cpuinfo` + `/sys/devices/system/cpu/cpu0/cpufreq` + `psutil`.
2. **Memory (`MemoryInspector`):** `free -b` -> `/proc/meminfo` -> `psutil.virtual_memory`; plus `dmidecode -t memory` for DIMM slots and max capacity (marked `PERMISSION_DENIED` if unprivileged).
3. **Storage (`StorageInspector`):** `lsblk -J -b` -> `/sys/block/*` + `psutil.disk_usage` for mountpoints.
4. **GPU (`GPUInspector`):** `lspci -vmm -nn` + `lspci -nnk` -> `/sys/class/drm/card*` (reads `mem_info_vram_total` when exposed; otherwise marks VRAM unavailable).
5. **Motherboard & BIOS (`MotherboardInspector`):** `/sys/class/dmi/id/*` (unprivileged on most distros) -> `dmidecode -t baseboard` / `dmidecode -t bios`.
6. **System (`SystemInspector`):** `/etc/os-release`, `uname`, `/proc/uptime` -> `psutil.boot_time`.

## 11. AI Tool-Calling Workflow
1. `ConversationService` passes the user query, conversation history, cached `HardwareSnapshot`, and `last_inspected_domains` into `HardwareAgentGraph`.
2. `plan_tools` asks the `LLMProvider` (or fallback router) to choose from the 7 allow-listed `DOMAIN_TOOLS` (`inspect_cpu`, `inspect_memory`, `inspect_storage`, `inspect_gpu`, `inspect_motherboard`, `inspect_system`, `inspect_all_hardware`) with `{refresh: bool}`.
3. `execute_tools` validates every `ToolRequest` via `validate_planned_requests` and runs `InspectionService` -> `ToolRegistry` -> `SafeCommandRunner`, reusing fresh cached snapshots unless `refresh=True` or TTL expired.
4. `synthesize_answer` serializes only active domains through `PrivacyService` (redacting cloud payloads and framing inside `<hardware_evidence_json>`) and builds `AnswerPayload` with `EvidenceRecord` provenance.

## 12. Security Design
See [SECURITY_DESIGN.md](SECURITY_DESIGN.md) for the full threat model. Key controls:
- **Strict Allow-List (`app/security/policy.py`):** Only 10 fixed read-only command specs are permitted; `sh`, `bash`, `sudo`, `rm`, `cat`, `curl`, etc. are forbidden.
- **Safe Subprocess Execution (`SafeCommandRunner`):** `shell=False`, `stdin=DEVNULL`, sanitized `PATH`/`LC_ALL=C`, trusted binary directories only, `5.0s` default timeout, and `256 KB` stdout/stderr cap.
- **Argument & Path Validation:** LLM tools accept only `refresh: bool`; `/proc` and `/sys` reads block `..`, null bytes, and root-anchored paths.
- **Prompt Injection Defense:** Untrusted hardware strings are serialized into `<hardware_evidence_json>` with closing-tag neutralization and untrusted-data system instructions.

## 13. Privacy Considerations
- **Cloud Privacy Filter (`HARDWAREGPT_PRIVACY_MODE=strict`):** Redacts hostnames, `/home/<username>` paths, UUIDs, and MAC addresses before sending evidence to Gemini.
- **Sanitized Logging (`SanitizingFilter`):** Strips `GEMINI_API_KEY`, Bearer tokens, UUIDs, and home usernames from application logs.
- **100% Local Option:** Selecting `HARDWAREGPT_LLM_PROVIDER=ollama` keeps both hardware inspection and LLM inference strictly on-device.

## 14. Testing Instructions
See [docs/testing.md](docs/testing.md) for full details.
```bash
uv run ruff check app tests scripts
uv run ruff format --check app tests scripts
uv run mypy app scripts
uv run pytest -v --cov=app
uv run python scripts/run_eval.py
# On a physical Linux laptop:
uv run python scripts/verify_linux_host.py
```

## 15. Example Questions and Answers

- **Q:** *"How much RAM do I have?"*  
  **A:** `RAM: 15.68 GiB total, 9.87 GiB available (DDR5), 1 of 2 slots used, board max 64.0 GB.`
- **Q:** *"Is my SSD NVMe?"*  
  **A:** `Storage devices: nvme0n1 (Samsung SSD 980 PRO 1TB, 931.51 GiB, nvme/ssd); sda (ST1000LM049-2GH172, 931.51 GiB, sata/hdd).`
- **Q:** *"Can I upgrade my RAM?"* (when `dmidecode` requires root)  
  **A:** `Confirmed facts: 15.68 GiB total installed RAM.`  
  `Unknown information: I could not verify this information from the available system data. Slot count and board maximum capacity could not be verified (SMBIOS/dmidecode data unavailable or permission-restricted).`
- **Q:** *"How much VRAM does my NVIDIA GPU have?"* (when unprivileged `lspci` omits VRAM)  
  **A:** `GPU(s): Intel Corporation Raptor Lake-P [Iris Xe Graphics] [integrated], driver=i915; NVIDIA Corporation GA107M [GeForce RTX 3050 Mobile] [dedicated], driver=nvidia.`  
  `I could not verify this information from the available system data (VRAM size is not exposed by lspci or unprivileged sysfs).`

## 16. Limitations
- **Development vs. Host Linux Verification:** Automated tests in this workspace ran on Python 3.12 on Windows using deterministic Linux hardware fixtures and mocks because WSL was inaccessible in the sandbox (`Wsl/E_ACCESSDENIED`). Live Linux kernel/utility testing requires running `scripts/verify_linux_host.py` on a Linux host.
- **Privileged SMBIOS Data:** Without root/CAP_SYS_RAWIO, `dmidecode -t memory` cannot read DIMM slot counts or board max capacity on most Linux distributions. Optional administrator inspection can be performed manually by the user running `sudo dmidecode -t memory` in their own shell; HardwareGPT never invokes `sudo`.
- **OEM Firmware & Soldered RAM:** SMBIOS Type 16 `Maximum Capacity` reflects firmware-reported tables and does not detect soldered-only motherboard layouts when OEM tables omit that distinction.
- **GPU VRAM Reporting:** Integrated GPUs and unprivileged NVIDIA setups without `nvidia-smi` may not expose VRAM size via `lspci` or `/sys/class/drm`.

## 17. Future Improvements
- Optional read-only `nvidia-smi --query-gpu=memory.total --format=csv,noheader,nounits` entry in `ALLOWED_COMMANDS` for NVIDIA hosts.
- Persistent SQLite/JSON conversation store for resuming sessions across restarts.
- Optional Linux hardware profile snapshot export/import for remote troubleshooting.
