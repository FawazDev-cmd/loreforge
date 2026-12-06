# LF-EVAL-001 · Paired retrieval benchmark

**Status** — Milestone 3 is implemented and validated on `feat/lf-eval-001-live-integration`, based on Milestone 2 commit `5a37de4eff2af7d0a4494dd43f54ee061d9fe158`. Awaiting review before commit.

Compare hybrid BM25 + vector + RRF with the existing CrossEncoder disabled and enabled. Measure the effect of changing the ranking of the same candidates at a final cutoff of five.

## Proposed protocol

1. Freeze an approved corpus and manifest with stable document and chunk UUIDs, source and snapshot hashes, scope filters, chunking settings, locked dependencies, and pinned embedding and reranker model revisions.
2. Select approximately 50 representative answerable queries before inspecting rankings. Cover exact terms, paraphrases, mixed queries, multi-document questions, and relevant filter cases. Remove near-duplicate intents and reserve separate pilot queries. Have independent reviewers judge relevant chunk IDs within the eligible corpus while blinded to arm outputs, adjudicate disagreements, and freeze optional grades and a grading rubric before measurement.
3. Retrieve once per query per repeat with `durable_hybrid_search()`. Pass the same fused tuple into both existing reranking paths. Use the source defaults of 10 semantic, 10 lexical, 10 fused, RRF constant 60, and final top five. Keep corpus, filters, configuration, environment, and model versions fixed. Exclude generation from the measurement.
4. Prestage snapshots and warm both models with actual inference on disjoint pilot queries. Start with five serial passes, seeded query order, and balanced branch order. Document cache state and thread counts, disable query and score result caching, and report startup separately. Preflight time, memory, and paging on the real corpus.
5. Report Recall@5, MRR@5, nDCG@5 for fully graded queries, and candidate-pool recall. Report p50/p95 for hybrid retrieval, both retrieval totals, and reranker-only latency. Preserve per-query ranked IDs and paired deltas, failure counts by stage and arm, and repeat-run variability. Publish metric denominators, exclusions, and successful-pair coverage. Distinguish missing judgments, verified no-evidence cases, and failed executions.

## Milestone 1 delivered

[`live_dataset.py`](../../src/loreforge/evaluation/live_dataset.py) validates a versioned corpus manifest and query dataset offline. It checks the snapshot ID and manifest digest, chunk and document membership, grade consistency, and explicit judgment status. The resolved retrieval filter always stays within the manifest's document IDs. The [evaluation guide](../evaluation.md) describes the input contracts, synthetic fixtures, and independent labeling process. The 46 focused cases and the 426-test regression selection passed after final review.

## Milestone 2 delivered

[`live_runner.py`](../../src/loreforge/evaluation/live_runner.py) runs one pass through judged queries with injected candidate and reranker providers. It shares one validated candidate tuple per query and reports cutoff-safe quality, paired deltas, separate stage and arm latency summaries, skipped judgments, and failure categories. Final review verified the timing and metric boundaries and added run-wide clock validation. [Deterministic coverage](../../tests/evaluation/test_live_runner.py) passed 24 focused cases and 594 tests in the relevant regression selection.

## Milestone 3 delivered

[`live_cli.py`](../../src/loreforge/evaluation/live_cli.py) preflights a pinned, read-only SQLite backup and offline CPU model directories. The [integration adapter](../../src/loreforge/evaluation/live_integration.py) calls the existing durable BM25/vector/RRF path and checks corpus membership, chunk hashes, vector compatibility, and model artifacts before the paired run. Final review restricted model loading to supported standalone text modules, guarded against artifact drift during preflight, and made the synthetic probe distinct from judged queries. The CLI emits provenance JSON by default. `--run` adds one paired pass. Final validation passed 34 focused cases and 705 selected regression tests.

## Remaining implementation boundary

A real run needs an approved corpus, independent judgments, pinned models, and a frozen backup with trusted preparation provenance. Representative warm-up, repeated-run orchestration, variability analysis, and real-runtime resource measurements remain pending. The fixture CLI and production query behavior are unchanged by the local wiring.

## Open inputs and resource limits

- **Unverified** — Approved corpus, independent judgments, real model loading, vector provenance, and resource use. The integration tests use a temporary SQLite database and fake model inference. No live benchmark has run.
- **Known cost** — Durable retrieval reloads the eligible data and rebuilds indexes per query. The audit established no minimum RAM requirement. If a constrained laptop cannot complete the pilot reliably, run both arms on the same pinned Linux CPU runtime with an isolated PostgreSQL instance. Record resources and scope latency claims to that runtime.

**Next action** — Review the final Milestone 3 patch before authorizing a commit.
