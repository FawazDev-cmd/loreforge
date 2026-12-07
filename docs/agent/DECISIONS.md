# LoreForge decisions

## Recorded project decisions

| Decision | Evidence |
| --- | --- |
| Reranking is optional so constrained deployments can use the fused order. | Git commits `0739df2` and `3622cb7`; [`query/engine.py`](../../src/loreforge/query/engine.py) |
| The offline fixture evaluation is a deterministic regression check with stored observations. | [Evaluation guide](../evaluation.md) and [`evaluation/runner.py`](../../src/loreforge/evaluation/runner.py) |
| Repository agent context lives in root `AGENTS.md` and `docs/agent/`, with `.ai/` reserved for ignored local context. | [Agent instructions](../../AGENTS.md) and [`.gitignore`](../../.gitignore) |
| Milestone 1 keeps the query dataset separate from the corpus manifest. Labels pin the snapshot ID and canonical manifest digest, and query status explicitly records judged, unjudged, or verified no evidence. | [`live_dataset.py`](../../src/loreforge/evaluation/live_dataset.py) and [input format](../evaluation.md#live-retrieval-benchmark-inputs) |
| Milestone 2 uses one shared fused pool per judged query. Quality means use completed pairs, and latency summaries report successful sample counts for each stage or arm. Both arm totals include the same shared retrieval duration. | [`live_runner.py`](../../src/loreforge/evaluation/live_runner.py) and [runner timing](../evaluation.md#offline-paired-runner) |
| Milestone 3's opt-in local profile uses a pinned read-only SQLite backup and offline CPU models. It exercises LoreForge's durable retrieval algorithms and labels timing as SQLite runtime data. | [`live_cli.py`](../../src/loreforge/evaluation/live_cli.py) and [local profile](../evaluation.md#local-real-pipeline-profile) |
| Milestone 4A uses the five approved Acme PDF byte hashes for the pilot only. Inventory generation uses stable document UUIDs and runs separately from the explicit local encoder build. | [`pilot_corpus.py`](../../src/loreforge/evaluation/pilot_corpus.py) and [pilot preparation](../evaluation.md#acme-pilot-corpus-preparation) |
| The Acme pilot compares BM25, vector, and hybrid retrieval using one frozen store and identical eligible scopes. Reranking remains in the existing paired mode. Reports retain separate results for the original human-labeled and initially AI-assisted groups. The project owner verified and approved the AI-assisted judgments. | [Acme pilot evidence](../evaluation.md#acme-pilot-evidence) |

## LF-EVAL-001 decisions proposed for review

- Use the existing durable retrieval path for the primary comparison. An in-memory index reuse profile measures a different path and would have separate timing results.
- Add the live workflow alongside the fixture regression runner. Keep judgment provenance separate from observed rankings and treat measured quality and latency as results of the experiment.
