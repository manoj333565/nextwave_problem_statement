# Testing, Evaluation & Verification Guide — HardwareGPT

## 1. Test Architecture
Tests are hardware-independent by default, using deterministic Linux command fixtures (`tests/fixtures/linux_profiles.py`), virtual `/proc`, `/sys`, `/etc` trees (`tmp_path`), `FakePsutilAdapter`, and `MockLLMProvider`.

| Suite | Location | Purpose |
| :--- | :--- | :--- |
| **Core Unit Tests** | `tests/unit/test_core_foundation.py` | Settings bounds, error hierarchy, secret/PII log sanitization |
| **Schema & Parser Tests** | `tests/unit/test_schemas.py`, `test_parsers.py`, `test_portability_and_errors.py` | Pydantic validation, `lscpu`, `lsblk`, `free`, `meminfo`, `dmidecode`, `lspci`, `/etc/os-release` edge cases |
| **Inspector Tests** | `tests/unit/test_inspectors.py` | All 6 inspectors, sysfs/procfs fallbacks, unprivileged `dmidecode`, path traversal rejection |
| **Security Tests** | `tests/security/test_security_boundaries.py` | Allow-list enforcement, metacharacter/flag injection rejection, `shell=False`, timeouts, output byte caps, prompt-injection framing, static `shell=True` scan |
| **Agent & Conversation Tests** | `tests/integration/test_agent_workflow.py`, `test_conversations.py` | LangGraph routing, unknown-data honesty, upgrade reasoning, blocked LLM tool calls, follow-up coreference, cache TTLs |
| **Interface Tests** | `tests/integration/test_interfaces.py` | Rich CLI (`--ask` + REPL), FastAPI ASGI endpoints, Streamlit `AppTest` |
| **Offline Eval & Benchmarks** | `tests/eval/test_offline_eval.py`, `scripts/run_eval.py` | Routing precision, anti-hallucination, indirect prompt injection, latency benchmark |

## 2. Running Automated Checks

```bash
uv run ruff check app tests scripts
uv run ruff format --check app tests scripts
uv run mypy app scripts
uv run pytest -v --cov=app
uv run python scripts/run_eval.py
```

*Windows Sandbox Note:* Inside restricted sandboxes where Windows loopback `socket.socketpair()` is blocked, `test_fastapi_endpoints` and `test_streamlit_app_renders_and_handles_chat` require loopback socket permission while all remaining tests run fully isolated without network/loopback access.

## 3. Live Linux Host Verification
On an actual Linux laptop (Ubuntu, Fedora, Arch, Debian, etc.), run:
```bash
uv run python scripts/verify_linux_host.py
```
Verify:
1. Unprivileged inspection succeeds for CPU, RAM totals, Storage (`lsblk`), GPU (`lspci`/`drm`), Motherboard (`/sys/class/dmi/id`), and System (`/etc/os-release`, `/proc/uptime`).
2. `dmidecode -t memory` cleanly records `PERMISSION_DENIED` when run as a normal user without prompting for `sudo`.
3. `SafeCommandRunner` enforces timeouts and output caps cleanly on real utilities.
