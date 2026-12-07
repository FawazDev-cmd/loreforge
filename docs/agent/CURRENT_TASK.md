# LF-EVAL-001 · Paired retrieval benchmark

**Status** — LF-EVAL-001 merged into `main` in PR #1. It includes Acme pilot corpus preparation, opt-in BM25, vector, and hybrid comparison, and the paired reranking harness. The five Acme PDFs are approved for the pilot only.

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

## Milestone 4A delivered

[`pilot_corpus.py`](../../src/loreforge/evaluation/pilot_corpus.py) pins the approved PDF blobs and generated the [pilot inventory](../../demo-data/lf-eval-001-pilot/inventory.json) and [validated manifest](../../demo-data/lf-eval-001-pilot/corpus.json) for 23 pages and 52 chunks. Final review independently regenerated both artifacts from the checkpoint blobs. Preparation accepts exact CRLF conversion only, rejects nonlocal output paths, and can build a dedicated SQLite store from a trusted local encoder export. Tests used a fake encoder. Fourteen focused tests and 514 selected regression tests passed.

## Remaining implementation boundary

A paired reranking study and a final 50-query corpus remain separate work. The Acme retrieval pilot contains eight human-reviewed queries. One was human-labeled, and the project owner confirmed that they personally verified and approved the seven initially AI-assisted relevance judgments.

## Open inputs and resource limits

- **Verified local inputs** — Pinned offline CPU models passed a synthetic smoke test, and the read-only SQLite store holds 52 verified 384-dimensional vectors. The pilot label groups and run outputs are local artifacts.
- **Known cost** — Durable retrieval reloads the eligible data and rebuilds indexes per query. The audit established no minimum RAM requirement. If a constrained laptop cannot complete the pilot reliably, run both arms on the same pinned Linux CPU runtime with an isolated PostgreSQL instance. Record resources and scope latency claims to that runtime.

## LF-EVAL-002 · Portfolio documentation

The README links to the [evaluation guide](../evaluation.md), implementation, and checked-in corpus inputs. The guide records the limits of the pilot labels and artifact availability. A separate paired reranking study and a larger human-reviewed corpus remain outside this documentation milestone.

## LF-EVAL-004 · Phase 2A

The [Acme replay procedure](../evaluation.md#replay-the-archived-comparison)
verified the local archive and reproduced all 24 query–arm rankings and
quality values from a clean detached checkout. The archive retains the
original label groups and provenance. Sharing the corpus and derived data
requires separate approval. The replay is ready for review.
PR #3 review fixes load the replay script by file path in tests and write
the output only after the replay matches the archive.

## PR #1 frontend CI

Reproduced five operations failures and six more frontend failures from stale assertions. The tests now cover both responsive navigation landmarks and the current operations, sign-in, document error, and citation UI.

Validated with Node 22.23.5 and the frontend lockfile. `npm ci`, the 38 affected tests, `npm run typecheck`, `npm test` (54 tests), `npm run lint`, and `npm run build` passed locally.
