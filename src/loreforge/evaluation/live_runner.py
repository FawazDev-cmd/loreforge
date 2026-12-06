"""Provider-independent paired evaluation of a single pass of judged queries."""

from collections.abc import Iterable
from dataclasses import dataclass, field
from enum import StrEnum
from math import isfinite
from statistics import mean
from typing import Protocol
from uuid import UUID

from loreforge.evaluation.dataset import EvaluationDatasetCase
from loreforge.evaluation.live_dataset import (
    BenchmarkDataset,
    BenchmarkQuery,
    JudgmentStatus,
    ModelSnapshot,
)
from loreforge.evaluation.quality import evaluate_retrieval_quality
from loreforge.observability.clocks import MonotonicClock, SystemMonotonicClock
from loreforge.observability.summaries import summarize_latency_values
from loreforge.reranking.models import RerankedSearchResponse
from loreforge.reranking.pipeline import (
    passthrough_rerank_hybrid_results,
    rerank_hybrid_results,
)
from loreforge.reranking.provider import RerankerProvider
from loreforge.retrieval.filters import RetrievalFilter
from loreforge.retrieval.hybrid_models import (
    HybridSearchRequest,
    HybridSearchResponse,
    HybridSearchResult,
)

TOP_K = 5


class CandidateProvider(Protocol):
    def __call__(
        self, *, request: HybridSearchRequest, filters: RetrievalFilter, rrf_k: int
    ) -> HybridSearchResponse:
        """Return the ordered fused pool for this request and document scope."""
        ...


@dataclass(frozen=True, slots=True)
class PairedRunConfig:
    semantic_top_k: int = 10
    lexical_top_k: int = 10
    candidate_top_k: int = 10
    rrf_k: int = 60

    def __post_init__(self) -> None:
        for name in ("semantic_top_k", "lexical_top_k", "candidate_top_k", "rrf_k"):
            value = getattr(self, name)
            if type(value) is not int or value <= 0:
                msg = f"{name} must be a positive integer"
                raise ValueError(msg)


class FailureStage(StrEnum):
    RETRIEVAL = "retrieval"
    CANDIDATE_POOL = "candidate_pool"
    RERANKING = "reranking"


@dataclass(frozen=True, slots=True)
class RankedChunk:
    chunk_id: UUID
    rank: int


@dataclass(frozen=True, slots=True)
class QualityAtFive:
    recall_at_5: float
    mrr_at_5: float
    ndcg_at_5: float | None


@dataclass(frozen=True, slots=True)
class ArmResult:
    results: tuple[RankedChunk, ...]
    quality: QualityAtFive
    end_to_end_ms: float


@dataclass(frozen=True, slots=True)
class QueryResult:
    query_id: str
    judgment_status: JudgmentStatus
    candidates: tuple[RankedChunk, ...] | None = None
    retrieval_ms: float | None = None
    reranking_ms: float | None = None
    baseline: ArmResult | None = None
    reranked: ArmResult | None = None
    delta: QualityAtFive | None = None
    end_to_end_delta_ms: float | None = None
    failure: FailureStage | None = None


@dataclass(frozen=True, slots=True)
class MetricMean:
    count: int
    mean: float | None


@dataclass(frozen=True, slots=True)
class QualitySummary:
    recall_at_5: MetricMean
    mrr_at_5: MetricMean
    ndcg_at_5: MetricMean


@dataclass(frozen=True, slots=True)
class LatencyPercentiles:
    count: int
    p50_ms: float | None
    p95_ms: float | None


@dataclass(frozen=True, slots=True)
class PairedRunReport:
    dataset_name: str
    snapshot_id: str
    corpus_manifest_sha256: str
    embedding_model: ModelSnapshot
    reranker_model: ModelSnapshot
    config: PairedRunConfig
    top_k: int
    queries: tuple[QueryResult, ...]
    unjudged_count: int
    no_evidence_count: int
    failure_counts: dict[FailureStage, int]
    baseline_quality: QualitySummary
    reranked_quality: QualitySummary
    quality_delta: QualitySummary
    retrieval_latency: LatencyPercentiles
    reranking_latency: LatencyPercentiles
    baseline_end_to_end_latency: LatencyPercentiles
    reranked_end_to_end_latency: LatencyPercentiles


