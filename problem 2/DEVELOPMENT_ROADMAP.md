# Development Roadmap & Milestone Gates — HardwareGPT

This roadmap enforces an **approval-gated, single-milestone-at-a-time** execution model. Each milestone requires implementation, automated verification, honest reporting, and user sign-off before proceeding.

---

## Milestone 1 — Architecture and Project Foundation ✅ Completed
**Goal:** Establish a clean, typed, testable Python package foundation.
- **Tasks:**
  - Initialize project scaffolding (`app/`, `tests/`, `scripts/`, `docs/`).
  - Create `pyproject.toml` (dependencies: `pydantic`, `pydantic-settings`, `psutil`, `langgraph`, `langchain-core`, `langchain-google-genai`, `langchain-ollama`, `rich`, `fastapi`, `uvicorn`, `streamlit`; dev: `pytest`, `pytest-cov`, `ruff`, `mypy`).
  - Create `.gitignore` (ensuring `.env`, `.venv`, `__pycache__`, `.pytest_cache`, `.mypy_cache`, coverage files are ignored) and `.env.example`.
  - Implement `app/core/config.py`, `app/core/errors.py`, `app/core/logging.py` (with log sanitization filter).
  - Add foundational unit tests for config, error hierarchy, and log redaction.
- **Exit Criteria:** `uv sync`, `pytest`, `ruff check`, and `mypy` pass cleanly. *(Verified: 5/5 tests passed, 88% coverage, ruff & mypy clean.)*

---

## Milestone 2 — Hardware Inspection Engine ✅ Completed
**Goal:** Build normalized Pydantic schemas, deterministic parsers, and all 6 hardware inspectors with evidence tracking.
- **Tasks:**
  - Implement `app/schemas/` (`common.py`, `cpu.py`, `memory.py`, `storage.py`, `gpu.py`, `motherboard.py`, `system.py`, `agent.py`).
  - Implement `app/parsers/` (`lscpu`, `memory`, `lsblk`, `lspci`, `dmi`, `system`) with fixture-backed edge-case handling (missing fields, localized/empty outputs, NVMe vs SATA vs eMMC).
  - Implement `app/inspectors/` (`CPUInspector`, `MemoryInspector`, `StorageInspector`, `GPUInspector`, `MotherboardInspector`, `SystemInspector`) using injectable `proc_root`, `sys_root`, `psutil` adapter, and command runner interfaces.
  - Attach `EvidenceRecord` (source, UTC timestamp, availability, permission, confidence) to every inspected domain.
  - Create Linux hardware fixture sets in `tests/fixtures/` (Intel/AMD laptops, NVMe/SATA, single/hybrid GPU, unprivileged vs privileged DMI).
- **Exit Criteria:** Unit tests for every schema, parser, and inspector pass across diverse hardware fixtures without touching host Windows hardware. *(Verified: 17/17 tests passed, 82% coverage, ruff & mypy strict clean.)*

---

## Milestone 3 — Security and Permissions ✅ Completed
**Goal:** Lock down all tool execution behind the allow-listed `ToolRegistry` and `SafeCommandRunner`.
- **Tasks:**
  - Implement `app/security/policy.py`, `validator.py`, `runner.py`, `sanitizer.py`.
  - Implement `app/tools/registry.py` and `app/tools/definitions.py`.
  - Wire `inspectors/` to execute external Linux commands *only* through `ToolRegistry`.
  - Implement graceful permission handling (`PermissionDeniedError` -> `PERMISSION_DENIED` evidence) and missing utility fallback (`ToolUnavailableError` -> `TOOL_MISSING` + `/proc` or `/sys` fallback).
  - Write comprehensive `tests/security/` suite (unsafe commands, metacharacters, flag injection, path traversal, timeouts, byte caps, `sudo` rejection, log/privacy redaction).
- **Exit Criteria:** All security tests pass; zero `shell=True` anywhere in codebase. *(Verified: 42/42 tests passed including 25 security tests, 83% coverage, ruff & mypy strict clean.)*

