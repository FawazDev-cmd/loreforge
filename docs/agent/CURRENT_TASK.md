# LF-EVAL-001 · Paired retrieval benchmark

**Status** — Milestone 1 implemented and validated on `feat/lf-eval-001-dataset`, based on context checkpoint `38e63ad3b924c88c7a843fa67977a51482d84302`. Awaiting review before commit or Milestone 2.

Compare hybrid BM25 + vector + RRF with the existing CrossEncoder disabled and enabled. Measure the effect of changing the ranking of the same candidates at a final cutoff of five.

## Proposed protocol

1. Freeze an approved corpus and manifest with stable document and chunk UUIDs, source and snapshot hashes, scope filters, chunking settings, locked dependencies, and pinned embedding and reranker model revisions.
2. Select approximately 50 representative answerable queries before inspecting rankings. Cover exact terms, paraphrases, mixed queries, multi-document questions, and relevant filter cases. Remove near-duplicate intents and reserve separate pilot queries. Have independent reviewers judge relevant chunk IDs within the eligible corpus while blinded to arm outputs, adjudicate disagreements, and freeze optional grades and a grading rubric before measurement.
3. Retrieve once per query per repeat with `durable_hybrid_search()`. Pass the same fused tuple into both existing reranking paths. Use the source defaults of 10 semantic, 10 lexical, 10 fused, RRF constant 60, and final top five. Keep corpus, filters, configuration, environment, and model versions fixed. Exclude generation from the measurement.
4. Prestage snapshots and warm both models with actual inference on disjoint pilot queries. Start with five serial passes, seeded query order, and balanced branch order. Document cache state and thread counts, disable query and score result caching, and report startup separately. Preflight time, memory, and paging on the real corpus.
5. Report Recall@5, MRR@5, nDCG@5 for fully graded queries, and candidate-pool recall. Report p50/p95 for hybrid retrieval, both retrieval totals, and reranker-only latency. Preserve per-query ranked IDs and paired deltas, failure counts by stage and arm, and repeat-run variability. Publish metric denominators, exclusions, and successful-pair coverage. Distinguish missing judgments, verified no-evidence cases, and failed executions.

## Milestone 1 delivered

[`live_dataset.py`](../../src/loreforge/evaluation/live_dataset.py) validates a versioned corpus manifest and query dataset offline. It checks the snapshot ID and manifest digest, chunk and document membership, grade consistency, and explicit judgment status. The resolved retrieval filter always stays within the manifest's document IDs. The [evaluation guide](../evaluation.md) describes the input contracts, synthetic fixtures, and independent labeling process. The 46 focused cases and the 426-test regression selection passed after final review.

## Remaining implementation boundary

The future live workflow needs corpus artifact verification, a paired runner, reporting, and an opt-in CLI. Reuse the durable retrieval helper, both reranking stages, and existing metric functions with cutoff-safe inputs. Preserve the fixture CLI and production query behavior. Verify pool identity, cutoff correctness, timing, and failures, plus an opt-in integration smoke with pinned models and an isolated database.

## Open inputs and resource limits

- **Unverified** — Approved corpus, independent judgments, source and model artifact availability, isolated database readiness, peak RAM, and wall time. Milestone 1 validates the input metadata and cross-references. No live benchmark has run.
- **Known cost** — Durable retrieval reloads the eligible data and rebuilds indexes per query. The audit established no minimum RAM requirement. If a constrained laptop cannot complete the pilot reliably, run both arms on the same pinned Linux CPU runtime with an isolated PostgreSQL instance. Record resources and scope latency claims to that runtime.

**Next action** — Review the Milestone 1 diff before committing it or authorizing Milestone 2.
