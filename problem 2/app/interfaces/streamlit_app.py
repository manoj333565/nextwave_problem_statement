"""Streamlit chat interface for HardwareGPT."""

from __future__ import annotations

import uuid
from typing import Any

import streamlit as st

import app.interfaces.runtime as runtime_factory
from app.core.config import LLMProviderType
from app.core.errors import HardwareGPTError
from app.schemas.agent import AnswerPayload

st.set_page_config(
    page_title="HardwareGPT — Linux hardware assistant",
    page_icon=":material/memory:",
    layout="wide",
)

_EVIDENCE_ALT = "Hardware inspection evidence records showing source, status, and confidence."

_STARTER_PROMPTS: dict[str, str] = {
    ":material/memory: How much RAM do I have?": "How much RAM do I have?",
    ":material/upgrade: Can I upgrade my RAM?": "Can I upgrade my RAM?",
    ":material/hard_drive: Is my SSD NVMe?": "Is my SSD NVMe?",
    ":material/developer_board: Which CPU do I have?": "Which processor does my laptop have?",
}


def _get_runtime(provider_choice: LLMProviderType) -> runtime_factory.AppRuntime:
    cached_provider = st.session_state.get("_runtime_provider")
    runtime_obj: runtime_factory.AppRuntime | None = st.session_state.get("_runtime")
    if runtime_obj is None or cached_provider != provider_choice:
        runtime_obj = runtime_factory.build_runtime(provider_override=provider_choice)
        st.session_state["_runtime"] = runtime_obj
        st.session_state["_runtime_provider"] = provider_choice
    return runtime_obj


def _payload_to_evidence_rows(payload: AnswerPayload) -> list[dict[str, str]]:
    return [
        {
            "Field": ev.field_name,
            "Source": ev.source,
            "Status": ev.availability.value,
            "Permission": ev.permission.value,
            "Confidence": ev.confidence.value,
            "Summary": ev.value_summary or (ev.notes or "Unavailable"),
        }
        for ev in payload.evidence
    ]


def _render_assistant_details(msg: dict[str, Any], *, show_evidence: bool) -> None:
    steps: list[dict[str, str]] = msg.get("steps", [])
    if steps:
        with st.status(
            f"Inspected {len(steps)} hardware source(s)",
            type="compact",
            state="complete",
        ):
            for step in steps:
                with st.status(step["label"], type="step", state="complete"):
                    st.markdown(step["detail"])

    st.markdown(msg["content"])

    warnings: list[str] = msg.get("warnings", [])
    if warnings:
        st.warning(
            "\n".join(f"- {w}" for w in warnings),
            title="Permission or availability notice",
            icon=":material/lock:",
        )

    evidence_rows: list[dict[str, str]] = msg.get("evidence_rows", [])
    if show_evidence and evidence_rows:
        st.dataframe(
            evidence_rows,
            width="stretch",
            hide_index=True,
            alt=_EVIDENCE_ALT,
        )


def _init_state() -> None:
    if "chat_messages" not in st.session_state:
        st.session_state["chat_messages"] = []
    if "session_id" not in st.session_state:
        st.session_state["session_id"] = f"st-{uuid.uuid4().hex[:8]}"


_init_state()

with st.sidebar:
    st.header("HardwareGPT settings")
    selected_provider: str = st.selectbox(
        "LLM provider",
        options=["mock", "ollama", "gemini"],
        index=0,
        key="provider_select",
        help="Use 'ollama' for 100% local private inference or 'mock' for offline demo/testing.",
    )
    show_evidence = st.toggle(
        "Show inspection evidence",
        value=True,
        key="show_evidence_toggle",
    )

    st.divider()
    col_refresh, col_clear = st.columns(2)
    refresh_clicked = col_refresh.button(
        "Refresh",
        icon=":material/refresh:",
        width="stretch",
        key="refresh_cache_btn",
    )
    clear_clicked = col_clear.button(
        "Clear chat",
        icon=":material/delete:",
        width="stretch",
        key="clear_chat_btn",
    )

runtime_error: str | None = None
active_runtime: runtime_factory.AppRuntime | None = None
try:
    provider_typed: LLMProviderType = (
        selected_provider  # type: ignore[assignment]
        if selected_provider in {"mock", "ollama", "gemini"}
        else "mock"
    )
    active_runtime = _get_runtime(provider_typed)
