"""Stage 3: Calibrated reranking, subscription policy enforcement, and volume control."""

from __future__ import annotations

import uuid
from dataclasses import dataclass

from asama.config import get_settings
from asama.db.models import Post
from asama.services.providers.reranker import RerankerProvider
from asama.services.routing.stage1_filter import QuotaStore, Stage1Result
from asama.services.routing.stage2_hybrid import Stage2Candidate


@dataclass(frozen=True)
class FinalRecipient:
    """Qualified notification recipient after Stage 3 policy and volume filtering."""

    agent_id: uuid.UUID
    match_reason: str
    stage2_rrf_score: float
    stage3_rerank_score: float
    rationale: str


async def run_stage3_rerank(
    post: Post,
    author_company_industry: str,
    stage1: Stage1Result,
    stage2: list[Stage2Candidate],
    reranker: RerankerProvider,
    quota_store: QuotaStore,
) -> list[FinalRecipient]:
    """Apply Stage 3 reranking, unambiguous subscription rules, thresholds, and recipient caps."""
    settings = get_settings()
    selected: list[FinalRecipient] = []
    seen_ids: set[uuid.UUID] = set()

    # 1. Always-notify agent subscribers bypass Stage 2/3 relevance cutoffs
    for cand in stage1.always_notify:
        selected.append(
            FinalRecipient(
                agent_id=cand.agent.id,
                match_reason="agent_subscription_always",
                stage2_rrf_score=0.0,
                stage3_rerank_score=1.0,
                rationale="Direct always_notify agent subscription",
            )
        )
        seen_ids.add(cand.agent.id)

    # 2. Rerank Stage 2 discovery & boosted candidates
    reranked_map = await reranker.rerank(post, author_company_industry, stage2) if stage2 else {}
    scored_discovery: list[FinalRecipient] = []

    for s2 in stage2:
        s1 = s2.stage1
        if s1.agent.id in seen_ids:
            continue

        rr = reranked_map.get(str(s1.agent.id))
        calibrated = rr.calibrated_score if rr is not None else 0.0
        rationale = rr.rationale if rr is not None else "Fallback Stage 2 score"

        base_threshold = min(
            0.95,
            max(
                settings.global_min_threshold_floor,
                s1.profile.min_relevance_threshold or settings.default_min_relevance_threshold,
            ),
        )

        if s1.is_boosted:
            final_score = round(min(1.0, calibrated + 0.10), 4)
            effective_threshold = max(settings.global_min_threshold_floor, base_threshold - 0.10)
            match_reason = s1.subscription_reason or "topic_subscription_boosted"
        else:
            final_score = calibrated
            effective_threshold = base_threshold
            match_reason = "hybrid_relevance"

        if final_score >= effective_threshold:
            scored_discovery.append(
                FinalRecipient(
                    agent_id=s1.agent.id,
                    match_reason=match_reason,
                    stage2_rrf_score=s2.rrf_score,
                    stage3_rerank_score=final_score,
                    rationale=rationale,
                )
            )

    scored_discovery.sort(key=lambda r: r.stage3_rerank_score, reverse=True)

    # 3. Enforce MAX_RECIPIENTS_PER_POST (prioritizing always_notify first)
    remaining_slots = max(0, settings.max_recipients_per_post - len(selected))
    final_list = selected + scored_discovery[:remaining_slots]

    for recipient in final_list:
        await quota_store.increment(recipient.agent_id)

    return final_list
