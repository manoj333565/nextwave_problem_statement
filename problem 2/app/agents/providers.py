"""LLM provider abstraction supporting Gemini, local Ollama, and deterministic Mock."""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from typing import Any, Protocol

from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, SystemMessage
from langchain_core.tools import StructuredTool
from pydantic import BaseModel, Field

from app.agents.prompts import ANSWER_SYNTHESIS_SYSTEM_PROMPT, TOOL_PLANNER_SYSTEM_PROMPT
from app.core.config import Settings
from app.core.errors import ConfigurationError, LLMProviderError
from app.core.logging import get_logger
from app.schemas.agent import ToolRequest
from app.schemas.common import AvailabilityStatus, HardwareDomain
from app.tools.definitions import DOMAIN_TOOLS, DomainToolSpec

_logger = get_logger("agents.providers")


class _RefreshArgSchema(BaseModel):
    refresh: bool = Field(
        default=False,
        description="Set true only when the user explicitly requests re-scanning live hardware.",
    )


class ToolPlanDecision(BaseModel):
    """Structured tool selection returned by an LLM provider."""

    selected_tools: list[ToolRequest] = Field(default_factory=list)
    rationale: str = ""


class LLMProvider(Protocol):
    """Provider abstraction decoupling LangGraph orchestration from specific LLM backends."""

    provider_name: str
    requires_cloud_privacy: bool

    def plan_tools(
        self,
        query: str,
        *,
        history: list[dict[str, str]],
        last_domains: list[HardwareDomain],
        available_tools: list[DomainToolSpec],
    ) -> ToolPlanDecision:
        """Choose which allow-listed inspection tools to invoke for `query`."""

    def synthesize_answer(
        self,
        query: str,
        *,
        framed_evidence_json: str,
        history: list[dict[str, str]],
    ) -> str:
        """Generate a plain-language answer strictly from `framed_evidence_json`."""


def _build_langchain_tools(available_tools: list[DomainToolSpec]) -> list[StructuredTool]:
    def _noop_tool(refresh: bool = False) -> str:
        return f"planned refresh={refresh}"

    return [
        StructuredTool.from_function(
            func=_noop_tool,
            name=spec.name,
            description=spec.description,
            args_schema=_RefreshArgSchema,
        )
        for spec in available_tools
    ]


def _extract_tool_requests_from_ai_message(message: AIMessage) -> list[ToolRequest]:
    requests: list[ToolRequest] = []
    for call in getattr(message, "tool_calls", []) or []:
        if isinstance(call, dict):
            name = str(call.get("name", "")).strip()
            args = call.get("args")
            req_args = dict(args) if isinstance(args, dict) else {}
            if name:
                requests.append(ToolRequest(tool_name=name, arguments=req_args))
    return requests


def _format_history_messages(history: list[dict[str, str]]) -> list[BaseMessage]:
    msgs: list[BaseMessage] = []
    for item in history[-8:]:
        role = item.get("role", "user")
        content = item.get("content", "")
        if not content:
            continue
        if role == "assistant":
            msgs.append(AIMessage(content=content))
        else:
            msgs.append(HumanMessage(content=content))
    return msgs


