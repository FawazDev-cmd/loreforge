# LF-EVAL-001 · Paired retrieval benchmark

**Status** — Read-only design audit complete. Context prepared for review. Benchmark implementation awaits explicit approval.

Compare hybrid BM25 + vector + RRF with the existing CrossEncoder disabled and enabled. Measure the effect of changing the ranking of the same candidates at a final cutoff of five.

## Proposed protocol

1. Freeze an approved corpus and manifest with stable document and chunk UUIDs, source and snapshot hashes, scope filters, chunking settings, locked dependencies, and pinned embedding and reranker model revisions.
2. Select approximately 50 representative answerable queries before inspecting rankings. Cover exact terms, paraphrases, mixed queries, multi-document questions, and relevant filter cases. Remove near-duplicate intents and reserve separate pilot queries. Have independent reviewers judge relevant chunk IDs within the eligible corpus while blinded to arm outputs, adjudicate disagreements, and freeze optional grades and a grading rubric before measurement.
3. Retrieve once per query per repeat with `durable_hybrid_search()`. Pass the same fused tuple into both existing reranking paths. Use the source defaults of 10 semantic, 10 lexical, 10 fused, RRF constant 60, and final top five. Keep corpus, filters, configuration, environment, and model versions fixed. Exclude generation from the measurement.
4. Prestage snapshots and warm both models with actual inference on disjoint pilot queries. Start with five serial passes, seeded query order, and balanced branch order. Document cache state and thread counts, disable query and score result caching, and report startup separately. Preflight time, memory, and paging on the real corpus.
5. Report Recall@5, MRR@5, nDCG@5 for fully graded queries, and candidate-pool recall. Report p50/p95 for hybrid retrieval, both retrieval totals, and reranker-only latency. Preserve per-query ranked IDs and paired deltas, failure counts by stage and arm, and repeat-run variability. Publish metric denominators, exclusions, and successful-pair coverage. Distinguish missing judgments, verified no-evidence cases, and failed executions.

## Implementation boundary

After approval, add a separate opt-in live dataset and corpus verifier, paired runner, report, and CLI under [`src/loreforge/evaluation/`](../../src/loreforge/evaluation). Reuse the durable retrieval helper, both reranking stages, and existing metric functions with cutoff-safe inputs. Preserve the fixture CLI and production query behavior. Add unit tests for pool identity, cutoff correctness, timing, missing judgments, and failures, plus an opt-in integration smoke with real models and an isolated database. The report must account for every planned query and attempt and provide enough provenance to reproduce the procedure.

## Open inputs and resource limits

- **Unverified** — Approved corpus, independent judgments, model snapshot availability, isolated database readiness, peak RAM, and wall time. No benchmark results exist from the audit.
- **Known cost** — Durable retrieval reloads the eligible data and rebuilds indexes per query. The audit established no minimum RAM requirement. If a constrained laptop cannot complete the pilot reliably, run both arms on the same pinned Linux CPU runtime with an isolated PostgreSQL instance. Record resources and scope latency claims to that runtime.

**Next action** — Review the context and approve the benchmark implementation before work begins on LF-EVAL-001.
