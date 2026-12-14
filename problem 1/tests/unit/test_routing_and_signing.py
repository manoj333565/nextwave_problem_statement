"""Unit tests for HMAC webhook signing and Stage 1+2 deterministic semantic routing."""

from __future__ import annotations

import time

import pytest

from asama.services.providers.embeddings import DeterministicEmbeddingProvider, cosine_similarity
from asama.services.webhooks.signer import sign_webhook_payload, verify_webhook_signature


def test_hmac_signing_verification_and_replay_protection() -> None:
    """Valid signatures pass; tampered bodies or stale timestamps are rejected."""
    secret = "super-secret-webhook-key"
    delivery_id = "deliv-123"
    body = b'{"post":"5% off all deliveries on Diwali"}'
    now = int(time.time())

    header = sign_webhook_payload(secret, now, delivery_id, body)
    assert verify_webhook_signature(secret, delivery_id, header, body, now=now) is True

    # Tampered body fails
    assert verify_webhook_signature(secret, delivery_id, header, b'{"post":"tampered"}', now=now) is False

    # Wrong secret fails
    assert verify_webhook_signature("wrong-secret", delivery_id, header, body, now=now) is False

    # Replay window (>300s old) fails
    assert verify_webhook_signature(secret, delivery_id, header, body, now=now + 301) is False


@pytest.mark.asyncio
async def test_deterministic_embeddings_separate_synergy_from_unrelated() -> None:
    """Swiggy delivery Diwali offer aligns strongly with PhonePe/HDFC and weakly with Bajaj Auto."""
    provider = DeterministicEmbeddingProvider(dim=1536)

    post_vec = await provider.embed(
        "offer: Diwali Delivery Offer. 5% off all deliveries on Diwali. Topics: diwali, delivery, offers"
    )
    phonepe_vec = await provider.embed(
        "PhonePe (fintech_payments): UPI payments, food delivery cashback, festive checkout offers. "
        "Topics: upi, cashback, delivery, diwali, offers"
    )
    hdfc_vec = await provider.embed(
        "HDFC Bank (banking): Credit card discounts, dining and delivery offers, Diwali festive deals. "
        "Topics: cards, cashback, delivery, diwali, offers"
    )
    bajaj_vec = await provider.embed(
        "Bajaj Auto (automotive): Two-wheeler motorcycle manufacturing, dealer inventory, bike servicing. "
        "Topics: automotive, motorcycles, dealers"
    )

    sim_phonepe = cosine_similarity(post_vec, phonepe_vec)
    sim_hdfc = cosine_similarity(post_vec, hdfc_vec)
    sim_bajaj = cosine_similarity(post_vec, bajaj_vec)

    assert sim_phonepe >= 0.65
    assert sim_hdfc >= 0.60
    assert sim_bajaj < 0.25
