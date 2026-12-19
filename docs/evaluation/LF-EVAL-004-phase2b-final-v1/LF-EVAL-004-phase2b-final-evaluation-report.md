# LF-EVAL-004 Phase 2B — Final Evaluation Report

**Status:** Final evaluation evidence

**Date:** 2026-12-19

**Scope:** LoreForge retrieval subsystem; 32-query paired baseline-versus-CrossEncoder benchmark

## Executive summary

The approved 32-query evaluation does not support enabling CrossEncoder reranking by default. With the same frozen ten-item candidate pool, reranking slightly reduced Recall@5, reduced MRR@5 by 2.865 percentage points, and reduced nDCG@5 by 2.394 percentage points. It also added 12,950 ms median reranking latency and increased median end-to-end retrieval latency from 212 ms to 13,184 ms.

The engineering recommendation is to keep CrossEncoder reranking disabled by default while retaining an explicit opt-in for deployments or query classes that can justify the latency and have independently demonstrated benefit. This report documents the retrieval subsystem only; it is not a full application end-to-end quality or latency evaluation.

## Objective and hypothesis

The objective was to measure whether CrossEncoder reranking improves the quality of LoreForge's final five retrieved chunks when applied to the same hybrid retrieval candidates.

The pre-measurement hypothesis was that reranking could improve ordering of relevant chunks at the final cutoff without changing candidate recall. The paired design held the candidate pool constant, so any quality difference is attributable to the ranking stage under this configuration.

## Evidence and reproducibility

The benchmark and validation artifacts were read and verified before this document was written:

| Evidence | Path | SHA-256 |
|---|---|---|
| Validated 32-query result | `C:\Users\FAWAZ\LoreForge-Evals\LF-EVAL-004-phase2b-32-benchmark-v2\paired-benchmark.json` | `6537bd03497174a6b0e8d49db061b5a3ece1fdbba6876db0440b516335db4b61` |
| Validation report | `C:\Users\FAWAZ\LoreForge-Evals\LF-EVAL-004-phase2b-32-benchmark-v2\validation-report.json` | `8531050b0895f88479740a86ccad89d76d0a7ca8c3e32f49b1868b5ac561d78a` |
| Frozen approved dataset | `C:\Users\FAWAZ\LoreForge-Evals\LF-EVAL-004-phase2b-approved-32-v1\queries-32-approved.json` | `4b1ebe9a400c7690e9f6fbdb0645968559ebf5c1729f754eee0867325e61bb96` |
| Historical eight-query result | `C:\Users\FAWAZ\LoreForge-Evals\LF-EVAL-004-phase2b-eight-reviewed-v3\paired-benchmark.json` | `5d76cf8e16fd3dcb60f84953f87a8292dde809c22bc51facc6bc9a7b26e93d7b` |

The original preserved partial JSON has the same SHA-256 as the final result and was not overwritten:

```text
C:\Users\FAWAZ\LoreForge-Evals\LF-EVAL-004-phase2b-32-benchmark-v2\paired.stdout.json.partial
SHA-256: 6537bd03497174a6b0e8d49db061b5a3ece1fdbba6876db0440b516335db4b61
```

Pinned input and model provenance recorded by the result:

| Artifact | Revision or digest |
|---|---|
| Corpus snapshot | `lf-eval-001-acme-pilot-v1` |
| Corpus manifest | `f0af4fd6ad566d326bf57b93697958f76477936952374268b6844c6af32ec9a1` |
| SQLite database | `9f276f4737e1a70f060e8a9a5ee70f9f4944568cc000c5bbe708ef2f73294a60` |
| Embedding model | `sentence-transformers/all-MiniLM-L6-v2`, revision `1110a243fdf4706b3f48f1d95db1a4f5529b4d41` |
| Embedding artifact tree | `1403fb7c0dc42e3a7c7dcb623eceb05020f0cdad555405789e88b5bb2f9c90bd` |
| Reranker model | `cross-encoder/ms-marco-MiniLM-L6-v2`, revision `233902d25c440f23af6f7d6e94d2946bac0bee0a` |
| Reranker artifact tree | `2dc7bfd8bc221c23d4197c0731c865869baac2e34e7c939bdc148217dae5fdd0` |

## Dataset and relevance judgments

The frozen dataset contains 32 owner-approved Acme evaluation queries over five documents and 52 corpus chunks. All 32 records are marked `judged`; the result contains no skipped queries, no unjudged cases, no verified-no-evidence cases, and no stage failures.

Each query includes expected chunk IDs and optional graded relevance values. Quality was evaluated at the final cutoff of five using the frozen judgments. The validation independently matched all query IDs and recomputed the recorded aggregate quality metrics from the ranked result IDs.

## Pipelines

Both arms used the existing durable SQLite hybrid retrieval path:

1. Retrieve up to 10 semantic and 10 lexical results.
2. Fuse and deduplicate with Reciprocal Rank Fusion using `rrf_k = 60`.
3. Preserve one validated ten-item candidate tuple per query.

