# Implementation Plan — HardwareGPT

**Project:** HardwareGPT — Production-Oriented AI Hardware Q&A Assistant for Linux  
**Workspace:** `e:\Nextwave project\problem 2`  
**Status:** Planning Phase (Awaiting Approval)

---

## 1. Problem Analysis & Core Design Priorities

HardwareGPT is a local-first AI assistant that runs on a Linux laptop, inspects actual host hardware safely, normalizes raw system outputs into validated schemas with provenance, and answers natural-language questions (including multi-turn follow-ups) without fabricating specifications.

Per the problem statement and interviewer emphasis, engineering effort is weighted toward:
1. **Tool-calling design & relevance routing:** Mapping user intent (and follow-up references) to the minimal, appropriate inspection tools rather than dumping the entire machine state or letting an LLM invent shell commands.
2. **Safety & permission awareness:** Strict allow-listed, read-only tool execution (`shell=False`, validated arguments, timeouts, byte limits), graceful degradation when utilities like `dmidecode` require root, and zero automatic privilege escalation (`sudo`).
3. **Accuracy & grounded evidence:** Every answer separates confirmed facts, technical inferences, and unknown information, backed by structured `EvidenceRecord` metadata (source, timestamp, availability, permission status).
4. **Portability & privacy:** Multi-source fallbacks across Linux distributions (`/sys`, `/proc`, `psutil`, standard CLI tools), optional privacy redaction for cloud LLMs, and optional local inference via Ollama.

---

## 2. Environment Assessment & Constraints

Inspection of the current development workspace (`e:\Nextwave project\problem 2`) established:
- **Workspace state:** Empty directory (0 files); not yet initialized as a Git repository.
- **Host OS:** Windows (development environment).
- **Available toolchain:** Python `3.12.2`, `uv 0.12.15`, `git 2.51.0`.
- **WSL availability:** `wsl` returned `Wsl/E_ACCESSDENIED` inside the sandboxed execution environment.

### Impact & Mitigation Strategy
Because the development sandbox runs on Windows while the target runtime is a Linux laptop:
1. **Dependency Injection for System Interfaces:** All inspection modules will read `/proc` and `/sys` via configurable root paths (`proc_root: Path`, `sys_root: Path`) and invoke binaries through an injectable `CommandRunner` interface.
2. **Deterministic Linux Fixtures:** `tests/fixtures/` will capture realistic outputs from diverse Linux hardware profiles (Intel/AMD/ARM laptops, NVMe/SATA/eMMC storage, integrated/hybrid/discrete GPUs, privileged vs. unprivileged `dmidecode`, missing utilities, localized/non-standard outputs).
3. **Honest Verification Scope:** Automated unit, integration, security, and evaluation suites will run and pass on Python 3.12 in this workspace. Live host-Linux verification (`lscpu`, `lsblk`, `/sys/class/dmi/id`, real `dmidecode`) will be documented separately with a verification script/checklist to run on an actual Linux laptop rather than fabricated on Windows.

---

## 3. Proposed Technology Stack

| Layer | Technology | Justification |
| :--- | :--- | :--- |
| **Language & Packaging** | Python `>=3.11` (3.12 tested), `uv`, `pyproject.toml` | Modern typing, fast reproducible venv/lock management, standard `src`/package layout. |
| **Data Validation** | `pydantic>=2.7`, `pydantic-settings` | Strict typed schemas for hardware specs, tool arguments, evidence, and env config. |
| **System Telemetry** | `psutil`, `/proc`, `/sys`, Linux CLI tools | Cross-distro baseline from `psutil` + `/proc` + `/sys`, enriched by `lscpu`, `lsblk`, `free`, `lspci`, `dmidecode`. |
| **Agent Orchestration** | `langgraph`, `langchain-core` | Explicit stateful graph for intent routing, tool execution, follow-up reuse, and grounded synthesis. |
| **LLM Providers** | Gemini API (`google-genai` / `langchain-google-genai`), Ollama (`langchain-ollama`), Mock/Deterministic | Provider interface (`LLMProvider`) allows switching cloud vs. local private model or offline test mock without touching core logic. |
| **User Interfaces** | `rich` + `prompt_toolkit` (CLI), `streamlit` (Web UI), `fastapi` (optional local API) | Core engine stays UI-agnostic; CLI satisfies primary requirement cleanly, Streamlit adds rich evidence inspection. |
| **Testing & Quality** | `pytest`, `pytest-cov`, `ruff`, `mypy` | Automated verification, type safety, lint/format consistency, coverage tracking. |

*Explicitly excluded:* Docker for core inspection (must inspect host Linux directly), external databases (in-memory/JSON session persistence is sufficient), and arbitrary bash/shell tool plugins.

---

## 4. Target Project Structure