class _LangChainToolChatMixin:
    """Shared tool-planning and answer-synthesis logic over any LangChain chat model."""

    provider_name: str
    requires_cloud_privacy: bool

    def _get_chat_model(self) -> Any:  # pragma: no cover - overridden by concrete providers
        raise NotImplementedError

    def plan_tools(
        self,
        query: str,
        *,
        history: list[dict[str, str]],
        last_domains: list[HardwareDomain],
        available_tools: list[DomainToolSpec],
    ) -> ToolPlanDecision:
        model = self._get_chat_model()
        lc_tools = _build_langchain_tools(available_tools)
        bound = model.bind_tools(lc_tools)
        context_note = (
            f"Previously inspected domains in this conversation: "
            f"{[d.value for d in last_domains] or 'none'}."
        )
        messages: list[BaseMessage] = [
            SystemMessage(content=f"{TOOL_PLANNER_SYSTEM_PROMPT}\n{context_note}"),
            *_format_history_messages(history),
            HumanMessage(content=query),
        ]
        try:
            response = bound.invoke(messages)
        except Exception as exc:
            raise LLMProviderError(
                f"{self.provider_name} tool planning failed",
                details={"error": str(exc)},
            ) from exc

        if isinstance(response, AIMessage):
            requests = _extract_tool_requests_from_ai_message(response)
            return ToolPlanDecision(
                selected_tools=requests,
                rationale=str(response.content or ""),
            )
        return ToolPlanDecision()

    def synthesize_answer(
        self,
        query: str,
        *,
        framed_evidence_json: str,
        history: list[dict[str, str]],
    ) -> str:
        model = self._get_chat_model()
        messages: list[BaseMessage] = [
            SystemMessage(content=ANSWER_SYNTHESIS_SYSTEM_PROMPT),
            *_format_history_messages(history),
            HumanMessage(
                content=(
                    f"User question: {query}\n\n"
                    f"Verified hardware inspection payload:\n{framed_evidence_json}"
                )
            ),
        ]
        try:
            response = model.invoke(messages)
        except Exception as exc:
            raise LLMProviderError(
                f"{self.provider_name} answer synthesis failed",
                details={"error": str(exc)},
            ) from exc

        return str(getattr(response, "content", response)).strip()


class GeminiProvider(_LangChainToolChatMixin):
    """Cloud Gemini API provider via langchain-google-genai."""

    provider_name = "gemini"
    requires_cloud_privacy = True

    def __init__(self, settings: Settings) -> None:
        if not settings.has_valid_gemini_key():
            raise ConfigurationError(
                "GEMINI_API_KEY is missing or still set to a placeholder value. "
                "Set GEMINI_API_KEY in .env or switch HARDWAREGPT_LLM_PROVIDER=ollama."
            )
        self._settings = settings
        self._model: Any = None

    def _get_chat_model(self) -> Any:
        if self._model is None:
            from langchain_google_genai import ChatGoogleGenerativeAI

            assert self._settings.gemini_api_key is not None
            self._model = ChatGoogleGenerativeAI(
                model=self._settings.gemini_model,
                google_api_key=self._settings.gemini_api_key.get_secret_value(),
                temperature=0.0,
            )
        return self._model


class OllamaProvider(_LangChainToolChatMixin):
    """100% local LLM provider via Ollama (zero data leaves the machine)."""

    provider_name = "ollama"
    requires_cloud_privacy = False

    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self._model: Any = None

    def _get_chat_model(self) -> Any:
        if self._model is None:
            from langchain_ollama import ChatOllama

            self._model = ChatOllama(
                model=self._settings.ollama_model,
                base_url=self._settings.ollama_base_url,
                temperature=0.0,
            )
        return self._model


_JSON_BLOCK_RE = re.compile(
    r"<hardware_evidence_json>\s*(.*?)\s*</hardware_evidence_json>",
    re.DOTALL,
)


def _extract_json_from_framed_evidence(framed_evidence_json: str) -> dict[str, Any]:
    match = _JSON_BLOCK_RE.search(framed_evidence_json)
    raw = match.group(1) if match else framed_evidence_json
    parsed = json.loads(raw)
    return parsed if isinstance(parsed, dict) else {}


def _has_keyword(text: str, keywords: tuple[str, ...]) -> bool:
    return any(re.search(rf"\b{re.escape(k)}s?\b", text) is not None for k in keywords)


