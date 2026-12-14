"""Stage 2: Hybrid Dense (pgvector) + Lexical (tsvector/trigram) Retrieval & Weighted RRF Fusion."""

from __future__ import annotations

import re
import uuid
from dataclasses import dataclass

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from asama.config import get_settings
from asama.db.models import Post
from asama.services.providers.embeddings import cosine_similarity
from asama.services.routing.stage1_filter import Stage1Candidate

_TOKEN_RE = re.compile(r"[a-z0-9₹]+")


@dataclass(frozen=True)
class Stage2Candidate:
    """Candidate scored by Stage 2 hybrid dense + lexical RRF fusion."""

    stage1: Stage1Candidate
    dense_sim: float
    lexical_score: float
    rrf_score: float


def _tokenize(value: str) -> list[str]:
    return _TOKEN_RE.findall(value.lower())


def _char_trigrams(value: str) -> set[str]:
    cleaned = f"  {value.lower().strip()}  "
    if len(cleaned) < 3:
        return {cleaned}
    return {cleaned[i : i + 3] for i in range(len(cleaned) - 2)}


def _compute_local_lexical_score(post: Post, cand: Stage1Candidate) -> float:
    """Compute lexical + topic + trigram score matching PostgreSQL tsvector/trgm signals."""
    post_text = f"{post.title or ''} {post.content}"
    post_tokens = set(_tokenize(post_text))
    post_topics = {t.lower() for t in (post.topics or [])}

    profile_text = (
        f"{cand.company.name} {cand.profile.interest_summary} {' '.join(cand.profile.topics or [])}"
    )
    prof_tokens = set(_tokenize(profile_text))
    prof_topics = {t.lower() for t in (cand.profile.topics or [])}

    if not post_tokens or not prof_tokens:
        return 0.0

    # Token overlap normalized by query size
    token_overlap = len(post_tokens & prof_tokens) / max(1, min(len(post_tokens), 12))
    # Exact topic overlap ratio
    topic_union = post_topics | prof_topics
    topic_overlap = (len(post_topics & prof_topics) / len(topic_union)) if topic_union else 0.0
    # Trigram similarity on short summary/topics (captures brand/acronym variants)
    post_tri = _char_trigrams(" ".join(sorted(post_topics)) + " " + (post.title or ""))
    prof_tri = _char_trigrams(" ".join(sorted(prof_topics)) + " " + cand.company.name)
    tri_sim = len(post_tri & prof_tri) / max(1, len(post_tri | prof_tri))

    return 0.55 * min(1.0, token_overlap) + 0.35 * topic_overlap + 0.10 * tri_sim


async def _fetch_pg_dense_ranks(
    session: AsyncSession,
    post_vec: list[float],
    eligible_ids: list[uuid.UUID],
    limit: int = 150,
) -> dict[uuid.UUID, tuple[int, float]]:
    """Query pgvector cosine similarity and return {agent_id: (1-based rank, sim)}."""
    if not eligible_ids:
        return {}
    sql = text(
        """
        SELECT
            agent_id,
            CASE
                WHEN learned_embedding IS NOT NULL THEN
                    0.75 * (1.0 - (interest_embedding <=> :post_vec))
                    + 0.25 * (1.0 - (learned_embedding <=> :post_vec))
                ELSE
                    1.0 - (interest_embedding <=> :post_vec)
            END AS sim
        FROM agent_interest_profiles
        WHERE agent_id = ANY(:eligible_ids)
        ORDER BY sim DESC
        LIMIT :limit
        """
    )
    rows = (
        await session.execute(
            sql,
            {
                "post_vec": str(post_vec),
                "eligible_ids": [str(aid) for aid in eligible_ids],
                "limit": limit,
            },
        )
    ).all()
    return {uuid.UUID(str(row[0])): (rank, float(row[1])) for rank, row in enumerate(rows, start=1)}


async def _fetch_pg_lexical_ranks(
    session: AsyncSession,
    post: Post,
    eligible_ids: list[uuid.UUID],
    limit: int = 150,
) -> dict[uuid.UUID, tuple[int, float]]:
    """Query PostgreSQL tsvector + pg_trgm + topic overlap and return {agent_id: (rank, score)}."""
    if not eligible_ids:
        return {}
    query_text = " ".join(filter(None, [post.title, post.content, " ".join(post.topics or [])]))
    sql = text(
        """
        SELECT
            agent_id,
            (
                0.65 * ts_rank_cd(interest_search_tsv, websearch_to_tsquery('english', :q))
                + 0.35 * similarity(interest_summary, :short_q)
            ) AS lex_score
        FROM agent_interest_profiles
        WHERE agent_id = ANY(:eligible_ids)
          AND (
              interest_search_tsv @@ websearch_to_tsquery('english', :q)
              OR topics && :post_topics
              OR similarity(interest_summary, :short_q) > 0.05
          )
        ORDER BY lex_score DESC
        LIMIT :limit
        """
    )
    rows = (
        await session.execute(
            sql,
            {
                "q": query_text[:500],
                "short_q": (post.title or post.content)[:200],
                "eligible_ids": [str(aid) for aid in eligible_ids],
                "post_topics": list(post.topics or []),
                "limit": limit,
            },
        )
    ).all()
    return {uuid.UUID(str(row[0])): (rank, float(row[1])) for rank, row in enumerate(rows, start=1)}