```text
hardwaregpt/
├── app/
│   ├── __init__.py
│   ├── main.py                     # CLI & service entrypoint
│   ├── core/
│   │   ├── config.py               # Pydantic settings, privacy & timeout defaults
│   │   ├── errors.py               # Typed domain exceptions
│   │   └── logging.py              # Structured JSON/console logging with PII/secret sanitization
│   ├── schemas/
│   │   ├── common.py               # AvailabilityStatus, PermissionStatus, EvidenceRecord
│   │   ├── cpu.py                  # CPUInfo schema
│   │   ├── memory.py               # MemoryInfo, MemoryModule, SlotSummary schemas
│   │   ├── storage.py              # StorageDevice, PartitionInfo, StorageInfo schemas
│   │   ├── gpu.py                  # GPUDevice, GPUInfo schemas
│   │   ├── motherboard.py          # MotherboardBIOSInfo schema
│   │   ├── system.py               # SystemInfo schema
│   │   └── agent.py                # ToolRequest, ToolResult, HardwareSnapshot, AnswerPayload
│   ├── security/
│   │   ├── policy.py               # Security policy constants (timeouts, byte caps, allow-list)
│   │   ├── validator.py            # Argument & path validators (no traversal, no flags injection)
│   │   ├── runner.py               # Safe subprocess executor (shell=False, env reset, LC_ALL=C)
│   │   └── sanitizer.py            # Log & privacy redaction + untrusted output framing
│   ├── tools/
│   │   ├── registry.py             # Central ToolRegistry (only gateway for tool execution)
│   │   └── definitions.py          # Declarative allow-listed tool specs & LangGraph tool bindings
│   ├── parsers/
│   │   ├── lscpu.py                # lscpu JSON/text + /proc/cpuinfo parsers
│   │   ├── memory.py               # free, /proc/meminfo, dmidecode -t memory parsers
│   │   ├── lsblk.py                # lsblk -J + /sys/block rotational/transport parsers
│   │   ├── lspci.py                # lspci -vmm / -nnk GPU & controller parsers
│   │   ├── dmi.py                  # /sys/class/dmi/id + dmidecode -t bios/baseboard parsers
│   │   └── system.py               # /etc/os-release, uname, uptime parsers
│   ├── inspectors/
│   │   ├── base.py                 # BaseInspector protocol & Evidence helper
│   │   ├── cpu.py                  # CPUInspector
│   │   ├── memory.py               # MemoryInspector
│   │   ├── storage.py              # StorageInspector
│   │   ├── gpu.py                  # GPUInspector
│   │   ├── motherboard.py          # MotherboardInspector
│   │   └── system.py               # SystemInspector
│   ├── services/
│   │   ├── inspection_service.py   # Orchestrates inspectors, TTL cache, snapshot bundle
│   │   ├── privacy_service.py      # Redacts sensitive host identifiers before cloud LLM calls
│   │   └── conversation_service.py # Session lifecycle & state persistence
│   ├── agents/
│   │   ├── state.py                # LangGraph AgentState definition
│   │   ├── providers.py            # LLM provider abstraction (Gemini, Ollama, Fake/Mock)
│   │   ├── router.py               # Relevance & follow-up routing + cache hit logic
│   │   ├── prompts.py              # Trusted system prompts & prompt-injection boundaries
│   │   └── graph.py                # LangGraph workflow compilation & execution
│   └── interfaces/
│       ├── cli.py                  # Rich interactive CLI
│       ├── api.py                  # Optional FastAPI local endpoints (/ask, /inspect, /health)
│       └── streamlit_app.py        # Streamlit chat UI with evidence & permission drawer
├── tests/
│   ├── unit/
│   ├── integration/
│   ├── security/
│   ├── fixtures/
│   └── eval/                       # Offline Q&A & routing evaluation cases
├── scripts/
│   ├── verify_linux_host.py        # Smoke script for live Linux laptop verification
│   └── run_eval.py                 # Offline benchmark & accuracy evaluator
├── docs/
│   ├── api.md
│   └── testing.md
├── .env.example
├── .gitignore
├── pyproject.toml
├── README.md
├── ARCHITECTURE.md
├── SECURITY_DESIGN.md
├── DEVELOPMENT_ROADMAP.md
└── IMPLEMENTATION_PLAN.md
```

---

## 5. Configuration, Error-Handling & Logging Standards

### Configuration (`app/core/config.py`)
Managed via `pydantic-settings` (`BaseSettings`) loading `.env` (never committed):
- `HARDWAREGPT_LLM_PROVIDER`: `gemini | ollama | mock`
- `GEMINI_API_KEY`: SecretStr (never logged, optional if using Ollama/mock)
- `GEMINI_MODEL`: default configurable model name
- `OLLAMA_BASE_URL` / `OLLAMA_MODEL`: local endpoint (default `http://localhost:11434`)
- `HARDWAREGPT_PRIVACY_MODE`: `strict | standard` (redacts serial numbers, UUIDs, hostname before external LLM calls)
- `HARDWAREGPT_COMMAND_TIMEOUT_SEC`: default `5.0`
- `HARDWAREGPT_MAX_OUTPUT_BYTES`: default `262144` (256 KB)
- `HARDWAREGPT_CACHE_TTL_SEC`: default `60` for dynamic stats (RAM usage, uptime), `300` for static specs (CPU, motherboard, disk models)
- `HARDWAREGPT_LOG_LEVEL`: `INFO`