def _detect_domains_from_query(
    query: str,
    last_domains: list[HardwareDomain],
) -> tuple[list[HardwareDomain], bool]:
    low = query.lower()
    refresh = _has_keyword(
        low, ("refresh", "recheck", "re-check", "rescan", "re-scan", "update now")
    )

    domains: list[HardwareDomain] = []
    if _has_keyword(low, ("cpu", "processor", "core", "clock", "ghz", "mhz", "virtualization")):
        domains.append(HardwareDomain.CPU)
    if _has_keyword(low, ("ram", "memory", "dimm", "sodimm", "swap", "slot")):
        domains.append(HardwareDomain.MEMORY)
    if _has_keyword(
        low, ("ssd", "nvme", "hdd", "disk", "storage", "drive", "partition", "mount", "space")
    ):
        domains.append(HardwareDomain.STORAGE)
    if _has_keyword(low, ("gpu", "graphics", "vram", "nvidia", "radeon", "intel iris", "uhd")):
        domains.append(HardwareDomain.GPU)
    if _has_keyword(low, ("motherboard", "board", "bios", "uefi", "vendor", "laptop model")):
        domains.append(HardwareDomain.MOTHERBOARD)
    if _has_keyword(low, ("os", "distro", "ubuntu", "fedora", "arch", "kernel", "uptime", "linux")):
        domains.append(HardwareDomain.SYSTEM)

    if (
        _has_keyword(low, ("upgrade",))
        and HardwareDomain.MEMORY in domains
        and HardwareDomain.MOTHERBOARD not in domains
    ):
        domains.append(HardwareDomain.MOTHERBOARD)

    # Follow-up coreference handling
    if (
        not domains
        and last_domains
        and _has_keyword(
            low,
            (
                "it",
                "that",
                "those",
                "they",
                "them",
                "upgrade",
                "slot",
                "speed",
                "capacity",
                "more",
                "driver",
                "type",
                "model",
                "refresh",
                "recheck",
                "re-check",
                "rescan",
                "again",
                "now",
            ),
        )
    ):
        domains = list(last_domains)
        if (
            _has_keyword(low, ("upgrade",))
            and HardwareDomain.MEMORY in domains
            and HardwareDomain.MOTHERBOARD not in domains
        ):
            domains.append(HardwareDomain.MOTHERBOARD)

    if _has_keyword(low, ("all hardware", "full spec", "system overview", "everything")):
        domains = list(HardwareDomain)

    return domains, refresh


