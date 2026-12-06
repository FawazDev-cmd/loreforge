"""Latency summary helpers."""

from math import ceil
from statistics import mean

from loreforge.observability.models import LatencySummary, RequestTrace
from loreforge.observability.recorder import InMemoryMetricsRecorder


def summarize_latencies(traces: tuple[RequestTrace, ...]) -> LatencySummary:
    """Summarize request latencies with nearest-rank percentiles."""
    if not traces:
        msg = "traces must contain at least one trace"
        raise ValueError(msg)
    return summarize_latency_values(tuple(trace.duration_ms for trace in traces))


def summarize_latency_values(values: tuple[float, ...]) -> LatencySummary:
    """Summarize measured milliseconds with nearest-rank percentiles."""
    if not values:
        msg = "values must contain at least one latency"
        raise ValueError(msg)
    sorted_values = tuple(sorted(values))
    return LatencySummary(
        count=len(values),
        minimum_ms=float(sorted_values[0]),
        maximum_ms=float(sorted_values[-1]),
        mean_ms=float(mean(values)),
        p50_ms=_nearest_rank(sorted_values, 0.50),
        p95_ms=_nearest_rank(sorted_values, 0.95),
    )


def summarize_operation(
    *,
    recorder: InMemoryMetricsRecorder,
    operation: str,
    success: bool | None = None,
) -> LatencySummary:
    """Summarize recorded traces for one operation and optional status."""
    traces = recorder.filter(operation=operation, success=success)
    if not traces:
        msg = "no traces match the requested operation"
        raise ValueError(msg)
    return summarize_latencies(traces)


def _nearest_rank(sorted_values: tuple[float, ...], percentile: float) -> float:
    rank = ceil(percentile * len(sorted_values))
    index = max(0, rank - 1)
    return float(sorted_values[index])
