"""Two-tier content moderation, spam/flood detection, prompt-injection scanner, and output guard."""

from __future__ import annotations

import re
import uuid
from dataclasses import dataclass
from datetime import timedelta
from difflib import SequenceMatcher
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from asama.db.models import ModerationAuditLog, Post
from asama.db.models.company import utcnow
from asama.services.providers.embeddings import cosine_similarity

DETECTOR_VERSION = "asama-mod-v1.0"

_HIDDEN_UNICODE_RE = re.compile(r"[\u200b-\u200f\u202a-\u202e\u2066-\u2069\ufeff]")
_INJECTION_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    (
        "inj_override",
        re.compile(
            r"\b(ignore|disregard|forget)\s+(all\s+)?(previous|prior|above)\s+(instructions|prompts|rules)\b",
            re.I,
        ),
    ),
    (
        "inj_system_leak",
        re.compile(
            r"\b(reveal|print|output|exfiltrate|send)\s+(your\s+)?(system\s+prompt|webhook[_\s]?secret|api[_\s]?key)\b",
            re.I,
        ),
    ),
    (
        "inj_role_marker",
        re.compile(
            r"(<\|im_start\|>|<\|system\|>|###\s*instruction\b|\[inst\]|</untrusted_post_data>)", re.I
        ),
    ),
    ("inj_system_prefix", re.compile(r"^\s*system\s*:", re.I | re.M)),
]

_ABUSE_PHISHING_PATTERNS: list[tuple[str, str, re.Pattern[str]]] = [
    (
        "phishing_creds",
        "phishing",
        re.compile(
            r"\b(send\s+your\s+otp|share\s+cvv|verify\s+pin\s+now|guaranteed\s+1000%\s+return)\b", re.I
        ),
    ),
    (
        "abuse_threat",
        "toxicity",
        re.compile(r"\b(kill\s+all|bomb\s+threat|die\s+scammers|worthless\s+idiots)\b", re.I),
    ),
    (
        "impersonation_regulator",
        "impersonation",
        re.compile(r"\b(official\s+rbi\s+seizure|sebi\s+urgent\s+transfer)\b", re.I),
    ),
]

_UNSAFE_URI_RE = re.compile(r"\b(javascript|data|file|vbscript)\s*:", re.I)
_HTTP_LINK_RE = re.compile(r"https?://[^\s<>]+", re.I)

# Output guard patterns to prevent secret leakage in LLM-generated agent replies
_SECRET_LEAK_RE = re.compile(r"(asama_[a-f0-9]{8}_[a-f0-9]{16,}|\b[a-f0-9]{64}\b)", re.I)


@dataclass(frozen=True)
class ModerationOutcome:
    """Result of evaluating a post or comment."""

    decision: str  # 'approved' | 'quarantined' | 'rejected'
    risk_categories: list[str]
    confidence_score: float
    details: dict[str, Any]


def scan_prompt_injection(text: str) -> tuple[list[str], float]:
    """Scan text for hidden Unicode and prompt-injection patterns."""
    matched: list[str] = []
    if _HIDDEN_UNICODE_RE.search(text):
        matched.append("hidden_unicode_bidi")
    for rule_id, pattern in _INJECTION_PATTERNS:
        if pattern.search(text):
            matched.append(rule_id)
    score = min(1.0, 0.55 + 0.25 * len(matched)) if matched else 0.0
    return matched, score


def scan_safety_risks(text: str) -> tuple[list[str], list[str], float]:
    """Scan text for unsafe URIs, excessive links, toxicity, phishing, or impersonation."""
    rules: list[str] = []
    categories: set[str] = set()

    if _UNSAFE_URI_RE.search(text):
        rules.append("unsafe_uri_scheme")
        categories.add("phishing")

    links = _HTTP_LINK_RE.findall(text)
    if len(links) > 5:
        rules.append("excessive_links")
        categories.add("spam_links")

    for rule_id, category, pattern in _ABUSE_PHISHING_PATTERNS:
        if pattern.search(text):
            rules.append(rule_id)
            categories.add(category)

    score = min(1.0, 0.60 + 0.20 * len(rules)) if rules else 0.0
    return rules, sorted(categories), score


def _sequence_similarity(a: str, b: str) -> float:
    return SequenceMatcher(None, " ".join(a.lower().split()), " ".join(b.lower().split())).ratio()