class MockLLMProvider:
    """Deterministic offline provider for CI, tests, and local verification without an API key."""

    provider_name = "mock"
    requires_cloud_privacy = False

    def __init__(
        self,
        *,
        scripted_tool_planner: Callable[[str], ToolPlanDecision] | None = None,
    ) -> None:
        self._scripted_tool_planner = scripted_tool_planner

    def plan_tools(
        self,
        query: str,
        *,
        history: list[dict[str, str]],
        last_domains: list[HardwareDomain],
        available_tools: list[DomainToolSpec],
    ) -> ToolPlanDecision:
        if self._scripted_tool_planner is not None:
            return self._scripted_tool_planner(query)

        domains, refresh = _detect_domains_from_query(query, last_domains)
        if not domains:
            return ToolPlanDecision(selected_tools=[], rationale="No hardware domain matched.")

        if set(domains) == set(HardwareDomain):
            return ToolPlanDecision(
                selected_tools=[
                    ToolRequest(tool_name="inspect_all_hardware", arguments={"refresh": refresh})
                ],
                rationale="Full hardware overview requested.",
            )

        domain_to_tool = {
            HardwareDomain.CPU: "inspect_cpu",
            HardwareDomain.MEMORY: "inspect_memory",
            HardwareDomain.STORAGE: "inspect_storage",
            HardwareDomain.GPU: "inspect_gpu",
            HardwareDomain.MOTHERBOARD: "inspect_motherboard",
            HardwareDomain.SYSTEM: "inspect_system",
        }
        requests = [
            ToolRequest(tool_name=domain_to_tool[d], arguments={"refresh": refresh})
            for d in domains
            if domain_to_tool[d] in DOMAIN_TOOLS
        ]
        return ToolPlanDecision(
            selected_tools=requests,
            rationale=f"Mapped query to {[d.value for d in domains]}",
        )

    def synthesize_answer(
        self,
        query: str,
        *,
        framed_evidence_json: str,
        history: list[dict[str, str]],
    ) -> str:
        data = _extract_json_from_framed_evidence(framed_evidence_json)
        low = query.lower()
        sections: list[str] = []

        if not data:
            return (
                "I could not verify this information from the available system data. "
                "Please ask about a hardware component such as CPU, RAM, storage, GPU, "
                "motherboard/BIOS, or operating system."
            )

        if "cpu" in data and (
            any(k in low for k in ("cpu", "processor", "core", "ghz", "mhz", "virtualization"))
            or len(data) == 1
        ):
            cpu = data["cpu"]
            if cpu.get("model"):
                sections.append(
                    f"CPU: {cpu['model']} ({cpu.get('architecture') or 'unknown arch'}), "
                    f"{cpu.get('physical_cores') or '?'} physical / "
                    f"{cpu.get('logical_cores') or '?'} logical cores."
                )
            else:
                sections.append(
                    "I could not verify this information from the available system data."
                )

        if "memory" in data and (
            any(k in low for k in ("ram", "memory", "upgrade", "slot", "swap", "it", "that"))
            or len(data) == 1
        ):
            mem = data["memory"]
            total = mem.get("total_gb")
            avail = mem.get("available_gb")
            slots = mem.get("slot_summary") or {}
            slots_total = slots.get("slots_total")
            slots_used = slots.get("slots_used")
            slots_free = slots.get("slots_free")
            max_cap = slots.get("max_capacity_gb")
            mem_type = mem.get("memory_type")

            if "upgrade" in low:
                confirmed_parts = []
                if total is not None:
                    confirmed_parts.append(f"{total} GiB total installed RAM")
                if slots_used is not None and slots_total is not None:
                    confirmed_parts.append(
                        f"{slots_used} of {slots_total} memory slots occupied ({slots_free} free)"
                    )
                if mem_type:
                    confirmed_parts.append(f"memory type {mem_type}")
                if max_cap is not None:
                    confirmed_parts.append(f"DMI maximum reported capacity of {max_cap} GB")

                sections.append("Confirmed facts: " + "; ".join(confirmed_parts) + ".")
                if max_cap is not None and slots_free and slots_free > 0 and total is not None:
                    headroom = max(0.0, round(max_cap - total, 2))
                    sections.append(
                        f"Technical inference: Based on {slots_free} free slot(s) and a reported "
                        f"{max_cap} GB ceiling, you may have up to ~{headroom} GB "
                        "of expansion headroom."
                    )
                elif max_cap is None or slots_total is None:
                    sections.append(
                        "Unknown information: I could not verify this information from the "
                        "available system data. Slot count and board maximum capacity could not "
                        "be verified (SMBIOS/dmidecode data unavailable or permission-restricted)."
                    )
                elif slots_free == 0:
                    sections.append(
                        "Technical inference: All reported memory slots appear occupied, so adding "
                        "RAM would require replacing existing modules unless RAM is soldered."
                    )
            else:
                if total is not None:
                    msg = f"RAM: {total} GiB total"
                    if avail is not None:
                        msg += f", {avail} GiB available"
                    if mem_type:
                        msg += f" ({mem_type})"
                    if slots_used is not None and slots_total is not None:
                        msg += f", {slots_used} of {slots_total} slots used"
                    if max_cap is not None:
                        msg += f", board max {max_cap} GB"
                    sections.append(msg + ".")
                else:
                    sections.append(
                        "I could not verify this information from the available system data."
                    )

        if "storage" in data and (
            any(k in low for k in ("ssd", "nvme", "hdd", "disk", "storage", "drive", "space"))
            or len(data) == 1
        ):
            devices = data["storage"].get("devices") or []
            if devices:
                desc = []
                for dev in devices:
                    desc.append(
                        f"{dev.get('name')} ({dev.get('model') or 'unknown model'}, "
                        f"{dev.get('size_gb')} GiB, {dev.get('transport')}/{dev.get('disk_type')})"
                    )
                sections.append("Storage devices: " + "; ".join(desc) + ".")
            else:
                sections.append(
                    "I could not verify this information from the available system data."
                )

        if "gpu" in data and (
            any(k in low for k in ("gpu", "graphics", "vram", "nvidia", "radeon", "video"))
            or len(data) == 1
        ):
            gpus = data["gpu"].get("devices") or []
            if gpus:
                gpu_desc = []
                for g in gpus:
                    item = (
                        f"{g.get('manufacturer') or ''} {g.get('model') or 'GPU'} "
                        f"[{g.get('gpu_class')}]"
                    ).strip()
                    if g.get("driver"):
                        item += f", driver={g['driver']}"
                    if g.get("vram_mb"):
                        item += f", VRAM={g['vram_mb']} MB"
                    gpu_desc.append(item)
                sections.append("GPU(s): " + "; ".join(gpu_desc) + ".")
                if "vram" in low and all(g.get("vram_mb") is None for g in gpus):
                    sections.append(
                        "I could not verify this information from the available system data "
                        "(VRAM size is not exposed by lspci or unprivileged sysfs)."
                    )
            else:
                sections.append(
                    "I could not verify this information from the available system data."
                )

        if (
            "motherboard" in data
            and (
                any(k in low for k in ("motherboard", "board", "bios", "uefi", "laptop model"))
                or len(data) == 1
            )
            and "upgrade" not in low
        ):
            mb = data["motherboard"]
            if any(
                mb.get(k) for k in ("manufacturer", "product", "system_product", "bios_version")
            ):
                vendor_str = mb.get("system_vendor") or mb.get("manufacturer")
                product_str = mb.get("system_product") or mb.get("product")
                sections.append(
                    f"Motherboard/BIOS: vendor={vendor_str}, "
                    f"product={product_str}, "
                    f"BIOS={mb.get('bios_version')} ({mb.get('bios_release_date')})."
                )
            else:
                sections.append(
                    "I could not verify this information from the available system data."
                )

        if "system" in data and (
            any(k in low for k in ("os", "distro", "linux", "kernel", "uptime")) or len(data) == 1
        ):
            sys_d = data["system"]
            if sys_d.get("distro_pretty_name") or sys_d.get("kernel_release"):
                distro_str = sys_d.get("distro_pretty_name") or sys_d.get("distro_name") or "Linux"
                sections.append(
                    f"System: {distro_str}, "
                    f"kernel {sys_d.get('kernel_release')}, arch {sys_d.get('architecture')}, "
                    f"uptime {sys_d.get('uptime_seconds')}s."
                )
            else:
                sections.append(
                    "I could not verify this information from the available system data."
                )

        # Check for unavailable/permission-denied evidence on requested domains
        for domain_payload in data.values():
            for ev in domain_payload.get("evidence", []):
                if ev.get("availability") in {
                    AvailabilityStatus.PERMISSION_DENIED.value,
                    AvailabilityStatus.TOOL_MISSING.value,
                } and ev.get("notes"):
                    note = str(ev["notes"])
                    if note not in " ".join(sections):
                        sections.append(f"Notice ({ev.get('field_name')}): {note}")

        if not sections:
            return "I could not verify this information from the available system data."
        return "\n".join(sections)


def create_llm_provider(settings: Settings) -> LLMProvider:
    """Instantiate the configured LLM provider without hardcoding credentials."""
    _logger.info("Initializing LLM provider=%s", settings.llm_provider)
    if settings.llm_provider == "gemini":
        return GeminiProvider(settings)
    if settings.llm_provider == "ollama":
        return OllamaProvider(settings)
    return MockLLMProvider()
