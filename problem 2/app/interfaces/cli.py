"""Rich interactive CLI interface for HardwareGPT."""

from __future__ import annotations

import argparse
import sys
from collections.abc import Sequence

from rich.console import Console
from rich.panel import Panel
from rich.table import Table

from app.core.config import LLMProviderType
from app.core.errors import HardwareGPTError
from app.interfaces.runtime import AppRuntime, build_runtime
from app.schemas.agent import AnswerPayload


def render_answer(
    console: Console,
    payload: AnswerPayload,
    *,
    show_evidence: bool = False,
) -> None:
    """Render an AnswerPayload with Rich formatting, warnings, and optional evidence."""
    console.print(Panel(payload.answer_text, title="HardwareGPT", border_style="cyan"))

    if payload.permission_warnings:
        warning_text = "\n".join(f"- {w}" for w in payload.permission_warnings)
        console.print(
            Panel(warning_text, title="Permission / Access Notice", border_style="yellow")
        )

    if show_evidence and payload.evidence:
        table = Table(title="Inspection Evidence", show_lines=False)
        table.add_column("Field", style="bold")
        table.add_column("Source")
        table.add_column("Status")
        table.add_column("Confidence")
        table.add_column("Summary")

        for ev in payload.evidence:
            table.add_row(
                ev.field_name,
                ev.source,
                ev.availability.value,
                ev.confidence.value,
                ev.value_summary or (ev.notes or "N/A"),
            )
        console.print(table)


def _print_help(console: Console) -> None:
    help_text = (
        "/evidence  Toggle structured inspection evidence table\n"
        "/refresh   Clear cached hardware snapshots for this session\n"
        "/clear     Reset conversation history and cached snapshots\n"
        "/privacy   Show active LLM provider and privacy mode\n"
        "/help      Show available commands\n"
        "/exit      Quit HardwareGPT"
    )
    console.print(Panel(help_text, title="Commands", border_style="blue"))


def run_repl(
    runtime: AppRuntime,
    *,
    console: Console | None = None,
    session_id: str = "cli-default",
) -> int:
    """Run the interactive Rich CLI chat loop."""
    out = console or Console()
    show_evidence = False

    out.print(
        Panel(
            f"Provider: [bold]{runtime.provider.provider_name}[/bold] | "
            f"Privacy mode: [bold]{runtime.settings.privacy_mode}[/bold]\n"
            "Ask a hardware question or type [bold]/help[/bold] for commands.",
            title="HardwareGPT — Linux Hardware Q&A Assistant",
            border_style="green",
        )
    )

    while True:
        try:
            user_input = out.input("[bold cyan]You>[/bold cyan] ").strip()
        except (EOFError, KeyboardInterrupt):
            out.print("\nExiting HardwareGPT.")
            return 0

        if not user_input:
            continue

        cmd = user_input.lower()
        if cmd in {"/exit", "/quit", "exit", "quit"}:
            out.print("Goodbye.")
            return 0
        if cmd == "/help":
            _print_help(out)
            continue
        if cmd == "/evidence":
            show_evidence = not show_evidence
            state_label = "ON" if show_evidence else "OFF"
            out.print(f"[dim]Evidence display is now {state_label}.[/dim]")
            continue
        if cmd == "/refresh":
            runtime.conversation_service.invalidate_cache(session_id)
            out.print("[dim]Cleared cached hardware snapshots; next query will re-inspect.[/dim]")
            continue
        if cmd == "/clear":
            runtime.conversation_service.clear_session(session_id)
            out.print("[dim]Session history and cache cleared.[/dim]")
            continue
        if cmd == "/privacy":
            cloud_note = (
                "Cloud API (strict redaction active)"
                if runtime.provider.requires_cloud_privacy
                else "Local/Offline (no data leaves machine)"
            )
            out.print(
                f"[dim]Provider={runtime.provider.provider_name} | "
                f"Privacy={runtime.settings.privacy_mode} | {cloud_note}[/dim]"
            )
            continue

        try:
            payload = runtime.conversation_service.ask(user_input, session_id=session_id)
            render_answer(out, payload, show_evidence=show_evidence)
        except HardwareGPTError as exc:
            out.print(Panel(str(exc), title="Error", border_style="red"))


def build_arg_parser() -> argparse.ArgumentParser:
    """Create the CLI argument parser."""
    parser = argparse.ArgumentParser(
        prog="hardwaregpt",
        description="HardwareGPT — Safe AI Hardware Q&A Assistant for Linux",
    )
    parser.add_argument(
        "--ask",
        type=str,
        default=None,
        help="Ask a single hardware question and exit.",
    )
    parser.add_argument(
        "--provider",
        type=str,
        choices=["gemini", "ollama", "mock"],
        default=None,
        help="Override configured LLM provider.",
    )
    parser.add_argument(
        "--evidence",
        action="store_true",
        help="Include structured inspection evidence table with --ask output.",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        dest="as_json",
        help="Emit AnswerPayload as JSON in --ask mode.",
    )
    return parser


def main(
    argv: Sequence[str] | None = None,
    *,
    runtime: AppRuntime | None = None,
    console: Console | None = None,
) -> int:
    """CLI entrypoint supporting single-shot `--ask` and interactive REPL modes."""
    parser = build_arg_parser()
    args = parser.parse_args(list(argv) if argv is not None else None)
    out = console or Console()

    try:
        provider_override: LLMProviderType | None = args.provider
        active_runtime = runtime or build_runtime(provider_override=provider_override)
    except HardwareGPTError as exc:
        out.print(Panel(str(exc), title="Configuration Error", border_style="red"))
        return 2

    if args.ask:
        try:
            payload = active_runtime.conversation_service.ask(args.ask, session_id="cli-oneshot")
        except HardwareGPTError as exc:
            out.print(Panel(str(exc), title="Error", border_style="red"))
            return 1
        if args.as_json:
            sys.stdout.write(payload.model_dump_json(indent=2) + "\n")
        else:
            render_answer(out, payload, show_evidence=args.evidence)
        return 0

    return run_repl(active_runtime, console=out)