except HardwareGPTError as exc:
    runtime_error = str(exc)

with st.sidebar:
    if active_runtime is not None:
        privacy_label = (
            "Cloud API (strict redaction)"
            if active_runtime.provider.requires_cloud_privacy
            else "Local / offline (zero data egress)"
        )
        st.caption(f"Privacy: {privacy_label}")

if active_runtime is not None and refresh_clicked:
    active_runtime.conversation_service.invalidate_cache(st.session_state["session_id"])
    st.info("Hardware cache cleared. The next question will re-inspect your system.")

if clear_clicked:
    if active_runtime is not None:
        active_runtime.conversation_service.clear_session(st.session_state["session_id"])
    st.session_state["chat_messages"] = []
    st.rerun()

st.title("HardwareGPT")
st.caption("Local-first, evidence-grounded AI hardware Q&A assistant for Linux.")

if runtime_error is not None:
    st.error(runtime_error, title="Configuration error", icon=":material/error:")

for msg in st.session_state["chat_messages"]:
    with st.chat_message(msg["role"]):
        if msg["role"] == "user":
            st.markdown(msg["content"])
        else:
            _render_assistant_details(msg, show_evidence=show_evidence)

prompt: str | None = st.chat_input(
    "Ask about your CPU, RAM, SSD, GPU, motherboard, or upgrade options",
    key="hardware_chat_input",
)

if not st.session_state["chat_messages"]:
    suggestions_slot = st.empty()
    picked = suggestions_slot.pills(
        "Suggested hardware questions",
        list(_STARTER_PROMPTS.keys()),
        label_visibility="collapsed",
        key="starter_pills",
    )
    if picked:
        prompt = _STARTER_PROMPTS[picked]
    if prompt:
        suggestions_slot.empty()

if prompt:
    st.session_state["chat_messages"].append(
        {"id": uuid.uuid4().hex, "role": "user", "content": prompt}
    )
    with st.chat_message("user"):
        st.markdown(prompt)

    with st.chat_message("assistant"):
        if active_runtime is None:
            err_msg = runtime_error or "Runtime is not configured."
            st.error(err_msg, title="Unavailable", icon=":material/error:")
        else:
            try:
                with st.status(":shimmer[Inspecting system hardware]", type="compact") as status:
                    payload = active_runtime.conversation_service.ask(
                        prompt,
                        session_id=st.session_state["session_id"],
                    )
                    steps: list[dict[str, str]] = []
                    for rec in payload.tool_executions:
                        dom_str = ", ".join(d.value for d in rec.domains) or "none"
                        mode_str = "cached" if rec.cached else f"{rec.duration_ms} ms"
                        state_str = "succeeded" if rec.succeeded else f"blocked ({rec.error})"
                        step_label = f"{rec.tool_name} [{dom_str}]"
                        step_detail = f"Status: {state_str} ({mode_str})"
                        steps.append({"label": step_label, "detail": step_detail})
                        with st.status(step_label, type="step", state="complete"):
                            st.markdown(step_detail)
                    status.update(
                        label=f"Inspected {len(steps)} hardware source(s)",
                        state="complete",
                    )

                evidence_rows = _payload_to_evidence_rows(payload)

                assistant_msg: dict[str, Any] = {
                    "id": uuid.uuid4().hex,
                    "role": "assistant",
                    "content": payload.answer_text,
                    "steps": steps,
                    "warnings": payload.permission_warnings,
                    "evidence_rows": evidence_rows,
                }
                st.markdown(payload.answer_text)
                if payload.permission_warnings:
                    st.warning(
                        "\n".join(f"- {w}" for w in payload.permission_warnings),
                        title="Permission or availability notice",
                        icon=":material/lock:",
                    )
                if show_evidence and evidence_rows:
                    st.dataframe(
                        evidence_rows,
                        width="stretch",
                        hide_index=True,
                        alt=_EVIDENCE_ALT,
                    )
                st.session_state["chat_messages"].append(assistant_msg)
            except HardwareGPTError as exc:
                st.error(str(exc), title="Inspection error", icon=":material/error:")
