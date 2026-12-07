# Agent context change log

## LF-EVAL-001 retrieval comparison

- Added opt-in BM25, vector, and hybrid arms to the live evaluation CLI and covered arm selection, scope, and agreement with the existing hybrid candidate order using the offline SQLite fixture. All 116 focused and regression tests passed.

This log records verified changes to agent context and active work. Git history records repository changes in full.

## 2026-12-07

- Addressed PR #3 review by fixing replay test collection under the pytest entry point, delaying output until validation succeeds, and documenting the clean source-tree and pinned-input checks. All seven focused replay tests passed.

- Added the Acme pilot replay manifest, verifier, and focused tests for LF-EVAL-004 Phase 2A. Replayed from clean revision `6493b7a311034219a002e8c01c662bd2896275c3` and matched all 24 rankings and quality metrics. The 86 focused tests passed. Historical artifacts were preserved.

- Recorded the project owner's confirmation that they personally verified and approved the seven initially AI-assisted judgments. The pilot now documents eight human-reviewed queries and retains the original reporting groups.

- Documented the existing evaluation modes for LF-EVAL-002 from merged main revision `deb2132ffd29535e73d037f52a86d188bf3f11f2`. Verified 62 internal Markdown links, both public demo links, the pilot manifest digest and five pinned source blobs, and all nine fixture-runner tests. The LF-EVAL-001 benchmark was outside this validation.

- Fixed the frontend tests for PR #1 from baseline `ac715eb89a6d729688189ca63b262d2e94971ee1`. Updated the responsive navigation query and stale assertions in operations, auth, documents, and query tests. With Node 22.23.5 and the locked dependencies, the 38 affected tests and all 54 frontend tests passed, along with type checking, lint, and the production build.

## 2026-12-06

- Established the root agent instructions and four linked context files. The base checkout was clean at `28bea0680141555a70681577aa756a4e9bb3e963`. The `.ai/` directory is ignored and was absent from this checkout. No prior equivalent instructions surfaced in the checked working tree, available Git history, reflogs, or stashes.
- Captured the LF-EVAL-001 read-only audit, reusable code, proposed protocol, and pending implementation approval. This update creates documentation only. It includes no benchmark run, labels, or application changes.
- Implemented LF-EVAL-001 Milestone 1 on a feature branch from context checkpoint `38e63ad3b924c88c7a843fa67977a51482d84302`. Added versioned offline input validation, two synthetic fixtures, and the real-corpus labeling handoff. The 42 focused cases and 422-test regression selection passed. Changed Python files passed Ruff lint and formatting, and source type checking passed. Repository-wide Ruff still reports pre-existing findings in `query/engine.py` and `reranking/pipeline.py`.
- Reviewed Milestone 1 against the context checkpoint. Bound omitted and empty query scopes to the snapshot's document IDs, preserved legacy grade parsing, and rejected invalid Unicode surrogate text. The 46 focused cases and 426-test regression selection passed after these fixes. The checkpoint reproduces the existing Ruff findings outside the milestone files.
- Implemented the Milestone 2 offline paired runner from `ed94348043f1e12610a471b9c2a8d2c1fe9d448b`. Added deterministic coverage for shared pool identity, rank changes, cutoff metrics, timing, skipped judgments, and failures. All 15 focused cases and 585 selected regression tests passed. Changed Python files passed Ruff lint and formatting, and mypy passed across 110 source files. Repository-wide Ruff findings in the query engine and reranking pipeline were reproduced from the baseline.
- Reviewed Milestone 2 against its baseline. Rejected clock regressions across stages and queries, preserved float output for whole-number latency samples, and verified hand-calculated graded metrics, paired totals, and partial-pair denominators. The final 24 focused cases and 594 selected regression tests passed. Changed Python files passed Ruff, mypy checked 110 source files, and the repository-wide Ruff findings matched the baseline.
- Implemented Milestone 3 from `5a37de4eff2af7d0a4494dd43f54ee061d9fe158`. Added local-only preflight and provenance reporting, wired the real retrieval and reranking adapters, and verified behavior with a temporary SQLite backup and fake model inference. All 18 focused cases and 689 selected regression tests passed. Ruff passed on changed Python files and mypy checked 112 source files. Repository-wide Ruff findings matched the baseline. No live benchmark ran.
- Reviewed Milestone 3 against its baseline. Rejected custom or externally referenced model layouts, checked artifact pins again after synthetic inference, and separated the probe from judged questions. All 34 focused cases and 705 selected regression tests passed. Changed Python files passed Ruff, mypy checked 112 source files, and repository-wide Ruff findings matched the baseline.
- Prepared the Milestone 4A Acme pilot inventory and schema-v1 corpus manifest from the five approved PDF blobs at `d15da55c0c4361a5540e98ae648a51bb7527efad`. The Windows checkout's CRLF conversion triggered pypdf cross-reference recovery. The checked-in artifacts were generated from the pinned Git bytes, yielding 23 pages and 52 chunks without the warnings. Added an opt-in SQLite build that verifies a pinned local encoder and tested it with a fake provider. All 11 focused tests and 511 selected regression tests passed. No real store, judgments, or benchmark results were generated.
- Reviewed Milestone 4A and independently regenerated all 52 chunk records and both artifacts from the five checkpoint blobs. Rejected explicit network and URL output paths before filesystem probes and UNC parents before staging. All 14 focused tests and 514 selected regression tests passed. Changed Python files passed Ruff, mypy checked 113 source files, and repository-wide Ruff findings matched the Milestone 3 baseline.