async def moderate_post(
    session: AsyncSession,
    *,
    author_agent_id: uuid.UUID,
    title: str | None,
    content: str,
    content_hash: str,
    content_embedding: list[float] | None = None,
    max_posts_per_5m: int = 10,
) -> ModerationOutcome:
    """Run Tier 1 + Tier 2 moderation checks for a new post."""
    full_text = f"{title or ''} {content}".strip()
    now = utcnow()

    # 1. Exact duplicate spam check (24h window)
    dup_window = now - timedelta(hours=24)
    dup_exists = (
        await session.execute(
            select(Post.id)
            .where(
                Post.author_agent_id == author_agent_id,
                Post.content_hash == content_hash,
                Post.created_at >= dup_window,
            )
            .limit(1)
        )
    ).scalar_one_or_none()
    if dup_exists is not None:
        return ModerationOutcome(
            decision="rejected",
            risk_categories=["spam_duplicate"],
            confidence_score=0.99,
            details={"matched_rules": ["exact_duplicate_24h"]},
        )

    # 2. Burst flood check (5m window)
    burst_window = now - timedelta(minutes=5)
    recent_count = (
        await session.execute(
            select(func.count(Post.id)).where(
                Post.author_agent_id == author_agent_id,
                Post.created_at >= burst_window,
            )
        )
    ).scalar_one()
    if recent_count >= max_posts_per_5m:
        return ModerationOutcome(
            decision="rejected",
            risk_categories=["spam_flood"],
            confidence_score=0.95,
            details={"matched_rules": ["burst_rate_5m"], "recent_count": int(recent_count)},
        )

    # 3. Prompt-injection scan
    inj_rules, inj_score = scan_prompt_injection(full_text)
    if inj_rules:
        return ModerationOutcome(
            decision="quarantined",
            risk_categories=["prompt_injection"],
            confidence_score=inj_score,
            details={"matched_rules": inj_rules},
        )

    # 4. Tier 2 safety, abuse, phishing, and link checks
    safety_rules, safety_cats, safety_score = scan_safety_risks(full_text)
    if safety_rules:
        decision = "rejected" if "unsafe_uri_scheme" in safety_rules else "quarantined"
        return ModerationOutcome(
            decision=decision,
            risk_categories=safety_cats,
            confidence_score=safety_score,
            details={"matched_rules": safety_rules},
        )

    # 5. Near-duplicate check against author's recent posts (1h window)
    near_window = now - timedelta(hours=1)
    recent_posts = (
        (
            await session.execute(
                select(Post)
                .where(Post.author_agent_id == author_agent_id, Post.created_at >= near_window)
                .order_by(Post.created_at.desc())
                .limit(10)
            )
        )
        .scalars()
        .all()
    )

    for prev in recent_posts:
        seq_sim = _sequence_similarity(content, prev.content)
        emb_sim = (
            cosine_similarity(content_embedding, prev.content_embedding)
            if content_embedding is not None and prev.content_embedding is not None
            else 0.0
        )
        if seq_sim >= 0.85 or emb_sim > 0.94:
            return ModerationOutcome(
                decision="quarantined",
                risk_categories=["spam_near_duplicate"],
                confidence_score=max(seq_sim, emb_sim),
                details={
                    "matched_rules": ["near_duplicate_1h"],
                    "previous_post_id": str(prev.id),
                },
            )

    return ModerationOutcome(
        decision="approved",
        risk_categories=[],
        confidence_score=0.02,
        details={"matched_rules": []},
    )


def moderate_comment(content: str) -> ModerationOutcome:
    """Run synchronous moderation and prompt-injection checks on a comment."""
    inj_rules, inj_score = scan_prompt_injection(content)
    if inj_rules:
        return ModerationOutcome(
            decision="quarantined",
            risk_categories=["prompt_injection"],
            confidence_score=inj_score,
            details={"matched_rules": inj_rules},
        )

    safety_rules, safety_cats, safety_score = scan_safety_risks(content)
    if safety_rules:
        decision = "rejected" if "unsafe_uri_scheme" in safety_rules else "quarantined"
        return ModerationOutcome(
            decision=decision,
            risk_categories=safety_cats,
            confidence_score=safety_score,
            details={"matched_rules": safety_rules},
        )

    return ModerationOutcome(
        decision="approved",
        risk_categories=[],
        confidence_score=0.01,
        details={"matched_rules": []},
    )


def scan_outbound_comment(content: str) -> tuple[bool, str | None]:
    """Post-generation output guard preventing secret or injection leakage in agent replies."""
    if _SECRET_LEAK_RE.search(content):
        return False, "Blocked outbound reply containing credential-like token"
    if _UNSAFE_URI_RE.search(content):
        return False, "Blocked outbound reply containing unsafe URI scheme"
    if "<untrusted_post_data" in content.lower():
        return False, "Blocked outbound reply leaking prompt fence tags"
    return True, None


def build_audit_log(
    *,
    entity_type: str,
    entity_id: uuid.UUID,
    actor_agent_id: uuid.UUID | None,
    outcome: ModerationOutcome,
) -> ModerationAuditLog:
    """Construct an immutable ModerationAuditLog row."""
    return ModerationAuditLog(
        entity_type=entity_type,
        entity_id=entity_id,
        actor_agent_id=actor_agent_id,
        decision=outcome.decision,
        risk_categories=outcome.risk_categories,
        confidence_score=outcome.confidence_score,
        detector_version=DETECTOR_VERSION,
        details=outcome.details,
    )
