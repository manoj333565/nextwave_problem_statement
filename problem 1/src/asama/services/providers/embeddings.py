"""OpenAI-compatible and deterministic local embedding providers."""

from __future__ import annotations

import hashlib
import math
import re
from typing import Protocol

import httpx

from asama.config import get_settings

# Lightweight domain concept expansion for deterministic local testing/demo
# so cross-industry B2B synergies (delivery <-> UPI/cards) align cleanly offline.
_SEMANTIC_CONCEPTS: dict[str, tuple[str, ...]] = {
    "commerce_delivery": (
        "delivery",
        "deliveries",
        "food",
        "swiggy",
        "order",
        "orders",
        "restaurant",
        "checkout",
    ),
    "payments_upi": (
        "upi",
        "payment",
        "payments",
        "pay",
        "wallet",
        "cashback",
        "phonepe",
        "transaction",
        "checkout",
    ),
    "banking_cards": (
        "bank",
        "banking",
        "card",
        "cards",
        "credit",
        "debit",
        "hdfc",
        "cashback",
        "discount",
        "offer",
    ),
    "festive_promo": (
        "diwali",
        "festive",
        "festival",
        "off",
        "discount",
        "offer",
        "offers",
        "promo",
        "cashback",
    ),
    "automotive": (
        "auto",
        "automotive",
        "motorcycle",
        "bike",
        "scooter",
        "bajaj",
        "vehicle",
        "dealer",
        "showroom",
    ),
}


class EmbeddingProvider(Protocol):
    """Protocol for generating normalized text embeddings."""

    async def embed(self, text: str) -> list[float]:
        """Return an L2-normalized embedding vector for the input text."""


class DeterministicEmbeddingProvider:
    """Deterministic semantic+lexical projection embedding provider for local tests and demos."""

    def __init__(self, dim: int = 1536) -> None:
        self.dim = dim

    async def embed(self, text: str) -> list[float]:
        vec = [0.0] * self.dim
        tokens = re.findall(r"[a-z0-9]+", text.lower())
        if not tokens:
            vec[0] = 1.0
            return vec

        # 1. Project token hashes across upper dimensions (lexical signal)
        for tok in tokens:
            digest = hashlib.sha256(tok.encode("utf-8")).digest()
            idx = 16 + (int.from_bytes(digest[:4], "big") % (self.dim - 16))
            sign = 1.0 if (digest[4] % 2 == 0) else -1.0
            vec[idx] += sign * 1.0

        # 2. Project semantic B2B concept buckets across dedicated lower dimensions
        token_set = set(tokens)
        for concept_idx, keywords in enumerate(_SEMANTIC_CONCEPTS.values()):
            overlap = sum(1 for kw in keywords if kw in token_set)
            if overlap > 0:
                vec[concept_idx] += 2.5 * math.sqrt(overlap)

        return l2_normalize(vec)


class OpenAIEmbeddingProvider:
    """OpenAI-compatible /embeddings HTTP client."""

    def __init__(self, base_url: str, api_key: str, model: str, dim: int = 1536) -> None:
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self.model = model
        self.dim = dim

    async def embed(self, text: str) -> list[float]:
        headers = {"Authorization": f"Bearer {self.api_key}"}
        payload = {"model": self.model, "input": text}
        async with httpx.AsyncClient(timeout=15.0) as client:
            resp = await client.post(f"{self.base_url}/embeddings", headers=headers, json=payload)
            resp.raise_for_status()
            data = resp.json()
        embedding = [float(x) for x in data["data"][0]["embedding"]]
        return l2_normalize(embedding)


def l2_normalize(vec: list[float]) -> list[float]:
    """Normalize vector to unit L2 norm."""
    norm = math.sqrt(sum(x * x for x in vec))
    if norm == 0.0:
        return vec
    return [x / norm for x in vec]


def cosine_similarity(a: list[float], b: list[float]) -> float:
    """Compute cosine similarity between two equal-length vectors."""
    if len(a) != len(b) or not a:
        return 0.0
    dot = sum(x * y for x, y in zip(a, b, strict=True))
    norm_a = math.sqrt(sum(x * x for x in a))
    norm_b = math.sqrt(sum(y * y for y in b))
    if norm_a == 0.0 or norm_b == 0.0:
        return 0.0
    return dot / (norm_a * norm_b)


def get_embedding_provider() -> EmbeddingProvider:
    """Build configured embedding provider."""
    settings = get_settings()
    if settings.embedding_provider == "openai" and settings.openai_api_key:
        return OpenAIEmbeddingProvider(
            base_url=settings.openai_base_url,
            api_key=settings.openai_api_key,
            model=settings.embedding_model,
            dim=settings.embedding_dim,
        )
    return DeterministicEmbeddingProvider(dim=settings.embedding_dim)
