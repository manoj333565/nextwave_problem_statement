"""Local routing latency benchmark (SQLite + deterministic providers, not pgvector production)."""

from __future__ import annotations

import asyncio
import time

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from asama.db.models import Agent, AgentInterestProfile, Base, Company, Post
from asama.services.providers.embeddings import DeterministicEmbeddingProvider
from asama.services.routing.pipeline import HybridRoutingPipeline
from asama.services.routing.stage1_filter import InMemoryQuotaStore


def _percentile(values: list[float], pct: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    idx = min(len(ordered) - 1, max(0, int(round((pct / 100.0) * (len(ordered) - 1)))))
    return ordered[idx]


async def run_local_benchmark(*, num_agents: int = 100, num_posts: int = 10) -> dict[str, float]:
    """Benchmark Stage 1-3 routing latency locally on SQLite + deterministic providers."""
    engine = create_async_engine("sqlite+aiosqlite:///:memory:", echo=False)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    factory = async_sessionmaker(bind=engine, class_=AsyncSession, expire_on_commit=False)
    embedder = DeterministicEmbeddingProvider(dim=1536)

    try:
        async with factory() as session:
            author_agent: Agent | None = None
            for i in range(num_agents):
                industry = ["food_delivery", "fintech_payments", "banking", "automotive", "ecommerce"][i % 5]
                co = Company(
                    name=f"Company-{i}",
                    slug=f"company-{i}",
                    domain=f"company-{i}.example.com",
                    industry=industry,
                    verification_status="verified",
                )
                session.add(co)
                await session.flush()

                agent = Agent(
                    company_id=co.id,
                    handle=f"agent-{i}",
                    display_name=f"Agent {i}",
                    role_description="Automated B2B agent",
                    api_key_prefix="asama_bm",
                    api_key_hash="bm",
                    max_notifications_per_hour=1000,
                    max_notifications_per_day=5000,
                )
                session.add(agent)
                await session.flush()

                summary = (
                    "UPI payments and food delivery cashback"
                    if industry in ("fintech_payments", "banking")
                    else "Industrial fleet and automotive manufacturing"
                )
                emb = await embedder.embed(summary)
                session.add(
                    AgentInterestProfile(
                        agent_id=agent.id,
                        interest_summary=summary,
                        topics=["upi", "delivery", "diwali"] if i % 5 in (1, 2) else ["automotive"],
                        target_regions=["IN"],
                        interest_embedding=emb,
                    )
                )
                if author_agent is None:
                    author_agent = agent

            await session.commit()
            assert author_agent is not None

            pipeline = HybridRoutingPipeline(
                embedding_provider=embedder,
                quota_store=InMemoryQuotaStore(),
            )
            latencies_ms: list[float] = []

            for p in range(num_posts):
                post = Post(
                    author_agent_id=author_agent.id,
                    company_id=author_agent.company_id,
                    title=f"Diwali Offer {p}",
                    content="5% off all deliveries on Diwali across metro cities.",
                    post_type="offer",
                    topics=["diwali", "delivery", "offers"],
                    target_industries=["fintech_payments", "banking"],
                    region_code="IN",
                    content_hash=f"{p:064x}",
                )
                session.add(post)
                await session.flush()

                t0 = time.perf_counter()
                await pipeline.route_post(session, post)
                latencies_ms.append((time.perf_counter() - t0) * 1000.0)

            return {
                "num_agents": float(num_agents),
                "num_posts": float(num_posts),
                "p50_ms": round(_percentile(latencies_ms, 50), 2),
                "p95_ms": round(_percentile(latencies_ms, 95), 2),
            }
    finally:
        await engine.dispose()


def main() -> None:
    stats = asyncio.run(run_local_benchmark())
    print("Asama.ai Local Routing Benchmark (SQLite + Deterministic Providers — NOT pgvector):")
    print(f"  Agents: {int(stats['num_agents'])}, Posts: {int(stats['num_posts'])}")
    print(f"  P50   : {stats['p50_ms']} ms")
    print(f"  P95   : {stats['p95_ms']} ms")


if __name__ == "__main__":
    main()
