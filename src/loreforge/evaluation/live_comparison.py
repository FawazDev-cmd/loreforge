"""Compare the durable retrieval arms without reranking."""

from dataclasses import asdict
from enum import StrEnum
from statistics import mean
from time import perf_counter
from uuid import UUID

from loreforge.embeddings.provider import QueryEmbeddingProvider
from loreforge.evaluation.dataset import EvaluationDatasetCase
from loreforge.evaluation.live_dataset import (
    BenchmarkDataset,
    BenchmarkQuery,
    JudgmentStatus,
)
from loreforge.evaluation.live_runner import TOP_K, PairedRunConfig
from loreforge.evaluation.quality import evaluate_retrieval_quality
from loreforge.observability.summaries import summarize_latency_values
from loreforge.retrieval.durable import durable_hybrid_search
from loreforge.retrieval.hybrid_models import HybridSearchRequest
from loreforge.retrieval.lexical_models import LexicalSearchRequest
from loreforge.retrieval.repository import RetrievalRepository


class RetrievalArm(StrEnum):
    BM25 = "bm25"
    VECTOR = "vector"
    HYBRID = "hybrid"


def retrieve_arm(
    arm: RetrievalArm,
    query: BenchmarkQuery,
    repository: RetrievalRepository,
    embedder: QueryEmbeddingProvider | None,
    *,
    depth: int,
    rrf_k: int,
) -> tuple[UUID, ...]:
    if arm == RetrievalArm.BM25:
        lexical = repository.lexical_search(
            LexicalSearchRequest(query=query.question, top_k=depth),
            filters=query.filters,
        )
        return tuple(item.chunk.chunk_id for item in lexical.results)
    if embedder is None:
        raise ValueError("vector and hybrid arms require a query embedding provider")
    if arm == RetrievalArm.VECTOR:
        vector = embedder.embed_query(query.question)
        results = repository.vector_search(
            query_vector=vector.values, top_k=depth, filters=query.filters
        )
        return tuple(item.indexed.chunk.chunk_id for item in results)
    hybrid = durable_hybrid_search(
        request=HybridSearchRequest(
            question=query.question,
            top_k=depth,
            semantic_top_k=depth,
            lexical_top_k=depth,
        ),
        semantic_provider=embedder,
        repository=repository,
        filters=query.filters,
        rrf_k=rrf_k,
    )
    return tuple(item.chunk.chunk_id for item in hybrid.results)


def run_retrieval_comparison(
    dataset: BenchmarkDataset,
    arms: tuple[RetrievalArm, ...],
    repository: RetrievalRepository,
    embedder: QueryEmbeddingProvider | None,
    *,
    depth: int = PairedRunConfig().candidate_top_k,
    rrf_k: int = PairedRunConfig().rrf_k,
) -> dict[str, object]:
    if not arms or len(set(arms)) != len(arms):
        raise ValueError("select one or more distinct retrieval arms")
    if depth < TOP_K or rrf_k < 1:
        raise ValueError(
            "comparison depth must cover K and RRF constant must be positive"
        )
    summaries = {}
    chunk_documents = {
        chunk.chunk_id: doc.document_id
        for doc in dataset.corpus.documents
        for chunk in doc.chunks
    }
    for arm in arms:
        rows = []
        for query in dataset.queries:
            if query.judgment_status != JudgmentStatus.JUDGED:
                continue
            started = perf_counter()
            ids = retrieve_arm(
                arm, query, repository, embedder, depth=depth, rrf_k=rrf_k
            )
            latency_ms = (perf_counter() - started) * 1000
            if (
                len(ids) > depth
                or len(set(ids)) != len(ids)
                or any(
                    chunk_documents.get(uid) not in query.filters.document_ids
                    for uid in ids
                )
            ):
                raise ValueError(
                    f"{arm} returned invalid candidates for {query.query_id}"
                )
            quality = evaluate_retrieval_quality(
                case=EvaluationDatasetCase(
                    case_id=query.query_id,
                    question=query.question,
                    expected_chunk_ids=query.expected_chunk_ids,
                    relevance_grades=dict(query.relevance_grades),
                ),
                retrieved_chunk_ids=ids[:TOP_K],
                retrieved_source_document_ids=(),
                k=TOP_K,
            )
            rows.append((query.query_id, ids, quality, latency_ms))
        graded = [quality.ndcg for _, _, quality, _ in rows if quality.ndcg is not None]
        summaries[arm.value] = {
            "queries": [
                {
                    "query_id": query_id,
                    "ranked_chunk_ids": ids,
                    "recall_at_5": quality.recall,
                    "ndcg_at_5": quality.ndcg,
                    "retrieval_ms": latency_ms,
                }
                for query_id, ids, quality, latency_ms in rows
            ],
            "judged_count": len(rows),
            "mean_recall_at_5": mean(row[2].recall for row in rows) if rows else None,
            "graded_count": len(graded),
            "mean_ndcg_at_5": mean(graded) if graded else None,
            "latency": (
                asdict(summarize_latency_values(tuple(row[3] for row in rows)))
                if rows
                else None
            ),
        }
    return {"k": TOP_K, "depth": depth, "rrf_k": rrf_k, "arms": summaries}
