"""Offline evaluation and micro-benchmark runner for HardwareGPT."""

from __future__ import annotations

import sys
import tempfile
import time
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from app.agents import HardwareAgentGraph, MockLLMProvider
from app.core.config import Settings
from app.inspectors import CommandResponse
from app.services import ConversationService, InspectionService
from app.tools import ToolRegistry
from tests.eval.test_offline_eval import EVAL_CASES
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


def main() -> int:
    with tempfile.TemporaryDirectory() as tmp:
        env = build_linux_sys_env(Path(tmp))
        executor = FakeCommandExecutor(
            {
                "lscpu_json": CommandResponse(tool_id="lscpu_json", stdout=LSCPU_JSON_INTEL),
                "free_bytes": CommandResponse(tool_id="free_bytes", stdout=FREE_BYTES_16G),
                "lsblk_json": CommandResponse(tool_id="lsblk_json", stdout=LSBLK_JSON_NVME_SATA),
                "lspci_vmm": CommandResponse(tool_id="lspci_vmm", stdout=LSPCI_VMM_HYBRID),
                "lspci_kernel": CommandResponse(tool_id="lspci_kernel", stdout=LSPCI_NNK_HYBRID),
                "dmidecode_mem": CommandResponse(
                    tool_id="dmidecode_mem", stdout=DMIDECODE_MEM_1_OF_2
                ),
            }
        )
        settings = Settings(llm_provider="mock")
        registry = ToolRegistry(executor=executor, env=env)
        agent = HardwareAgentGraph(
            inspection_service=InspectionService(registry, settings=settings),
            provider=MockLLMProvider(),
            settings=settings,
        )

        passed = 0
        latencies_ms: list[float] = []
        for case in EVAL_CASES:
            t0 = time.perf_counter()
            payload, _, domains = agent.run_turn(case.query)
            dt_ms = (time.perf_counter() - t0) * 1000.0
            latencies_ms.append(dt_ms)

            ok = (
                domains == case.expected_domains
                and all(m in payload.answer_text for m in case.must_contain)
                and all(f not in payload.answer_text for f in case.must_not_contain)
            )
            if ok:
                passed += 1
            print(f"[{'PASS' if ok else 'FAIL'}] {case.name} ({dt_ms:.2f} ms)")

        # Cached follow-up benchmark
        svc = ConversationService(agent)
        svc.ask("How much RAM do I have?", session_id="bench")
        t_bench = time.perf_counter()
        for _ in range(25):
            svc.ask("How much RAM do I have?", session_id="bench")
        avg_cached_ms = ((time.perf_counter() - t_bench) * 1000.0) / 25.0

        avg_uncached_ms = sum(latencies_ms) / len(latencies_ms)
        print(
            f"\nEval summary: {passed}/{len(EVAL_CASES)} passed | "
            f"avg_uncached={avg_uncached_ms:.2f} ms | avg_cached={avg_cached_ms:.2f} ms"
        )
        return 0 if passed == len(EVAL_CASES) else 1


if __name__ == "__main__":
    raise SystemExit(main())