---

## Milestone 4 — AI Agent and Tool Calling ✅ Completed
**Goal:** Build the LangGraph agent, provider abstraction, relevance routing, and grounded answer generator.
- **Tasks:**
  - Implement `app/agents/providers.py` (`LLMProvider` protocol + `GeminiProvider`, `OllamaProvider`, `MockLLMProvider`).
  - Implement `app/agents/prompts.py` with strict anti-hallucination, prompt-injection boundaries, and upgrade-classification rules (Confirmed / Inference / Unknown).
  - Implement `app/agents/router.py` and `app/agents/graph.py` (LangGraph workflow).
  - Implement `app/services/inspection_service.py` and `app/services/privacy_service.py`.
  - Write tool-calling, unknown-information, upgrade-reasoning, and prompt-injection tests using `MockLLMProvider` + fixtures.
- **Exit Criteria:** Agent routes questions to minimal required tools, refuses to fabricate unknown specs, and passes offline tool-calling & grounding tests. *(Verified: 48/48 tests passed, 80% coverage, ruff & mypy strict clean.)*

---

## Milestone 5 — Conversation Management ✅ Completed
**Goal:** Support multi-turn follow-ups, coreference resolution, and smart inspection caching.
- **Tasks:**
  - Implement `app/agents/state.py` and `app/services/conversation_service.py`.
  - Add follow-up domain resolution ("it", "that", "what about the GPU?", "can I upgrade it?").
  - Implement TTL-aware snapshot reuse (reuse static specs within TTL; refresh dynamic RAM/uptime when stale or on explicit refresh request).
  - Write `tests/integration/test_conversations.py` covering multi-turn sequences and cache freshness/invalidation.
- **Exit Criteria:** Multi-turn follow-up tests verify accurate context carryover and minimal redundant tool execution. *(Verified: 51/51 tests passed, 81% coverage, ruff & mypy strict clean.)*

---

## Milestone 6 — User Interface ✅ Completed
**Goal:** Deliver a polished Rich CLI, optional FastAPI endpoints, and a Streamlit web chat interface.
- **Tasks:**
  - Implement `app/interfaces/cli.py` (interactive Rich REPL with evidence toggle `/evidence`, `/refresh`, `/privacy`, `/clear`, `/help`) and `app/main.py`.
  - Implement `app/interfaces/api.py` (FastAPI `/health`, `/inspect`, `/chat`).
  - Read `developing-with-streamlit` skill and implement `app/interfaces/streamlit_app.py` displaying chat, hardware summary cards, expandable `EvidenceRecord` provenance table, and permission/unavailable warnings.
  - Add interface smoke/integration tests (`CliRunner` / FastAPI `TestClient`).
- **Exit Criteria:** CLI, FastAPI, and Streamlit launch cleanly without errors and pass UI/API smoke tests. *(Verified: 55/55 tests passed across sandboxed + loopback interface runs, 81% combined coverage, ruff & mypy strict clean.)*

---

## Milestone 7 — Testing and Production Hardening ✅ Completed
**Goal:** Final verification, quality gates, offline evaluation, Linux verification kit, and complete documentation.
- **Tasks:**
  - Expand `tests/eval/` offline benchmark suite (precision of tool selection, hallucination rate = 0%, unknown-field honesty) and `scripts/run_eval.py`.
  - Create `scripts/verify_linux_host.py` for end-to-end verification on a physical Linux laptop.
  - Run `pytest --cov=app`, `ruff check`, `ruff format --check`, and `mypy app`.
  - Write comprehensive `README.md`, `docs/api.md`, and `docs/testing.md` covering all 17 required README sections and honest verification scope (Windows test results vs. live Linux checklist).
- **Exit Criteria:** Zero lint/type errors, all tests passing with measured coverage report, complete documentation ready for GitHub & interview review. *(Verified: 63/63 tests passed across sandboxed + loopback runs, 85% combined coverage, 6/6 offline eval cases passed, ruff & mypy strict clean.)*
