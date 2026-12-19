# ADR: Keep CrossEncoder reranking disabled by default

- **ADR:** LF-EVAL-004 Phase 2B
- **Status:** Accepted; production implementation remains pending
- **Date:** 2026-12-19
- **Decision scope:** LoreForge retrieval subsystem

## Context

LoreForge supports an optional CrossEncoder stage that reranks the final hybrid retrieval candidates. The stage adds model inference after semantic/BM25 retrieval and RRF fusion. The architectural question was whether that stage should become the default ranking path.

The decision is based on the frozen, owner-approved 32-query paired benchmark. Both arms used the same ten-item candidate pool per query, the same pinned corpus and models, CPU-only execution, one thread, batch size 8, RRF constant 60, and final cutoff 5.

This ADR concerns retrieval ranking only. It does not claim to measure the full application path, generated-answer quality, citation correctness, API latency, or frontend performance.

## Decision

CrossEncoder reranking remains disabled by default.

The existing explicit opt-in remains the supported way to enable reranking for a deployment or query class. Enabling it requires an intentional configuration or request-level choice and an appropriate latency budget. This ADR does not itself change production configuration.

## Evidence

The validated 32-query result is:

```text
C:\Users\FAWAZ\LoreForge-Evals\LF-EVAL-004-phase2b-32-benchmark-v2\paired-benchmark.json
SHA-256: 6537bd03497174a6b0e8d49db061b5a3ece1fdbba6876db0440b516335db4b61
```

The validation report is:

```text
C:\Users\FAWAZ\LoreForge-Evals\LF-EVAL-004-phase2b-32-benchmark-v2\validation-report.json
SHA-256: 8531050b0895f88479740a86ccad89d76d0a7ca8c3e32f49b1868b5ac561d78a
```

The frozen dataset SHA-256 is `4b1ebe9a400c7690e9f6fbdb0645968559ebf5c1729f754eee0867325e61bb96`. The corpus manifest digest is `f0af4fd6ad566d326bf57b93697958f76477936952374268b6844c6af32ec9a1`, and the SQLite database SHA-256 is `9f276f4737e1a70f060e8a9a5ee70f9f4944568cc000c5bbe708ef2f73294a60`.

Pinned model provenance:

- Embedding: `sentence-transformers/all-MiniLM-L6-v2`, revision `1110a243fdf4706b3f48f1d95db1a4f5529b4d41`, tree SHA-256 `1403fb7c0dc42e3a7c7dcb623eceb05020f0cdad555405789e88b5bb2f9c90bd`.
- Reranker: `cross-encoder/ms-marco-MiniLM-L6-v2`, revision `233902d25c440f23af6f7d6e94d2946bac0bee0a`, tree SHA-256 `2dc7bfd8bc221c23d4197c0731c865869baac2e34e7c939bdc148217dae5fdd0`.

### Quality result

| Arm | Recall@5 | MRR@5 | nDCG@5 |
|---|---:|---:|---:|
| Baseline hybrid | 0.942857 | 0.940104 | 0.913503 |
| CrossEncoder reranked | 0.941295 | 0.911458 | 0.889559 |
| Reranked minus baseline | -0.001563 | -0.028646 | -0.023945 |

### Latency result

| Measurement | p50 | p95 |
|---|---:|---:|
| Hybrid retrieval | 211.935 ms | 543.818 ms |
| CrossEncoder reranking | 12,950.420 ms | 19,847.671 ms |
| Baseline end-to-end arm | 212.022 ms | 543.948 ms |
| Reranked end-to-end arm | 13,183.979 ms | 20,377.905 ms |

The reranked arm was slower for every query. The full per-query table is in [the final evaluation report](./LF-EVAL-004-phase2b-final-evaluation-report.md).

The historical eight-query result also showed a negative aggregate quality delta: Recall@5 `-0.006250`, MRR@5 `0.000000`, and nDCG@5 `-0.045811`. Its result SHA-256 is `5d76cf8e16fd3dcb60f84953f87a8292dde809c22bc51facc6bc9a7b26e93d7b`.

## Rationale

The reranker does not add candidate recall because both arms receive the same ten candidates. Under the tested model and CPU configuration, it also does not improve final ordering in aggregate. The measured quality regressions are paired against the exact same candidate pools, while the latency cost is material and consistent across all 32 queries.

The evidence therefore does not justify imposing CrossEncoder cost on every query. An opt-in preserves the capability for workloads that may have different relevance characteristics or latency budgets without making those costs universal.

## Consequences

### Positive

- Default retrieval stays on the lower-latency fused baseline.
- The measured quality regressions and reranker inference cost are avoided for ordinary requests.
- Deployments retain a controlled path for experimentation or specialized workloads.

### Negative

- Workloads for which a future reranker configuration genuinely helps will not receive that benefit unless they opt in.
- The system must keep the opt-in path tested and observable.
- A future default change requires a new representative evaluation rather than relying on this single corpus and model configuration.

## Implementation and follow-up

1. Keep the current production default unchanged in this documentation change.
2. Verify the existing opt-in setting is explicit, documented, and covered by configuration tests.
3. Emit metrics for reranking enabled/disabled state, reranker latency, failures, and request volume.
4. Before proposing a default change, run a larger representative evaluation with repeated passes, predeclared quality thresholds, and a production-relevant latency budget.

## Execution-status limitation

The PowerShell wrapper recorded `status = process-failed` and `exit_code = null`; `exit-code.txt` contains no numeric exit code. The result JSON is valid and complete, and independent validation passed all integrity checks, but the missing exit code cannot be treated as a successful process exit. The decision relies on the validated result content and explicitly records this wrapper limitation.
