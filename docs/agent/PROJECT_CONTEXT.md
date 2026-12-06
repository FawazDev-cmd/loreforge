# LoreForge project context

LoreForge is a document question-answering system with hybrid retrieval, document ownership controls, and citation enforcement. The backend uses Python 3.13 and FastAPI. The frontend uses React and Vite. Durable storage uses SQLAlchemy, Alembic, and PostgreSQL. `uv.lock` and `frontend/package-lock.json` pin dependencies. See [README](../../README.md), [architecture](../architecture.md), [Python project configuration](../../pyproject.toml), and [CI workflow](../../.github/workflows/ci.yml).

## Code map

| Area | Source and tests |
| --- | --- |
| Ingestion and indexing | [`documents/`](../../src/loreforge/documents), [`indexing/`](../../src/loreforge/indexing), [`tests/indexing/`](../../tests/indexing) |
| BM25, vector search, and RRF | [`retrieval/`](../../src/loreforge/retrieval), [`vector_index/`](../../src/loreforge/vector_index), [`tests/retrieval/`](../../tests/retrieval) |
| Durable retrieval | [`database/retrieval.py`](../../src/loreforge/database/retrieval.py), [`test_retrieval_repository.py`](../../tests/database/test_retrieval_repository.py) |
| Query orchestration and model providers | [`query/engine.py`](../../src/loreforge/query/engine.py), [`application/composition.py`](../../src/loreforge/application/composition.py), [`embeddings/`](../../src/loreforge/embeddings), [`reranking/`](../../src/loreforge/reranking), [`tests/query/`](../../tests/query), [`tests/reranking/`](../../tests/reranking) |
| Offline evaluation | [`evaluation/`](../../src/loreforge/evaluation), [`tests/evaluation/`](../../tests/evaluation), [fixture inputs](../../tests/fixtures/evaluation), [evaluation guide](../evaluation.md) |

## Verified retrieval and evaluation findings

Source inspection was recorded against `28bea0680141555a70681577aa756a4e9bb3e963`. Recheck these findings against HEAD before implementing changes.

- The query engine defaults to semantic and BM25 depths of 10, a fused depth of 10, a final depth of 5, and an RRF constant of 60. RRF deduplicates by chunk UUID and breaks tied fused scores by UUID. See [`query/engine.py`](../../src/loreforge/query/engine.py) and [`retrieval/hybrid.py`](../../src/loreforge/retrieval/hybrid.py).
- Disabled reranking preserves the fused order. Enabled reranking scores all candidates before truncation, with ties resolved by hybrid rank and then UUID. The default local model is `cross-encoder/ms-marco-MiniLM-L6-v2` with batch size 32. `warm_up()` loads the model. See [`reranking/pipeline.py`](../../src/loreforge/reranking/pipeline.py), [`reranking/local.py`](../../src/loreforge/reranking/local.py), and [`settings.py`](../../src/loreforge/settings.py).
- The durable SQLAlchemy adapter loads filtered chunk and embedding records and rebuilds both in-memory indexes per query. The vector index uses exact cosine similarity, and embeddings are stored as JSON. See [`database/retrieval.py`](../../src/loreforge/database/retrieval.py), [`database/models.py`](../../src/loreforge/database/models.py), and [`vector_index/memory.py`](../../src/loreforge/vector_index/memory.py).
- The fixture CLI scores pre-authored observations. The golden fixture has six cases and the degraded fixture has one. Reported latency measures fixture evaluation. Existing recall and graded nDCG logic is reusable. The reciprocal-rank scorer can look past the supplied cutoff, so pass at most five results when measuring MRR@5. See [`evaluation/cli.py`](../../src/loreforge/evaluation/cli.py), [`evaluation/runner.py`](../../src/loreforge/evaluation/runner.py), and [`evaluation/quality.py`](../../src/loreforge/evaluation/quality.py).
- The durable test uses fake query embeddings and SQLite. The HTTP vertical slice and local reranker tests use deterministic substitutes for model inference. They verify wiring and contracts. See [`test_durable.py`](../../tests/retrieval/test_durable.py), [`test_rag_vertical_slice.py`](../../tests/integration/test_rag_vertical_slice.py), and [`test_local.py`](../../tests/reranking/test_local.py).