async def run_stage2_hybrid(
    session: AsyncSession,
    post: Post,
    candidates: list[Stage1Candidate],
    *,
    top_n_dense: int = 150,
    top_n_lex: int = 150,
) -> list[Stage2Candidate]:
    """Run dense + lexical retrieval and fuse via Weighted RRF + boosts."""
    if not candidates or post.content_embedding is None:
        return []

    settings = get_settings()
    k = settings.rrf_k
    cand_by_id = {c.agent.id: c for c in candidates}
    eligible_ids = list(cand_by_id.keys())
    dialect = session.bind.dialect.name if session.bind is not None else "sqlite"

    if dialect == "postgresql":
        dense_ranks = await _fetch_pg_dense_ranks(
            session, post.content_embedding, eligible_ids, limit=top_n_dense
        )
        lex_ranks = await _fetch_pg_lexical_ranks(session, post, eligible_ids, limit=top_n_lex)
    else:
        # Local/SQLite fallback implementing exact same dense (base + learned blend) + lexical semantics
        def _blended_dense(c: Stage1Candidate) -> float:
            s_base = cosine_similarity(post.content_embedding, c.profile.interest_embedding)
            if c.profile.learned_embedding is not None:
                s_learned = cosine_similarity(post.content_embedding, c.profile.learned_embedding)
                return 0.75 * s_base + 0.25 * s_learned
            return s_base

        dense_scored = [(c.agent.id, _blended_dense(c)) for c in candidates]
        dense_scored.sort(key=lambda item: item[1], reverse=True)
        dense_ranks = {
            aid: (rank, sim) for rank, (aid, sim) in enumerate(dense_scored[:top_n_dense], start=1)
        }

        lex_scored = [(c.agent.id, _compute_local_lexical_score(post, c)) for c in candidates]
        lex_scored = [(aid, sc) for aid, sc in lex_scored if sc > 0.0]
        lex_scored.sort(key=lambda item: item[1], reverse=True)
        lex_ranks = {aid: (rank, sc) for rank, (aid, sc) in enumerate(lex_scored[:top_n_lex], start=1)}

    # Union dense pool, lexical pool, and ALL boosted subscription matches
    union_ids = (
        set(dense_ranks.keys()) | set(lex_ranks.keys()) | {c.agent.id for c in candidates if c.is_boosted}
    )

    post_industries = {i.lower() for i in (post.target_industries or [])}
    fused: list[Stage2Candidate] = []

    for aid in union_ids:
        cand = cand_by_id[aid]
        r_dense, dense_sim = dense_ranks.get(aid, (10_000, 0.0))
        r_lex, lex_score = lex_ranks.get(aid, (10_000, 0.0))

        rrf_dense = (1.0 / (k + r_dense)) if aid in dense_ranks else 0.0
        rrf_lex = (0.7 / (k + r_lex)) if aid in lex_ranks else 0.0
        b_sub = 0.025 if cand.is_boosted else 0.0

        # Soft industry affinity bonus (positive signal only; cross-industry discovery unaffected)
        cand_industries = {cand.company.industry.lower()} | {
            i.lower() for i in (cand.profile.target_industries or [])
        }
        b_ind = 0.008 if (post_industries & cand_industries) else 0.0

        topic_weights = cand.profile.learned_topic_weights or {}
        raw_topic_mod = sum(float(topic_weights.get(t.lower(), 0.0)) for t in (post.topics or []))
        b_topic_weight = max(-0.01, min(0.01, raw_topic_mod * 0.04))

        rrf_total = rrf_dense + rrf_lex + b_sub + b_ind + b_topic_weight
        fused.append(
            Stage2Candidate(
                stage1=cand,
                dense_sim=dense_sim,
                lexical_score=lex_score,
                rrf_score=round(rrf_total, 6),
            )
        )

    fused.sort(key=lambda item: item.rrf_score, reverse=True)
    return fused[: settings.rerank_top_k]
