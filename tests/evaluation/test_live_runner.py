from dataclasses import replace
from itertools import count
from json import dumps, loads
from math import inf, log2, nan
from pathlib import Path
from uuid import UUID

import pytest

from loreforge.documents.models import DocumentChunk, DocumentSource
from loreforge.evaluation import live_runner
from loreforge.evaluation.live_dataset import (
    BenchmarkDataset,
    JudgmentStatus,
    load_benchmark_dataset,
    load_corpus_manifest,
)
from loreforge.evaluation.live_runner import (
    FailureStage,
    LatencyPercentiles,
    MetricMean,
    PairedRunConfig,
    QualityAtFive,
    RankedChunk,
    run_paired_benchmark,
)
from loreforge.observability.summaries import summarize_latency_values
from loreforge.reranking.models import (
    RerankedSearchResponse,
    RerankingRequest,
    RerankingScore,
)
from loreforge.reranking.provider import RerankerProvider
from loreforge.retrieval.filters import RetrievalFilter
from loreforge.retrieval.hybrid_models import (
    HybridSearchRequest,
    HybridSearchResponse,
    HybridSearchResult,
    RetrievalContribution,
)

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "evaluation"
EXTRA_CHUNKS = tuple(UUID(int=value) for value in range(1, 6))


class ControlledRetrieval:
    def __init__(self, replies: tuple[HybridSearchResponse | Exception, ...]) -> None:
        self.replies = iter(replies)
        self.calls: list[tuple[HybridSearchRequest, RetrievalFilter, int]] = []

    def __call__(
        self, *, request: HybridSearchRequest, filters: RetrievalFilter, rrf_k: int
    ) -> HybridSearchResponse:
        self.calls.append((request, filters, rrf_k))
        reply = next(self.replies)
        if isinstance(reply, Exception):
            raise reply
        return reply


class ControlledReranker:
    def __init__(self, scores: dict[UUID, float] | Exception | None = None) -> None:
        self.scores = scores
        self.calls: list[tuple[RerankingRequest, ...]] = []

    def score(
        self, requests: tuple[RerankingRequest, ...]
    ) -> tuple[RerankingScore, ...]:
        self.calls.append(requests)
        if isinstance(self.scores, Exception):
            raise self.scores
        scores = self.scores or {}
        return tuple(
            RerankingScore(request.item_id, scores.get(request.item_id, 0.0))
            for request in requests
        )


class TestClock:
    __test__ = False

    def __init__(self, readings: tuple[float, ...] | None = None) -> None:
        self.readings = count() if readings is None else iter(readings)

    def now(self) -> float:
        return float(next(self.readings))


@pytest.fixture
def dataset(tmp_path: Path) -> BenchmarkDataset:
    raw_manifest = loads(
        (FIXTURES / "live_corpus_manifest.json").read_text(encoding="utf-8")
    )
    raw_manifest["documents"][0]["chunks"].extend(
        {"chunk_id": str(chunk_id), "text_sha256": "a" * 64}
        for chunk_id in EXTRA_CHUNKS
    )
    manifest_path = tmp_path / "manifest.json"
    manifest_path.write_text(dumps(raw_manifest), encoding="utf-8")
    raw_dataset = loads((FIXTURES / "live_dataset.json").read_text(encoding="utf-8"))
    raw_dataset["corpus_manifest_sha256"] = load_corpus_manifest(
        manifest_path
    ).manifest_sha256
    dataset_path = tmp_path / "dataset.json"
    dataset_path.write_text(dumps(raw_dataset), encoding="utf-8")
    return load_benchmark_dataset(dataset_path, manifest_path)


