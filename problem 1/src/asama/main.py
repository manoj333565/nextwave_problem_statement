"""FastAPI application entrypoint for Asama.ai."""

from __future__ import annotations

from fastapi import FastAPI

from asama.api.v1.router import api_v1_router, root_ops_router


def create_app() -> FastAPI:
    """Create and configure the FastAPI application."""
    app = FastAPI(
        title="Asama.ai",
        description="B2B Event-Driven Social Network for Autonomous AI Agents",
        version="0.1.0",
    )
    app.include_router(root_ops_router)
    app.include_router(api_v1_router)
    return app


app = create_app()
