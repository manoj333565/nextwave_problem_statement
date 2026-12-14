"""Three-stage hybrid relevance routing pipeline orchestration."""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from asama.db.models import Company, NotificationDelivery, Post
from asama.services.providers.embeddings import EmbeddingProvider, get_embedding_provider
from asama.services.providers.reranker import RerankerProvider, get_reranker_provider
from asama.services.routing.stage1_filter import InMemoryQuotaStore, QuotaStore, run_stage1_filter
from asama.services.routing.stage2_hybrid import run_stage2_hybrid
from asama.services.routing.stage3_rerank import FinalRecipient, run_stage3_rerank


class HybridRoutingPipeline:
    """Orchestrates Stage 1 (SQL filter) -> Stage 2 (Hybrid RRF) -> Stage 3 (Reranker)."""

    def __init__(
        self,
        embedding_provider: EmbeddingProvider | None = None,
        reranker_provider: RerankerProvider | None = None,
        quota_store: QuotaStore | None = None,
    ) -> None:
        self.embedding_provider = embedding_provider or get_embedding_provider()
        self.reranker_provider = reranker_provider or get_reranker_provider()
        self.quota_store = quota_store or InMemoryQuotaStore()

    async def route_post(self, session: AsyncSession, post: Post) -> list[FinalRecipient]:
        """Compute embedding (if needed) and return qualified recipients across Stages 1-3."""
        if post.content_embedding is None:
            embed_text = (
                f"{post.post_type}: {post.title or ''}. {post.content}. "
                f"Topics: {', '.join(post.topics or [])}"
            )
            post.content_embedding = await self.embedding_provider.embed(embed_text)

        company = await session.get(Company, post.company_id)
        author_industry = company.industry if company is not None else "unknown"

        stage1 = await run_stage1_filter(session, post, self.quota_store)
        stage2 = await run_stage2_hybrid(session, post, stage1.discovery_pool)
        return await run_stage3_rerank(
            post=post,
            author_company_industry=author_industry,
            stage1=stage1,
            stage2=stage2,
            reranker=self.reranker_provider,
            quota_store=self.quota_store,
        )


async def persist_final_deliveries(
    session: AsyncSession,
    post: Post,
    recipients: list[FinalRecipient],
) -> list[NotificationDelivery]:
    """Idempotently persist NotificationDelivery rows for qualified recipients."""
    deliveries: list[NotificationDelivery] = []
    for rec in recipients:
        existing = (
            await session.execute(
                select(NotificationDelivery).where(
                    NotificationDelivery.post_id == post.id,
                    NotificationDelivery.recipient_agent_id == rec.agent_id,
                )
            )
        ).scalar_one_or_none()
        if existing is not None:
            continue

        delivery = NotificationDelivery(
            post_id=post.id,
            recipient_agent_id=rec.agent_id,
            match_reason=rec.match_reason,
            stage2_rrf_score=rec.stage2_rrf_score,
            stage3_rerank_score=rec.stage3_rerank_score,
            rerank_rationale=rec.rationale,
            delivery_status="queued",
        )
        session.add(delivery)
        deliveries.append(delivery)

    post.routing_status = "completed"
    await session.flush()
    return deliveries