def test_one_pool_promotes_a_relevant_chunk_from_rank_six(
    dataset: BenchmarkDataset,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    query = dataset.queries[0]
    relevant = query.expected_chunk_ids[0]
    pool = EXTRA_CHUNKS + (relevant,)
    response = _response(dataset, 0, pool)
    retrieval = ControlledRetrieval((response,))
    reranker = ControlledReranker({relevant: 1.0})
    selections: list[tuple[HybridSearchResult, ...]] = []
    select = live_runner.passthrough_rerank_hybrid_results
    rerank = live_runner.rerank_hybrid_results

    def observe_selection(
        *, question: str, candidates: tuple[HybridSearchResult, ...], top_k: int
    ) -> RerankedSearchResponse:
        selections.append(candidates)
        return select(question=question, candidates=candidates, top_k=top_k)

    def observe_rerank(
        *,
        question: str,
        candidates: tuple[HybridSearchResult, ...],
        provider: RerankerProvider,
        top_k: int,
    ) -> RerankedSearchResponse:
        selections.append(candidates)
        return rerank(
            question=question, candidates=candidates, provider=provider, top_k=top_k
        )

    monkeypatch.setattr(
        live_runner, "passthrough_rerank_hybrid_results", observe_selection
    )
    monkeypatch.setattr(live_runner, "rerank_hybrid_results", observe_rerank)
    config = PairedRunConfig(
        semantic_top_k=7, lexical_top_k=8, candidate_top_k=9, rrf_k=17
    )

    report = run_paired_benchmark(
        dataset=replace(dataset, queries=(query,)),
        candidate_provider=retrieval,
        reranker=reranker,
        config=config,
        clock=TestClock(),
    )

    (result,) = report.queries
    assert retrieval.calls == [
        (HybridSearchRequest(query.question, 9, 7, 8), query.filters, 17)
    ]
    baseline_pool, reranked_pool = selections
    assert baseline_pool is reranked_pool is response.results
    (rerank_requests,) = reranker.calls
    assert tuple(item.item_id for item in rerank_requests) == pool
    assert all(
        item.query == query.question and item.passage == "Synthetic passage."
        for item in rerank_requests
    )
    assert result.candidates == tuple(
        RankedChunk(item, rank) for rank, item in enumerate(pool, 1)
    )
    assert result.baseline and result.reranked
    assert result.baseline.results == result.candidates[:5]
    assert result.reranked.results == tuple(
        RankedChunk(item, rank)
        for rank, item in enumerate((relevant,) + EXTRA_CHUNKS[:4], 1)
    )
    assert result.baseline.quality == QualityAtFive(0.0, 0.0, 0.0)
    assert result.reranked.quality == result.delta == QualityAtFive(1.0, 1.0, 1.0)
    assert report.top_k == 5 and report.config == config
    assert report.snapshot_id == dataset.corpus.snapshot_id
    assert report.corpus_manifest_sha256 == dataset.corpus.manifest_sha256


def test_reranking_can_drop_relevant_chunk_below_cutoff(
    dataset: BenchmarkDataset,
) -> None:
    query = dataset.queries[0]
    relevant = query.expected_chunk_ids[0]
    report = run_paired_benchmark(
        dataset=replace(dataset, queries=(query,)),
        candidate_provider=ControlledRetrieval(
            (_response(dataset, 0, (relevant,) + EXTRA_CHUNKS),)
        ),
        reranker=ControlledReranker({relevant: -1.0}),
        clock=TestClock(),
    )

    (result,) = report.queries
    assert result.baseline and result.reranked
    assert result.baseline.quality == QualityAtFive(1.0, 1.0, 1.0)
    assert result.reranked.quality == QualityAtFive(0.0, 0.0, 0.0)
    assert result.delta == QualityAtFive(-1.0, -1.0, -1.0)


def test_ties_preserve_hybrid_order_and_graded_score_at_rank_two(
    dataset: BenchmarkDataset,
) -> None:
    query = dataset.queries[0]
    relevant = query.expected_chunk_ids[0]
    report = run_paired_benchmark(
        dataset=replace(dataset, queries=(query,)),
        candidate_provider=ControlledRetrieval(
            (_response(dataset, 0, (EXTRA_CHUNKS[0], relevant)),)
        ),
        reranker=ControlledReranker(),
        clock=TestClock(),
    )

    (result,) = report.queries
    assert result.baseline and result.reranked
    assert result.reranked.results == result.baseline.results
    assert result.reranked.quality == QualityAtFive(1.0, 0.5, 1 / log2(3))
    assert result.delta == QualityAtFive(0.0, 0.0, 0.0)


def test_only_judged_queries_run_and_sample_counts_are_per_metric(
    dataset: BenchmarkDataset,
) -> None:
    graded, binary, *_ = dataset.queries
    retrieval = ControlledRetrieval(
        (
            _response(dataset, 0, graded.expected_chunk_ids),
            _response(dataset, 1, binary.expected_chunk_ids),
        )
    )
    report = run_paired_benchmark(
        dataset=dataset,
        candidate_provider=retrieval,
        reranker=ControlledReranker(),
        clock=TestClock((0, 2, 2, 5, 5, 14, 20, 24, 24, 25, 25, 32)),
    )

    assert len(retrieval.calls) == 2
    assert report.unjudged_count == report.no_evidence_count == 1
    assert report.queries[2].judgment_status is JudgmentStatus.UNJUDGED
    assert report.queries[3].judgment_status is JudgmentStatus.NO_EVIDENCE
    for skipped in report.queries[2:]:
        assert skipped.candidates is skipped.baseline is skipped.reranked is None
        assert skipped.failure is skipped.retrieval_ms is None
    assert report.queries[1].delta == QualityAtFive(0.0, 0.0, None)
    assert report.baseline_quality == report.reranked_quality
    assert report.baseline_quality.recall_at_5 == MetricMean(2, 1.0)
    assert report.baseline_quality.mrr_at_5 == MetricMean(2, 1.0)
    assert report.baseline_quality.ndcg_at_5 == MetricMean(1, 1.0)
    assert report.quality_delta.ndcg_at_5 == MetricMean(1, 0.0)
    assert report.retrieval_latency == LatencyPercentiles(2, 2000.0, 4000.0)
    assert report.reranking_latency == LatencyPercentiles(2, 7000.0, 9000.0)
    assert report.baseline_end_to_end_latency == LatencyPercentiles(2, 5000.0, 5000.0)
    assert report.reranked_end_to_end_latency == LatencyPercentiles(2, 11000.0, 11000.0)
    assert report.queries[0].end_to_end_delta_ms == 6000.0


def test_multiple_grades_use_all_judgments_for_the_ideal_ranking(
    dataset: BenchmarkDataset,
) -> None:
    first = dataset.queries[0]
    best = first.expected_chunk_ids[0]
    other = EXTRA_CHUNKS[0]
    query = replace(
        first, expected_chunk_ids=(best, other), relevance_grades={best: 3, other: 1}
    )
    x, y, z, w = EXTRA_CHUNKS[1:]
    report = run_paired_benchmark(
        dataset=replace(dataset, queries=(query,)),
        candidate_provider=ControlledRetrieval(
            (_response(dataset, 0, (x, best, y, z, w, other)),)
        ),
        reranker=ControlledReranker({other: 1.0}),
        clock=TestClock(),
    )

    (result,) = report.queries
    assert result.baseline and result.reranked and result.delta
    ideal = 7.0 + 1.0 / log2(3)
    baseline_ndcg = (7.0 / log2(3)) / ideal
    reranked_ndcg = (1.0 + 7.0 / log2(4)) / ideal
    assert (
        result.baseline.quality.recall_at_5 == result.baseline.quality.mrr_at_5 == 0.5
    )
    assert (
        result.reranked.quality.recall_at_5 == result.reranked.quality.mrr_at_5 == 1.0
    )
    assert result.baseline.quality.ndcg_at_5 == pytest.approx(baseline_ndcg)
    assert result.reranked.quality.ndcg_at_5 == pytest.approx(reranked_ndcg)
    assert result.delta.recall_at_5 == result.delta.mrr_at_5 == 0.5
    assert result.delta.ndcg_at_5 == pytest.approx(reranked_ndcg - baseline_ndcg)


def test_empty_pool_is_zero_quality_without_reranker_latency(
    dataset: BenchmarkDataset,
) -> None:
    query = dataset.queries[0]
    reranker = ControlledReranker()
    report = run_paired_benchmark(
        dataset=replace(dataset, queries=(query,)),
        candidate_provider=ControlledRetrieval((_response(dataset, 0, ()),)),
        reranker=reranker,
        clock=TestClock(),
    )

    (result,) = report.queries
    assert result.candidates == () and result.failure is None
    assert result.baseline and result.reranked
    assert (
        result.baseline.quality
        == result.reranked.quality
        == QualityAtFive(0.0, 0.0, 0.0)
    )
    assert reranker.calls == [] and result.reranking_ms is None
    assert report.reranking_latency == LatencyPercentiles(0, None, None)
    assert report.reranked_end_to_end_latency == LatencyPercentiles(1, 2000.0, 2000.0)


def test_all_queries_skipped_return_empty_summaries(dataset: BenchmarkDataset) -> None:
    report = run_paired_benchmark(
        dataset=replace(dataset, queries=dataset.queries[2:]),
        candidate_provider=ControlledRetrieval(()),
        reranker=ControlledReranker(),
        clock=TestClock(()),
    )

    assert report.baseline_quality.recall_at_5 == MetricMean(0, None)
    assert report.reranked_quality.ndcg_at_5 == MetricMean(0, None)
    assert report.retrieval_latency == LatencyPercentiles(0, None, None)


def test_retrieval_failure_keeps_later_query_and_sanitizes_error(
    dataset: BenchmarkDataset,
) -> None:
    retrieval = ControlledRetrieval(
        (
            RuntimeError("sensitive provider details"),
            _response(dataset, 1, dataset.queries[1].expected_chunk_ids),
        )
    )
    reranker = ControlledReranker()
    report = run_paired_benchmark(
        dataset=dataset,
        candidate_provider=retrieval,
        reranker=reranker,
        clock=TestClock(),
    )

    failed = report.queries[0]
    assert failed.failure is FailureStage.RETRIEVAL and failed.retrieval_ms == 1000.0
    assert failed.baseline is failed.reranked is failed.delta is None
    assert len(retrieval.calls) == 2 and len(reranker.calls) == 1
    assert report.failure_counts[FailureStage.RETRIEVAL] == 1
    assert (
        report.retrieval_latency.count == report.baseline_quality.recall_at_5.count == 1
    )
    assert "sensitive provider details" not in repr(report)


def test_reranking_failure_preserves_baseline_but_excludes_unpaired_quality(
    dataset: BenchmarkDataset,
) -> None:
    query = dataset.queries[0]
    report = run_paired_benchmark(
        dataset=replace(dataset, queries=dataset.queries[:2]),
        candidate_provider=ControlledRetrieval(
            (_response(dataset, 0, query.expected_chunk_ids), _response(dataset, 1, ()))
        ),
        reranker=ControlledReranker(RuntimeError("sensitive reranker details")),
        clock=TestClock(),
    )

    result, completed = report.queries
    assert result.failure is FailureStage.RERANKING and result.reranking_ms == 1000.0
    assert result.baseline and result.baseline.quality == QualityAtFive(1.0, 1.0, 1.0)
    assert result.reranked is result.delta is result.end_to_end_delta_ms is None
    assert completed.delta == QualityAtFive(0.0, 0.0, None)
    assert report.baseline_quality == report.reranked_quality
    assert report.baseline_quality.recall_at_5 == MetricMean(1, 0.0)
    assert report.baseline_quality.ndcg_at_5 == MetricMean(0, None)
    assert report.failure_counts[FailureStage.RERANKING] == 1
    assert (
        report.retrieval_latency.count == report.baseline_end_to_end_latency.count == 2
    )
    assert report.reranked_end_to_end_latency.count == 1
    assert report.reranking_latency.count == 0
    assert "sensitive reranker details" not in repr(report)


def test_malformed_reranker_batch_is_a_failed_arm(dataset: BenchmarkDataset) -> None:
    class MissingScores:
        def score(
            self, requests: tuple[RerankingRequest, ...]
        ) -> tuple[RerankingScore, ...]:
            return ()

    query = dataset.queries[0]
    report = run_paired_benchmark(
        dataset=replace(dataset, queries=(query,)),
        candidate_provider=ControlledRetrieval(
            (_response(dataset, 0, query.expected_chunk_ids),)
        ),
        reranker=MissingScores(),
        clock=TestClock(),
    )

    (result,) = report.queries
    assert result.failure is FailureStage.RERANKING
    assert result.baseline is not None and result.reranked is None


@pytest.mark.parametrize(
    "failure", ("wrong question", "outside scope", "unknown chunk", "too many")
)
def test_invalid_candidate_pool_does_not_reach_either_arm(
    dataset: BenchmarkDataset, failure: str
) -> None:
    query = dataset.queries[0]
    response = _response(dataset, 0, EXTRA_CHUNKS)
    config = PairedRunConfig()
    if failure == "wrong question":
        response = replace(response, question="Another question?")
    elif failure == "outside scope":
        response = _response(dataset, 0, dataset.queries[1].expected_chunk_ids)
    elif failure == "unknown chunk":
        item = response.results[0]
        response = replace(
            response,
            results=(replace(item, chunk=replace(item.chunk, chunk_id=UUID(int=100))),),
        )
    else:
        config = PairedRunConfig(candidate_top_k=4)
    reranker = ControlledReranker()
    report = run_paired_benchmark(
        dataset=replace(dataset, queries=(query,)),
        candidate_provider=ControlledRetrieval((response,)),
        reranker=reranker,
        config=config,
        clock=TestClock(),
    )

    (result,) = report.queries
    assert result.failure is FailureStage.CANDIDATE_POOL
    assert result.candidates is result.baseline is result.reranked is None
    assert result.retrieval_ms == 1000.0
    assert not reranker.calls and report.retrieval_latency.count == 0


@pytest.mark.parametrize("settings", ({"semantic_top_k": False}, {"rrf_k": 0}))
def test_run_configuration_requires_positive_integer_depths(
    settings: dict[str, int],
) -> None:
    with pytest.raises(ValueError, match="positive integer"):
        PairedRunConfig(**settings)


@pytest.mark.parametrize(
    ("readings", "error"),
    [
        ((nan,), "nondecreasing times"),
        ((0, inf), "nondecreasing times"),
        ((1, 0), "nondecreasing times"),
        ((10, 11, 5, 6, 4, 5), "nondecreasing times"),
        ((0, 1, 1, 2, 2, 3, 1, 2, 2, 3, 3, 4), "nondecreasing times"),
        ((-1e308, 1e308), "stage duration must be finite"),
    ],
)
def test_invalid_clock_readings_cannot_produce_a_report(
    dataset: BenchmarkDataset, readings: tuple[float, ...], error: str
) -> None:
    with pytest.raises(ValueError, match=error):
        run_paired_benchmark(
            dataset=replace(dataset, queries=dataset.queries[:2]),
            candidate_provider=ControlledRetrieval(
                (_response(dataset, 0, ()), _response(dataset, 1, ()))
            ),
            reranker=ControlledReranker(),
            clock=TestClock(readings),
        )


@pytest.mark.parametrize("value", [1, 0.1])
def test_raw_latency_summary_handles_equal_samples(value: float) -> None:
    summary = summarize_latency_values((value, value, value))

    assert type(summary.mean_ms) is float
    assert summary.mean_ms == summary.minimum_ms == summary.maximum_ms == value
    assert summary.p50_ms == summary.p95_ms == value


def _response(
    dataset: BenchmarkDataset, query_index: int, ids: tuple[UUID, ...]
) -> HybridSearchResponse:
    documents = {
        chunk.chunk_id: doc.document_id
        for doc in dataset.corpus.documents
        for chunk in doc.chunks
    }
    return HybridSearchResponse(
        question=dataset.queries[query_index].question,
        results=tuple(
            HybridSearchResult(
                chunk=DocumentChunk(
                    chunk_id=chunk_id,
                    document_id=documents[chunk_id],
                    source=DocumentSource("synthetic.pdf", "application/pdf", 1),
                    page_number=1,
                    chunk_index=rank - 1,
                    text="Synthetic passage.",
                ),
                fused_score=1.0 / (60 + rank),
                rank=rank,
                contributions=(RetrievalContribution("semantic", rank, 1.0),),
            )
            for rank, chunk_id in enumerate(ids, 1)
        ),
    )
