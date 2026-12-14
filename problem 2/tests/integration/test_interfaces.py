"""Integration tests for Rich CLI, FastAPI endpoints, and Streamlit UI."""

from __future__ import annotations

import asyncio
from io import StringIO
from pathlib import Path
from unittest.mock import patch

import httpx
import pytest
from rich.console import Console
from streamlit.testing.v1 import AppTest

from app.core.config import Settings
from app.inspectors import CommandResponse
from app.interfaces import AppRuntime, build_runtime, cli_main, create_app
from app.interfaces.cli import run_repl
from tests.fixtures.linux_profiles import (
    DMIDECODE_MEM_1_OF_2,
    FREE_BYTES_16G,
    LSBLK_JSON_NVME_SATA,
    LSCPU_JSON_INTEL,
    LSPCI_NNK_HYBRID,
    LSPCI_VMM_HYBRID,
    FakeCommandExecutor,
    build_linux_sys_env,
)


def _make_test_runtime(tmp_path: Path, *, dmidecode_denied: bool = False) -> AppRuntime:
    env = build_linux_sys_env(tmp_path)
    executor = FakeCommandExecutor(
        {
            "lscpu_json": CommandResponse(tool_id="lscpu_json", stdout=LSCPU_JSON_INTEL),
            "free_bytes": CommandResponse(tool_id="free_bytes", stdout=FREE_BYTES_16G),
            "lsblk_json": CommandResponse(tool_id="lsblk_json", stdout=LSBLK_JSON_NVME_SATA),
            "lspci_vmm": CommandResponse(tool_id="lspci_vmm", stdout=LSPCI_VMM_HYBRID),
            "lspci_kernel": CommandResponse(tool_id="lspci_kernel", stdout=LSPCI_NNK_HYBRID),
            "dmidecode_mem": (
                CommandResponse(
                    tool_id="dmidecode_mem",
                    exit_code=1,
                    permission_denied=True,
                    stderr="/dev/mem: Permission denied",
                )
                if dmidecode_denied
                else CommandResponse(tool_id="dmidecode_mem", stdout=DMIDECODE_MEM_1_OF_2)
            ),
        }
    )
    settings = Settings(_env_file=None, llm_provider="mock", privacy_mode="strict")
    return build_runtime(settings=settings, executor=executor, env=env)


@pytest.mark.integration
def test_cli_oneshot_and_repl_commands(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    runtime = _make_test_runtime(tmp_path, dmidecode_denied=True)
    buf = StringIO()
    console = Console(file=buf, force_terminal=False, width=120)

    exit_code = cli_main(
        ["--ask", "Can I upgrade my RAM?", "--evidence"],
        runtime=runtime,
        console=console,
    )
    assert exit_code == 0
    output = buf.getvalue()
    assert "Confirmed facts:" in output
    assert "Inspection Evidence" in output
    assert "Permission / Access Notice" in output

    # REPL session exercising slash commands and exit
    repl_buf = StringIO()
    repl_console = Console(file=repl_buf, force_terminal=False, width=120)
    commands = iter(
        ["/help", "/evidence", "/privacy", "How much RAM do I have?", "/refresh", "/clear", "/exit"]
    )
    monkeypatch.setattr(repl_console, "input", lambda _prompt="": next(commands))
    repl_exit = run_repl(runtime, console=repl_console, session_id="repl-test")
    assert repl_exit == 0
    repl_out = repl_buf.getvalue()
    assert "Evidence display is now ON" in repl_out
    assert "15.68 GiB" in repl_out
    assert "Session history and cache cleared" in repl_out


@pytest.mark.integration
def test_cli_missing_gemini_key_returns_config_error(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.setenv("HARDWAREGPT_LLM_PROVIDER", "gemini")
    from app.core.config import get_settings

    get_settings.cache_clear()
    buf = StringIO()
    console = Console(file=buf, force_terminal=False, width=120)
    code = cli_main(["--provider", "gemini", "--ask", "CPU?"], console=console)
    get_settings.cache_clear()
    assert code == 2
    assert "Configuration Error" in buf.getvalue()


@pytest.mark.integration
def test_fastapi_endpoints(tmp_path: Path) -> None:
    runtime = _make_test_runtime(tmp_path)
    api = create_app(runtime=runtime)

    async def _exercise() -> None:
        transport = httpx.ASGITransport(app=api)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            health_resp = await client.get("/health")
            assert health_resp.status_code == 200
            assert health_resp.json() == {
                "status": "ok",
                "provider": "mock",
                "privacy_mode": "strict",
            }

            chat_resp = await client.post(
                "/chat",
                json={"question": "Is my SSD NVMe?", "session_id": "api-s1"},
            )
            assert chat_resp.status_code == 200
            body = chat_resp.json()
            assert "Samsung SSD 980 PRO 1TB" in body["answer_text"]
            assert body["domains_used"] == ["storage"]

            inspect_resp = await client.get("/inspect/cpu")
            assert inspect_resp.status_code == 200
            assert inspect_resp.json()["cpu"]["model"] == "13th Gen Intel(R) Core(TM) i7-1360P"

            clear_resp = await client.post("/sessions/api-s1/clear")
            assert clear_resp.status_code == 200
            assert clear_resp.json()["status"] == "cleared"

    asyncio.run(_exercise())


@pytest.mark.integration
def test_streamlit_app_renders_and_handles_chat(tmp_path: Path) -> None:
    runtime = _make_test_runtime(tmp_path, dmidecode_denied=True)
    script_path = Path(__file__).resolve().parents[2] / "app" / "interfaces" / "streamlit_app.py"

    with patch("app.interfaces.runtime.build_runtime", return_value=runtime):
        at = AppTest.from_file(script_path, default_timeout=10).run()
        assert not at.exception
        assert at.title[0].value == "HardwareGPT"

        # Submit a RAM upgrade question via chat_input
        at.chat_input(key="hardware_chat_input").set_value("Can I upgrade my RAM?").run()
        assert not at.exception
        assert any("Confirmed facts:" in m.value for m in at.markdown)
        assert len(at.warning) >= 1
        assert len(at.dataframe) >= 1

        # Clear chat via sidebar button
        at.button(key="clear_chat_btn").click().run()
        assert not at.exception
        assert at.session_state["chat_messages"] == []
