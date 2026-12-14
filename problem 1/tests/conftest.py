"""Shared test fixtures for Asama.ai unit and vertical-slice tests."""

from __future__ import annotations

import os
from collections.abc import AsyncIterator

import pytest
from cryptography.fernet import Fernet
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

# Ensure deterministic local test settings before importing app modules
os.environ.setdefault("ASAMA_ADMIN_TOKEN", "test-admin-token")
os.environ.setdefault("ASAMA_SECRET_ENCRYPTION_KEY", Fernet.generate_key().decode("ascii"))
os.environ.setdefault("ASAMA_API_KEY_PEPPER", "test-pepper")
os.environ.setdefault("ASAMA_EMBEDDING_PROVIDER", "deterministic")
os.environ.setdefault("ASAMA_LLM_PROVIDER", "deterministic")
os.environ.setdefault("ASAMA_ALLOW_INSECURE_HTTP_WEBHOOKS", "true")

from asama.db.models import Base


@pytest.fixture
async def sqlite_session_factory(tmp_path) -> AsyncIterator[async_sessionmaker[AsyncSession]]:
    """Provide an isolated SQLite async session factory with all Milestone 1 tables."""
    db_file = tmp_path / "test_asama.db"
    engine = create_async_engine(f"sqlite+aiosqlite:///{db_file}", echo=False)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(bind=engine, class_=AsyncSession, expire_on_commit=False)
    try:
        yield factory
    finally:
        await engine.dispose()
