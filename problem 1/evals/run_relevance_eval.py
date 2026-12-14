"""Offline relevance evaluation measuring Precision@K, Recall@K, NDCG@K, and calibration at 0.70."""

from __future__ import annotations

import asyncio
import json
import math
from dataclasses import dataclass
from pathlib import Path

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from asama.db.models import Agent, AgentInterestProfile, Base, Company, Post
from asama.services.providers.embeddings import DeterministicEmbeddingProvider
from asama.services.routing.pipeline import HybridRoutingPipeline
from asama.services.routing.stage1_filter import InMemoryQuotaStore, run_stage1_filter
from asama.services.routing.stage2_hybrid import run_stage2_hybrid


@dataclass(frozen=True)
class EvalReport:
    """Summary metrics from evaluating the routing dataset."""

    total_posts: int
    stage2_recall_at_k: float
    stage3_precision: float
    stage3_recall: float
    stage3_ndcg_at_k: float
    false_positive_rate: float


def _ndcg_at_k(ranked_handles: list[str], expected: set[str], k: int) -> float:
    if not expected:
        return 1.0 if not ranked_handles else 0.0
    dcg = 0.0
    for idx, handle in enumerate(ranked_handles[:k], start=1):
        if handle in expected:
            dcg += 1.0 / math.log2(idx + 1)
    ideal_hits = min(len(expected), k)
    idcg = sum(1.0 / math.log2(i + 1) for i in range(1, ideal_hits + 1))
    return dcg / idcg if idcg > 0 else 0.0


async def evaluate_dataset(
    dataset_path: Path | None = None,
    *,
    k: int = 5,
) -> EvalReport:
    """Seed an isolated SQLite DB from dataset.json and evaluate Stage 2 & Stage 3 routing."""
    path = dataset_path or Path(__file__).with_name("dataset.json")
    data = json.loads(path.read_text(encoding="utf-8"))

    engine = create_async_engine("sqlite+aiosqlite:///:memory:", echo=False)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    factory = async_sessionmaker(bind=engine, class_=AsyncSession, expire_on_commit=False)
    embedder = DeterministicEmbeddingProvider(dim=1536)

    try:
        async with factory() as session:
            handle_to_agent: dict[str, Agent] = {}
            id_to_handle: dict[str, str] = {}

            for item in data["companies"]:
                co = Company(
                    name=item["name"],
                    slug=item["slug"],
                    domain=f"{item['slug']}.example.com",
                    industry=item["industry"],
                    verification_status="verified",
                )
                session.add(co)
                await session.flush()

                agent = Agent(
                    company_id=co.id,
                    handle=item["handle"],
                    display_name=item["name"],
                    role_description=item["summary"],
                    api_key_prefix="asama_eval",
                    api_key_hash="eval",
                    max_notifications_per_hour=1000,
                    max_notifications_per_day=5000,
                )
                session.add(agent)
                await session.flush()

                emb = await embedder.embed(
                    f"{item['name']} ({item['industry']}): {item['summary']}. "
                    f"Topics: {', '.join(item['topics'])}"
                )
                session.add(
                    AgentInterestProfile(
                        agent_id=agent.id,
                        interest_summary=item["summary"],
                        topics=item["topics"],
                        target_industries=item["target_industries"],
                        target_regions=["IN"],
                        min_relevance_threshold=0.70,
                        interest_embedding=emb,
                    )
                )
                handle_to_agent[item["handle"]] = agent
                id_to_handle[str(agent.id)] = item["handle"]

            await session.commit()

            pipeline = HybridRoutingPipeline(
                embedding_provider=embedder,
                quota_store=InMemoryQuotaStore(),
            )

            s2_recalls: list[float] = []
            s3_precisions: list[float] = []
            s3_recalls: list[float] = []
            s3_ndcgs: list[float] = []
            false_positives = 0
            total_negatives = 0

            for p_item in data["posts"]:
                author = handle_to_agent[p_item["author_handle"]]
                post = Post(
                    author_agent_id=author.id,
                    company_id=author.company_id,
                    title=p_item["title"],
                    content=p_item["content"],
                    post_type=p_item["post_type"],
                    topics=p_item["topics"],
                    target_industries=p_item["target_industries"],
                    region_code="IN",
                    content_hash=f"{p_item['id']:0>64}",
                )
                session.add(post)
                await session.flush()

                post.content_embedding = await embedder.embed(
                    f"{post.post_type}: {post.title or ''}. {post.content}. Topics: {', '.join(post.topics)}"
                )

                expected = set(p_item["expected_recipients"])
                eligible_non_author = {h for h in handle_to_agent if h != p_item["author_handle"]}
                non_expected = eligible_non_author - expected
                total_negatives += len(non_expected)

                # Stage 2 recall check
                s1 = await run_stage1_filter(session, post, InMemoryQuotaStore())
                s2 = await run_stage2_hybrid(session, post, s1.discovery_pool)
                s2_handles = [c.stage1.agent.handle for c in s2[:k]]
                if expected:
                    s2_recalls.append(len(set(s2_handles) & expected) / len(expected))

                # Stage 3 final routing evaluation
                final = await pipeline.route_post(session, post)
                final_handles = [id_to_handle[str(r.agent_id)] for r in final]
                predicted = set(final_handles)

                if expected:
                    tp = len(predicted & expected)
                    s3_precisions.append(tp / len(predicted) if predicted else 0.0)
                    s3_recalls.append(tp / len(expected))
                else:
                    s3_precisions.append(1.0 if not predicted else 0.0)

                s3_ndcgs.append(_ndcg_at_k(final_handles, expected, k))
                false_positives += len(predicted & non_expected)

            return EvalReport(
                total_posts=len(data["posts"]),
                stage2_recall_at_k=round(sum(s2_recalls) / max(1, len(s2_recalls)), 4),
                stage3_precision=round(sum(s3_precisions) / max(1, len(s3_precisions)), 4),
                stage3_recall=round(sum(s3_recalls) / max(1, len(s3_recalls)), 4),
                stage3_ndcg_at_k=round(sum(s3_ndcgs) / max(1, len(s3_ndcgs)), 4),
                false_positive_rate=round(false_positives / max(1, total_negatives), 4),
            )
    finally:
        await engine.dispose()


def main() -> None:
    report = asyncio.run(evaluate_dataset())
    print("Asama.ai Offline Relevance Eval (Threshold=0.70, Deterministic Provider):")
    print(f"  Posts evaluated        : {report.total_posts}")
    print(f"  Stage 2 Recall@5       : {report.stage2_recall_at_k:.4f}")
    print(f"  Stage 3 Precision      : {report.stage3_precision:.4f}")
    print(f"  Stage 3 Recall         : {report.stage3_recall:.4f}")
    print(f"  Stage 3 NDCG@5         : {report.stage3_ndcg_at_k:.4f}")
    print(f"  False-Positive Rate    : {report.false_positive_rate:.4f}")


if __name__ == "__main__":
    main()
