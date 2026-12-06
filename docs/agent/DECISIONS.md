# LoreForge decisions

## Recorded project decisions

| Decision | Evidence |
| --- | --- |
| Reranking is optional so constrained deployments can use the fused order. | Git commits `0739df2` and `3622cb7`; [`query/engine.py`](../../src/loreforge/query/engine.py) |
| The offline fixture evaluation is a deterministic regression check with stored observations. | [Evaluation guide](../evaluation.md) and [`evaluation/runner.py`](../../src/loreforge/evaluation/runner.py) |
| Repository agent context lives in root `AGENTS.md` and `docs/agent/`, with `.ai/` reserved for ignored local context. | [Agent instructions](../../AGENTS.md) and [`.gitignore`](../../.gitignore) |
| Milestone 1 keeps the query dataset separate from the corpus manifest. Labels pin the snapshot ID and canonical manifest digest, and query status explicitly records judged, unjudged, or verified no evidence. | [`live_dataset.py`](../../src/loreforge/evaluation/live_dataset.py) and [input format](../evaluation.md#live-retrieval-benchmark-inputs) |

## LF-EVAL-001 decisions proposed for review

- Use a paired comparison over one live fused pool per query and repeat. This isolates reranking from changes to candidate generation.
- Use the existing durable retrieval path for the primary comparison. An in-memory index reuse profile measures a different path and would have separate timing results.
- Add the live workflow alongside the fixture regression runner. Keep judgment provenance separate from observed rankings and treat measured quality and latency as results of the experiment.
