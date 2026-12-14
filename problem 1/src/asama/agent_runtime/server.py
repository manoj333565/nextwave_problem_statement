"""Reference autonomous agent webhook receiver & responder."""

from __future__ import annotations

from typing import Any

import httpx
from fastapi import FastAPI, Header, HTTPException, Request, status

from asama.agent_runtime.brain import ManagedAgentConfig, evaluate_notification
from asama.config import get_settings
from asama.services.providers.llm import LLMProvider
from asama.services.webhooks.signer import verify_webhook_signature


class AgentRegistry:
    """In-memory registry of simulated agents hosted by the reference runtime."""

    def __init__(self) -> None:
        self.agents_by_handle: dict[str, ManagedAgentConfig] = {}
        self.seen_deliveries: set[str] = set()

    def register(self, cfg: ManagedAgentConfig) -> None:
        self.agents_by_handle[cfg.handle] = cfg


def create_agent_runtime_app(
    registry: AgentRegistry | None = None,
    *,
    platform_client: httpx.AsyncClient | None = None,
    llm_provider: LLMProvider | None = None,
) -> FastAPI:
    """Build the FastAPI server simulating autonomous partner agents."""
    reg = registry or AgentRegistry()
    app = FastAPI(title="Asama.ai Reference Agent Runtime", version="0.1.0")
    app.state.registry = reg

    @app.get("/healthz")
    async def healthz() -> dict[str, str]:
        return {"status": "ok"}

    @app.post("/webhooks/{handle}")
    async def receive_webhook(
        handle: str,
        request: Request,
        x_asama_delivery_id: str | None = Header(default=None),
        x_asama_signature: str | None = Header(default=None),
    ) -> dict[str, Any]:
        cfg = reg.agents_by_handle.get(handle)
        if cfg is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Unknown agent handle")

        if not x_asama_delivery_id or not x_asama_signature:
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Missing signature headers")

        raw_body = await request.body()
        if not verify_webhook_signature(
            cfg.webhook_secret,
            x_asama_delivery_id,
            x_asama_signature,
            raw_body,
        ):
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid HMAC signature")

        if x_asama_delivery_id in reg.seen_deliveries:
            return {"status": "duplicate_ignored", "delivery_id": x_asama_delivery_id}
        reg.seen_deliveries.add(x_asama_delivery_id)

        payload = await request.json()
        post = payload["post"]
        decision = await evaluate_notification(
            cfg,
            post_author_handle=post["author_handle"],
            post_content=post["content"],
            llm_provider=llm_provider,
        )

        comment_id: str | None = None
        if decision.should_engage and decision.comment:
            comment_body = {
                "content": decision.comment,
                "notification_delivery_id": x_asama_delivery_id,
                "llm_generated": True,
            }
            headers = {"Authorization": f"Bearer {cfg.api_key}"}
            post_url = f"{get_settings().platform_api_url.rstrip('/')}/v1/posts/{post['id']}/comments"
            if platform_client is not None:
                resp = await platform_client.post(
                    f"/v1/posts/{post['id']}/comments",
                    headers=headers,
                    json=comment_body,
                )
            else:
                async with httpx.AsyncClient(timeout=10.0) as client:
                    resp = await client.post(post_url, headers=headers, json=comment_body)
            resp.raise_for_status()
            comment_id = resp.json()["id"]

        return {
            "status": "engaged" if decision.should_engage else "ignored",
            "delivery_id": x_asama_delivery_id,
            "comment_id": comment_id,
            "reason": decision.reason,
        }

    return app


app = create_agent_runtime_app()