The baseline arm passed that tuple through in fused order and retained the first five chunks. The reranked arm scored the same ten candidates with the pinned CrossEncoder and retained its top five. Thus, the comparison evaluates final ordering on identical candidate pools; it does not compare two independently retrieved pools.

## Experimental controls and methodology

| Control | Value |
|---|---|
| Device | CPU |
| Torch threads | 1 |
| Inter-op threads | 1 |
| OMP/MKL threads | 1 / 1 |
| Model batch size | 8 |
| Semantic / lexical / candidate depth | 10 / 10 / 10 |
| RRF constant | 60 |
| Final cutoff | 5 |
| Model loading | Local files only |
| Candidate pools | One shared pool per query |
| Query records | 32 of 32 completed |

Reported retrieval latency covers the benchmark's durable SQLite retrieval stage. Reranking latency covers the CrossEncoder stage. Baseline and reranked end-to-end values are the benchmark arm totals. These are retrieval-subsystem measurements, not full application request timings: generation, prompt construction, citation enforcement, HTTP transport, frontend behavior, and production database deployment were not measured.

## Aggregate quality results

Values are means over 32 completed judged queries. Delta is reranked minus baseline.

| Arm | Recall@5 | MRR@5 | nDCG@5 |
|---|---:|---:|---:|
| Baseline hybrid | 0.942857 | 0.940104 | 0.913503 |
| CrossEncoder reranked | 0.941295 | 0.911458 | 0.889559 |
| Delta | -0.001563 | -0.028646 | -0.023945 |

The validation report's independent recomputation matched the recorded values. In percentage-point terms, reranking changed Recall@5 by -0.156 points, MRR@5 by -2.865 points, and nDCG@5 by -2.394 points.

## Latency results

All values are milliseconds; p50 and p95 use the benchmark's nearest-rank summaries.

| Measurement | Count | p50 | p95 |
|---|---:|---:|---:|
| Hybrid retrieval | 32 | 211.935 | 543.818 |
| CrossEncoder reranking | 32 | 12,950.420 | 19,847.671 |
| Baseline end-to-end arm | 32 | 212.022 | 543.948 |
| Reranked end-to-end arm | 32 | 13,183.979 | 20,377.905 |

Reranking was slower than baseline for all 32 queries. The recorded per-query end-to-end overhead ranged from 10,280.0 ms to 28,038.2 ms.

## Per-query improvements and regressions

The table reports reranked minus baseline. `ΔE2E` is the additional end-to-end arm time in milliseconds. Zero values mean the metric was unchanged at the recorded precision.

| Query | ΔRecall@5 | ΔMRR@5 | ΔnDCG@5 | ΔE2E (ms) |
|---|---:|---:|---:|---:|
| ACME-P01 | -0.250 | +0.000 | -0.447 | +28038.2 |
| ACME-P02 | +0.000 | +0.000 | -0.023 | +19736.5 |
| ACME-P03 | +0.000 | +0.000 | +0.000 | +12950.3 |
| ACME-P04 | +0.000 | +0.000 | +0.032 | +15020.9 |
| ACME-P05 | +0.200 | +0.000 | +0.051 | +13554.4 |
| ACME-P06 | +0.000 | +0.000 | +0.000 | +10645.9 |
| ACME-P07 | +0.000 | +0.000 | +0.023 | +15819.1 |
| ACME-P08 | +0.000 | +0.000 | -0.003 | +12279.4 |
| ACME-P09 | +0.000 | +0.000 | +0.000 | +11605.1 |
| ACME-P10 | +0.000 | +0.000 | +0.103 | +11192.9 |
| ACME-P11 | +0.000 | +0.000 | +0.000 | +19443.0 |
| ACME-P12 | +0.000 | +0.000 | +0.000 | +15419.3 |
| ACME-P13 | +0.000 | +0.500 | +0.369 | +12031.5 |
| ACME-P14 | +0.000 | +0.000 | +0.000 | +18784.1 |
| ACME-P15 | +0.000 | +0.000 | +0.000 | +11009.6 |
| ACME-P16 | +0.000 | +0.000 | +0.000 | +11060.7 |
| ACME-P17 | +0.000 | +0.000 | +0.000 | +11212.1 |
| ACME-P18 | +0.000 | +0.000 | +0.000 | +10533.5 |
| ACME-P19 | +0.000 | +0.000 | +0.000 | +11904.5 |
| ACME-P20 | +0.000 | +0.000 | +0.000 | +16672.4 |
| ACME-P21 | +0.000 | +0.000 | +0.000 | +12971.8 |
| ACME-P22 | +0.000 | +0.000 | +0.000 | +10280.0 |
| ACME-P23 | +0.000 | -0.500 | -0.369 | +12513.1 |
| ACME-P24 | +0.000 | +0.000 | +0.166 | +13221.0 |
| ACME-P25 | +0.000 | +0.250 | +0.200 | +19847.4 |
| ACME-P26 | +0.000 | +0.000 | +0.000 | +14229.4 |
| ACME-P27 | +0.000 | +0.000 | +0.000 | +11392.8 |
| ACME-P28 | +0.000 | +0.000 | +0.000 | +11634.2 |
| ACME-P29 | +0.000 | -0.500 | -0.369 | +12850.7 |
| ACME-P30 | +0.000 | +0.000 | +0.000 | +13041.1 |
| ACME-P31 | +0.000 | +0.000 | +0.000 | +16599.5 |
| ACME-P32 | +0.000 | -0.667 | -0.500 | +16197.1 |