@dataclass(slots=True)
class _RunClock:
    source: MonotonicClock
    _previous: float | None = field(init=False, default=None)

    def now(self) -> float:
        reading = self.source.now()
        if not isfinite(reading) or (
            self._previous is not None and reading < self._previous
        ):
            msg = "benchmark clock must return finite, nondecreasing times"
            raise ValueError(msg)
        self._previous = reading
        return reading

    def elapsed_ms(self, started: float) -> float:
        duration = (self.now() - started) * 1000.0
        if not isfinite(duration):
            msg = "benchmark stage duration must be finite"
            raise ValueError(msg)
        return duration


def run_paired_benchmark(
    *,
    dataset: BenchmarkDataset,
    candidate_provider: CandidateProvider,
    reranker: RerankerProvider,
    config: PairedRunConfig = PairedRunConfig(),
    clock: MonotonicClock | None = None,
) -> PairedRunReport:
    """Run controlled retrieval once per judged query and score a paired top five."""
    timer = _RunClock(clock if clock is not None else SystemMonotonicClock())
    chunk_documents = {
        chunk.chunk_id: document.document_id
        for document in dataset.corpus.documents
        for chunk in document.chunks
    }
    queries = tuple(
        _run_query(query, candidate_provider, reranker, config, timer, chunk_documents)
        if query.judgment_status is JudgmentStatus.JUDGED
        else QueryResult(query.query_id, query.judgment_status)
        for query in dataset.queries
    )
    pairs = tuple(
        (result.baseline.quality, result.reranked.quality, result.delta)
        for result in queries
        if result.baseline is not None
        and result.reranked is not None
        and result.delta is not None
    )
    return PairedRunReport(
        dataset_name=dataset.name,
        snapshot_id=dataset.corpus.snapshot_id,
        corpus_manifest_sha256=dataset.corpus.manifest_sha256,
        embedding_model=dataset.corpus.embedding_model,
        reranker_model=dataset.corpus.reranker_model,
        config=config,
        top_k=TOP_K,
        queries=queries,
        unjudged_count=sum(
            q.judgment_status is JudgmentStatus.UNJUDGED for q in queries
        ),
        no_evidence_count=sum(
            q.judgment_status is JudgmentStatus.NO_EVIDENCE for q in queries
        ),
        failure_counts={
            stage: sum(q.failure is stage for q in queries) for stage in FailureStage
        },
        baseline_quality=_quality_summary(tuple(baseline for baseline, _, _ in pairs)),
        reranked_quality=_quality_summary(tuple(reranked for _, reranked, _ in pairs)),
        quality_delta=_quality_summary(tuple(delta for _, _, delta in pairs)),
        retrieval_latency=_latency_summary(
            q.retrieval_ms for q in queries if q.candidates is not None
        ),
        reranking_latency=_latency_summary(
            q.reranking_ms for q in queries if q.reranked is not None
        ),
        baseline_end_to_end_latency=_latency_summary(
            q.baseline.end_to_end_ms for q in queries if q.baseline is not None
        ),
        reranked_end_to_end_latency=_latency_summary(
            q.reranked.end_to_end_ms for q in queries if q.reranked is not None
        ),
    )