### Error-Handling Standard (`app/core/errors.py`)
Typed exception hierarchy; no bare `except:` or silent swallowing:
- `HardwareGPTError` (base)
  - `SecurityViolationError`: Disallowed tool, invalid argument, path traversal, or size/timeout violation.
  - `ToolUnavailableError`: Binary missing on host (`FileNotFoundError`) or unsupported platform.
  - `PermissionDeniedError`: EACCES/EPERM (e.g., `/dev/mem` or `dmidecode` without root).
  - `CommandTimeoutError`: Subprocess exceeded deadline.
  - `ParseError`: Unexpected tool output format (records raw truncated snippet in diagnostics, sets field status to `UNAVAILABLE`).
  - `LLMProviderError`: API auth, rate limit, or connectivity failure (surfaces clear actionable message).

### Logging Standard (`app/core/logging.py`)
- Uses standard `logging` with a custom `SanitizingFilter` that strips API keys, bearer tokens, and (in strict mode) hardware serials/UUIDs.
- Audit log records tool name, validated arguments, exit code, duration_ms, byte count, and permission outcome — never raw user secrets.

---

## 6. Milestone Summary

1. **Milestone 1 — Architecture and Project Foundation:** Repo scaffolding, `pyproject.toml`, `.env.example`, `.gitignore`, config, errors, logging, base tests.
2. **Milestone 2 — Hardware Inspection Engine:** Pydantic schemas, parsers, and all 6 inspectors (CPU, Memory, Storage, GPU, Motherboard/BIOS, System) with `/proc` & `/sys` fallbacks and `EvidenceRecord` tracking.
3. **Milestone 3 — Security and Permissions:** Allow-listed `ToolRegistry`, `SafeCommandRunner`, argument/path validators, timeouts, output caps, permission degradation (`dmidecode` vs `/sys/class/dmi/id`), and security tests.
4. **Milestone 4 — AI Agent and Tool Calling:** `LLMProvider` abstraction (Gemini + Ollama + deterministic mock), LangGraph state graph, relevance routing, strict evidence-only synthesis, anti-hallucination & upgrade-distinction rules.
5. **Milestone 5 — Conversation Management:** Multi-turn state, coreference resolution ("it", "what about the GPU?"), TTL-aware snapshot reuse vs. live refresh, follow-up tests.
6. **Milestone 6 — User Interface:** Rich interactive CLI, optional FastAPI service, and Streamlit chat interface (consulting `developing-with-streamlit` skill prior to implementation) showing answers, structured evidence, and permission notices.
7. **Milestone 7 — Testing and Production Hardening:** Full test suite, Ruff, MyPy, coverage report, offline evaluation harness, Linux host verification script, and complete documentation (`README.md`, `docs/api.md`, `docs/testing.md`).

---

## 7. Key Risks, Limitations & Assumptions

- **Windows Dev vs. Linux Runtime:** Real Linux kernel interfaces (`/proc`, `/sys`, `lscpu`, `lsblk`, `lspci`, `dmidecode`) cannot execute natively on Windows; live Linux validation depends on running `scripts/verify_linux_host.py` on a Linux machine.
- **Unprivileged RAM Upgrade Ceiling:** On many Linux laptops, `/sys/class/dmi/id` exposes board vendor/product/BIOS without root, whereas SMBIOS Type 16/17 (max supported memory capacity and individual DIMM slots) via `dmidecode` requires root (`CAP_SYS_RAWIO` / `/dev/mem` or `/sys/firmware/dmi/tables`). Without root, HardwareGPT will report installed RAM, mark slot/max capacity as `PERMISSION_DENIED`, and explicitly explain what cannot be verified.
- **Vendor Firmware Quirks:** Some OEM BIOS/UEFI tables report placeholder or inaccurate `Maximum Capacity` values in SMBIOS Type 16; answers must report the DMI-sourced figure with source attribution rather than guaranteeing OEM board limits.
- **Hybrid / Integrated GPUs & VRAM:** Linux `/sys/class/drm` and `lspci` often do not expose exact shared system RAM allocation for integrated GPUs; `vram_mb` will be marked `UNAVAILABLE` unless reliably reported (e.g., `mem_info_vram_total` on AMDGPU or `nvidia-smi` if allow-listed/available).
- **LLM Non-Determinism:** Cloud/local LLMs can occasionally misroute or attempt over-claiming; mitigated via strict tool schema binding, router validation, and deterministic prompt rules + offline eval tests.