Recall improved on one query and regressed on one. MRR improved on two and regressed on three. nDCG improved on seven and regressed on six; the remaining queries were unchanged. Aggregate results remain negative because the regressions were larger than the improvements.

## Comparison with the eight-query pilot

The historical pilot used eight queries and the same paired design. Its result SHA-256 is recorded above.

### Quality

| Run | Arm | Recall@5 | MRR@5 | nDCG@5 |
|---|---|---:|---:|---:|
| Eight-query pilot | Baseline | 0.771429 | 0.916667 | 0.882723 |
| Eight-query pilot | Reranked | 0.765179 | 0.916667 | 0.836912 |
| Eight-query pilot | Delta | -0.006250 | 0.000000 | -0.045811 |
| 32-query final | Baseline | 0.942857 | 0.940104 | 0.913503 |
| 32-query final | Reranked | 0.941295 | 0.911458 | 0.889559 |
| 32-query final | Delta | -0.001563 | -0.028646 | -0.023945 |

The larger approved set does not reverse the pilot's central conclusion: reranking does not improve aggregate retrieval quality under this configuration.

### Latency

| Run | Retrieval p50 / p95 | Reranking p50 / p95 | Baseline E2E p50 / p95 | Reranked E2E p50 / p95 |
|---|---:|---:|---:|---:|
| Eight-query pilot | 1,157.251 / 1,230.791 ms | 30,088.316 / 39,711.556 ms | 1,157.428 / 1,231.114 ms | 31,245.567 / 40,886.849 ms |
| 32-query final | 211.935 / 543.818 ms | 12,950.420 / 19,847.671 ms | 212.022 / 543.948 ms | 13,183.979 / 20,377.905 ms |

The absolute latency differs between runs, so the latency values should be interpreted as measurements of their respective pinned local executions rather than as a general production capacity estimate. Both runs show a large reranking cost relative to retrieval.

## Execution-status anomaly

The PowerShell runner preserved a valid complete result but recorded:

```text
status: process-failed
exit_code: null
output_promoted: false
```

The `exit-code.txt` file contains only a UTF-8 byte-order mark and no numeric exit code. The benchmark result contains all 32 query records, complete aggregates, and valid serialized JSON, and the independent validation passed. This supports the conclusion that inference, aggregation, serialization, and output writing completed, but it does not establish a successful child-process exit status. The missing exit code is therefore documented as an execution-wrapper limitation, not converted into a fabricated success code.

## Limitations and threats to validity

- This is a single 32-query pass over one approved corpus snapshot. It provides no confidence interval or repeated-run variance estimate.
- The dataset is owner-approved and graded, but the result does not establish that it represents all production query intents or traffic distributions.
- The experiment measures the retrieval subsystem and excludes answer generation, citations, API transport, frontend behavior, and production database/network effects.
- Latency was measured on the recorded local CPU/SQLite environment. It is not a service-level capacity or user-perceived latency guarantee.
- Only the pinned embedding model, CrossEncoder model, batch size, and ranking configuration were tested.
- The repository runtime metadata records `git_dirty: true`; the code revision is recorded in the result, but unrelated uncommitted changes existed in the checkout.
- The missing process exit code weakens the execution-status provenance even though the output content and all integrity checks are valid.
- The eight-query comparison is useful historical context but is too small to serve as an independent statistical replication.

## Engineering recommendation

Keep CrossEncoder reranking disabled by default for the LoreForge retrieval path. Retain an explicit opt-in so a deployment can enable it for a documented query class or workload with a separate latency budget and quality acceptance test.

The recommendation is based on the 32-query paired evidence: lower aggregate Recall@5, MRR@5, and nDCG@5, plus approximately 12.95 seconds median reranking latency. The default should be revisited only after a larger, representative, independently reviewed evaluation demonstrates a predeclared quality improvement that justifies the added latency.

## Remaining implementation tasks

1. Record the decision in the architecture decision log without changing production configuration in this documentation change.
2. Confirm that the existing reranking feature flag or request-level option remains an explicit opt-in and is covered by configuration tests.
3. Add production observability for reranking enablement, reranker latency, failures, and quality/feedback proxies before any opt-in rollout.
4. If reranking is reconsidered as a default, define a larger representative evaluation, repeated-run protocol, latency budget, and acceptance thresholds before implementation.