def _run_query(
    query: BenchmarkQuery,
    candidate_provider: CandidateProvider,
    reranker: RerankerProvider,
    config: PairedRunConfig,
    clock: _RunClock,
    chunk_documents: dict[UUID, UUID],
) -> QueryResult:
    request = HybridSearchRequest(
        question=query.question,
        top_k=config.candidate_top_k,
        semantic_top_k=config.semantic_top_k,
        lexical_top_k=config.lexical_top_k,
    )
    started = clock.now()
    try:
        response = candidate_provider(
            request=request, filters=query.filters, rrf_k=config.rrf_k
        )
    except Exception:
        return QueryResult(
            query.query_id,
            query.judgment_status,
            retrieval_ms=clock.elapsed_ms(started),
            failure=FailureStage.RETRIEVAL,
        )
    retrieval_ms = clock.elapsed_ms(started)
    scope = set(query.filters.document_ids)
    if (
        not isinstance(response, HybridSearchResponse)
        or response.question != query.question
        or type(response.results) is not tuple
        or len(response.results) > request.top_k
        or any(
            not isinstance(item, HybridSearchResult)
            or item.chunk.document_id not in scope
            or chunk_documents.get(item.chunk.chunk_id) != item.chunk.document_id
            for item in response.results
        )
    ):
        return QueryResult(
            query.query_id,
            query.judgment_status,
            retrieval_ms=retrieval_ms,
            failure=FailureStage.CANDIDATE_POOL,
        )
    pool = response.results

    started = clock.now()
    baseline_response = passthrough_rerank_hybrid_results(
        question=query.question, candidates=pool, top_k=TOP_K
    )
    baseline_ms = retrieval_ms + clock.elapsed_ms(started)

    started = clock.now()
    try:
        reranked_response = rerank_hybrid_results(
            question=query.question, candidates=pool, provider=reranker, top_k=TOP_K
        )
    except Exception:
        reranked_response = None
    rerank_stage_ms = clock.elapsed_ms(started)

    case = EvaluationDatasetCase(
        case_id=query.query_id,
        question=query.question,
        expected_chunk_ids=query.expected_chunk_ids,
        relevance_grades=dict(query.relevance_grades),
    )
    baseline = _score_arm(case, baseline_response, baseline_ms)
    reranked = (
        _score_arm(case, reranked_response, retrieval_ms + rerank_stage_ms)
        if reranked_response is not None
        else None
    )
    return QueryResult(
        query_id=query.query_id,
        judgment_status=query.judgment_status,
        candidates=tuple(RankedChunk(item.chunk.chunk_id, item.rank) for item in pool),
        retrieval_ms=retrieval_ms,
        reranking_ms=rerank_stage_ms if pool else None,
        baseline=baseline,
        reranked=reranked,
        delta=_quality_delta(baseline.quality, reranked.quality) if reranked else None,
        end_to_end_delta_ms=reranked.end_to_end_ms - baseline_ms if reranked else None,
        failure=FailureStage.RERANKING if reranked_response is None else None,
    )


def _score_arm(
    case: EvaluationDatasetCase, response: RerankedSearchResponse, duration_ms: float
) -> ArmResult:
    results = tuple(
        RankedChunk(item.hybrid_result.chunk.chunk_id, item.rank)
        for item in response.results[:TOP_K]
    )
    metrics = evaluate_retrieval_quality(
        case=case,
        retrieved_chunk_ids=tuple(item.chunk_id for item in results),
        retrieved_source_document_ids=(),
        k=TOP_K,
    )
    return ArmResult(
        results,
        QualityAtFive(metrics.recall, metrics.reciprocal_rank, metrics.ndcg),
        duration_ms,
    )


def _quality_delta(baseline: QualityAtFive, reranked: QualityAtFive) -> QualityAtFive:
    ndcg = (
        reranked.ndcg_at_5 - baseline.ndcg_at_5
        if reranked.ndcg_at_5 is not None and baseline.ndcg_at_5 is not None
        else None
    )
    return QualityAtFive(
        reranked.recall_at_5 - baseline.recall_at_5,
        reranked.mrr_at_5 - baseline.mrr_at_5,
        ndcg,
    )


def _quality_summary(values: tuple[QualityAtFive, ...]) -> QualitySummary:
    return QualitySummary(
        _metric_mean(item.recall_at_5 for item in values),
        _metric_mean(item.mrr_at_5 for item in values),
        _metric_mean(item.ndcg_at_5 for item in values),
    )


def _metric_mean(values: Iterable[float | None]) -> MetricMean:
    samples = tuple(value for value in values if value is not None)
    return MetricMean(len(samples), mean(samples) if samples else None)


def _latency_summary(values: Iterable[float | None]) -> LatencyPercentiles:
    samples = tuple(value for value in values if value is not None)
    if not samples:
        return LatencyPercentiles(0, None, None)
    summary = summarize_latency_values(samples)
    return LatencyPercentiles(summary.count, summary.p50_ms, summary.p95_ms)
