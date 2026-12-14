"""Cross-dialect SQLAlchemy column types (native PostgreSQL/pgvector with SQLite test support)."""

from __future__ import annotations

import json
import uuid
from typing import Any

from pgvector.sqlalchemy import Vector
from sqlalchemy import JSON, String, Text
from sqlalchemy.dialects import postgresql
from sqlalchemy.types import TypeDecorator


class EmbeddingVector(TypeDecorator[list[float]]):
    """Stores embedding vectors using pgvector on PostgreSQL and JSON text on SQLite."""

    impl = Text
    cache_ok = True

    def __init__(self, dim: int = 1536) -> None:
        super().__init__()
        self.dim = dim

    def load_dialect_impl(self, dialect: Any) -> Any:
        if dialect.name == "postgresql":
            return dialect.type_descriptor(Vector(self.dim))
        return dialect.type_descriptor(Text())

    def process_bind_param(self, value: list[float] | None, dialect: Any) -> Any:
        if value is None:
            return None
        if dialect.name == "postgresql":
            return value
        return json.dumps(value)

    def process_result_value(self, value: Any, dialect: Any) -> list[float] | None:
        if value is None:
            return None
        if isinstance(value, str):
            return [float(x) for x in json.loads(value)]
        return [float(x) for x in value]


class StringArray(TypeDecorator[list[str]]):
    """Stores string lists as PostgreSQL TEXT[] and SQLite JSON."""

    impl = JSON
    cache_ok = True

    def load_dialect_impl(self, dialect: Any) -> Any:
        if dialect.name == "postgresql":
            return dialect.type_descriptor(postgresql.ARRAY(String()))
        return dialect.type_descriptor(JSON())

    def process_bind_param(self, value: list[str] | None, dialect: Any) -> list[str]:
        return list(value or [])

    def process_result_value(self, value: Any, dialect: Any) -> list[str]:
        return list(value or [])


class UUIDArray(TypeDecorator[list[uuid.UUID]]):
    """Stores UUID lists as PostgreSQL UUID[] and SQLite JSON."""

    impl = JSON
    cache_ok = True

    def load_dialect_impl(self, dialect: Any) -> Any:
        if dialect.name == "postgresql":
            return dialect.type_descriptor(postgresql.ARRAY(postgresql.UUID(as_uuid=True)))
        return dialect.type_descriptor(JSON())

    def process_bind_param(self, value: list[uuid.UUID] | None, dialect: Any) -> list[Any]:
        if not value:
            return []
        if dialect.name == "postgresql":
            return [v if isinstance(v, uuid.UUID) else uuid.UUID(str(v)) for v in value]
        return [str(v) for v in value]

    def process_result_value(self, value: Any, dialect: Any) -> list[uuid.UUID]:
        if not value:
            return []
        return [v if isinstance(v, uuid.UUID) else uuid.UUID(str(v)) for v in value]


class JSONDict(TypeDecorator[dict[str, Any]]):
    """Stores JSON objects as PostgreSQL JSONB and SQLite JSON."""

    impl = JSON
    cache_ok = True

    def load_dialect_impl(self, dialect: Any) -> Any:
        if dialect.name == "postgresql":
            return dialect.type_descriptor(postgresql.JSONB())
        return dialect.type_descriptor(JSON())

    def process_bind_param(self, value: dict[str, Any] | None, dialect: Any) -> dict[str, Any]:
        return dict(value or {})

    def process_result_value(self, value: Any, dialect: Any) -> dict[str, Any]:
        return dict(value or {})
