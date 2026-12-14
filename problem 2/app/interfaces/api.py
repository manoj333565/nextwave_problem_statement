"""FastAPI local HTTP interface for HardwareGPT."""

from __future__ import annotations

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, Field

from app.core.errors import HardwareGPTError, SecurityViolationError
from app.interfaces.runtime import AppRuntime, build_runtime
from app.schemas.agent import AnswerPayload, HardwareSnapshot
from app.schemas.common import HardwareDomain


class ChatRequest(BaseModel):
    """Request payload for `/chat`."""

    question: str = Field(min_length=1, max_length=2000)
    session_id: str = Field(default="api-default", min_length=1, max_length=128)
    refresh: bool = False


class HealthResponse(BaseModel):
    """Health and provider status response."""

    status: str
    provider: str
    privacy_mode: str


def create_app(runtime: AppRuntime | None = None) -> FastAPI:
    """Create and configure the FastAPI application."""
    api = FastAPI(
        title="HardwareGPT Local API",
        version="0.1.0",
        description="Local-first Linux hardware inspection and Q&A API.",
    )

    def _get_runtime() -> AppRuntime:
        if runtime is not None:
            return runtime
        if not hasattr(api.state, "runtime"):
            api.state.runtime = build_runtime()
        rt: AppRuntime = api.state.runtime
        return rt

    @api.get("/health", response_model=HealthResponse)
    def health() -> HealthResponse:
        rt = _get_runtime()
        return HealthResponse(
            status="ok",
            provider=rt.provider.provider_name,
            privacy_mode=rt.settings.privacy_mode,
        )

    @api.post("/chat", response_model=AnswerPayload)
    def chat(request: ChatRequest) -> AnswerPayload:
        rt = _get_runtime()
        try:
            if request.refresh:
                rt.conversation_service.invalidate_cache(request.session_id)
            return rt.conversation_service.ask(request.question, session_id=request.session_id)
        except SecurityViolationError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except HardwareGPTError as exc:
            raise HTTPException(status_code=500, detail=str(exc)) from exc

    @api.get("/inspect/{domain}", response_model=HardwareSnapshot)
    def inspect_domain(domain: HardwareDomain, refresh: bool = False) -> HardwareSnapshot:
        rt = _get_runtime()
        try:
            snapshot, _ = rt.inspection_service.inspect_domains([domain], refresh=refresh)
            return snapshot
        except SecurityViolationError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except HardwareGPTError as exc:
            raise HTTPException(status_code=500, detail=str(exc)) from exc

    @api.post("/sessions/{session_id}/clear")
    def clear_session(session_id: str) -> dict[str, str]:
        rt = _get_runtime()
        rt.conversation_service.clear_session(session_id)
        return {"status": "cleared", "session_id": session_id}

    return api
