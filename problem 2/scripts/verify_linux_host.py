"""Live Linux laptop verification script for HardwareGPT."""

from __future__ import annotations

import platform
import sys
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from app.core.config import Settings
from app.interfaces import build_runtime
from app.schemas.common import HardwareDomain


def main() -> int:
    if platform.system() != "Linux":
        print(
            f"Live Linux host verification skipped: current OS is {platform.system()}.\n"
            "Run this script on an actual Linux laptop to verify host /proc, /sys, "
            "lscpu, lsblk, free, lspci, and dmidecode permissions."
        )
        return 0

    settings = Settings(llm_provider="mock")
    runtime = build_runtime(settings=settings)

    print("=== HardwareGPT Live Linux Host Verification ===")
    snapshot, records = runtime.inspection_service.inspect_domains(
        list(HardwareDomain),
        refresh=True,
    )
    for rec in records:
        dom = ", ".join(d.value for d in rec.domains)
        print(f"- Inspected [{dom}] in {rec.duration_ms:.2f} ms (succeeded={rec.succeeded})")

    print("\n=== Evidence Summary ===")
    for ev in snapshot.all_evidence():
        print(
            f"  {ev.field_name}: status={ev.availability.value}, "
            f"perm={ev.permission.value}, source={ev.source}, summary={ev.value_summary}"
        )

    print("\n=== Sample Grounded Q&A (Offline Mock Synthesizer) ===")
    for q in (
        "Which processor does my laptop have?",
        "How much RAM do I have?",
        "Can I upgrade my RAM?",
        "Is my SSD NVMe?",
        "What GPU do I have?",
    ):
        payload = runtime.conversation_service.ask(q, session_id="linux-verify")
        print(f"\nQ: {q}\nA: {payload.answer_text}")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
