# LoreForge

LoreForge is a retrieval-augmented generation (RAG) application for asking questions over indexed PDFs. Its FastAPI backend and React workspace support the full flow from ingestion to source-cited answers through AskMe.

- **Retrieval and grounding.** BM25 keyword search and vector search are combined with Reciprocal Rank Fusion (RRF). An optional local CrossEncoder reranks the candidates, and the query engine validates citations against retrieved evidence before returning an answer. [Query engine](src/loreforge/query/engine.py)
- **Application engineering.** PostgreSQL stores the document catalog, chunks, and embeddings. API-key authentication scopes document access to the owner. The repository includes Docker packaging and backend and frontend CI. [Architecture](docs/architecture.md) · [CI workflow](.github/workflows/ci.yml)

[Evaluation and reproducibility](#evaluation) · [Video and live demo](#demo) · [Quick start](#quick-start)

## Evaluation

| Mode | What it measures |
| --- | --- |
| **BM25 vs. vector vs. hybrid** | Compares retrieval on the same frozen corpus and document scope, with reranking disabled. Reports Recall@5, nDCG@5 for graded queries, and per-arm p50/p95 retrieval latency. [Method](docs/evaluation.md#offline-retrieval-comparison) · [Implementation](src/loreforge/evaluation/live_comparison.py) |
| **Paired CrossEncoder evaluation** | Retrieves one RRF candidate pool per judged query, then compares its original order with CrossEncoder reranking. Reports Recall@5, MRR@5, nDCG@5 for graded queries, and p50/p95 for retrieval, reranking, and per-arm totals. [Method](docs/evaluation.md#offline-paired-runner) · [Implementation](src/loreforge/evaluation/live_runner.py) |
| **Deterministic regression tests** | Score stored observations for retrieval, citations, required facts, and abstention. Pytest checks that the golden fixture passes and the degraded fixture fails the versioned thresholds. [Fixture commands](docs/evaluation.md#local-commands) · [Fixtures and thresholds](tests/fixtures/evaluation/) |

**Reproducibility.** The offline CLI checks a frozen SQLite snapshot and pinned local model artifacts, then records their digests, runtime versions, and retrieval settings. The checked-in Acme pilot inputs cover five PDFs and 52 chunks. [Local profile](docs/evaluation.md#local-real-pipeline-profile) · [CLI](src/loreforge/evaluation/live_cli.py) · [Corpus manifest](demo-data/lf-eval-001-pilot/corpus.json) · [Inventory](demo-data/lf-eval-001-pilot/inventory.json)

**Pilot evidence.** The Acme retrieval pilot contains eight human-reviewed queries. The repository publishes the corpus inputs, while pilot labels and run reports are local artifacts. Offline measurements use a warmed SQLite/CPU runtime. [Judgment provenance and measurement limits](docs/evaluation.md#acme-pilot-evidence)

## Retrieval Evaluation & Engineering Decisions

LF-EVAL-004 Phase 2B tested whether CrossEncoder reranking improves the final five retrieved chunks enough to justify its inference cost. This is a retrieval-subsystem evaluation, not a full RAG application evaluation: generation, citation enforcement, HTTP transport, frontend behavior, and production database/network effects were not measured.

### Controlled comparison

- **Baseline:** durable SQLite hybrid retrieval (BM25 + vector + Reciprocal Rank Fusion) in fused order.
- **Reranked:** the same ten-item candidate pool scored by the pinned local CrossEncoder, then truncated to five results.
- **Controls:** 32 owner-approved judged queries over five documents and 52 chunks; CPU-only execution; one thread; batch size 8; semantic, lexical, and candidate depth 10; RRF constant 60; final cutoff 5.

### Validated 32-query results

Quality values are means over all 32 completed judged queries. Deltas are reranked minus baseline.

| Arm | Recall@5 | MRR@5 | nDCG@5 |
| --- | ---: | ---: | ---: |
| Baseline hybrid | 0.942857 | 0.940104 | 0.913503 |
| CrossEncoder reranked | 0.941295 | 0.911458 | 0.889559 |
| Delta | -0.001563 | -0.028646 | -0.023945 |

| Measurement | p50 | p95 |
| --- | ---: | ---: |
| Hybrid retrieval | 211.935 ms | 543.818 ms |
| CrossEncoder reranking | 12,950.420 ms | 19,847.671 ms |
| Baseline end-to-end retrieval arm | 212.022 ms | 543.948 ms |
| Reranked end-to-end retrieval arm | 13,183.979 ms | 20,377.905 ms |

Reranking reduced all three aggregate quality metrics in this configuration while adding a median 12,950.420 ms reranker stage. The validated engineering decision is therefore to keep CrossEncoder reranking **disabled by default**, while retaining `LOREFORGE_RERANKER_PROVIDER=local` as an explicit opt-in for a workload with a documented latency budget and independent quality evidence.

### Evaluation workflow and evidence

The workflow froze the approved query dataset, corpus snapshot, relevance judgments, SQLite database, embedding model, and reranker model before measurement. Each query used one shared candidate pool for both arms. The result was independently checked for valid JSON, 32 complete query records, candidate-pool equality, configuration consistency, and recorded dataset, corpus, database, and model hashes. See the [final evaluation report](docs/evaluation/LF-EVAL-004-phase2b-final-v1/LF-EVAL-004-phase2b-final-evaluation-report.md) and the [reranking architecture decision record](docs/evaluation/LF-EVAL-004-phase2b-final-v1/reranking-architecture-decision-record.md).

## Demo

**Video demo:** [Watch the LoreForge demo](https://youtu.be/Rc5Mw40AP90)

### Live demo access

**Live application:** https://loreforge-jade.vercel.app

The live deployment uses a shared demo access code.

**Demo access code:** `loreforge-demo-2026`

The demo account is intended for exploring the document workspace, AskMe, citations, and engineering operations.

Raw URL:
https://youtu.be/Rc5Mw40AP90

## Key Capabilities

| Area | Implemented |
| --- | --- |
| Ingestion | PDF validation, page-aware parsing, text normalization, citation-aware chunking, indexing orchestration |
| Retrieval | Semantic vector search, BM25 lexical search, Reciprocal Rank Fusion, metadata filtering, duplicate elimination |
| Reranking | Optional local CrossEncoder reranker with startup warm-up support |
| Generation | Provider-independent generation with Gemini and OpenRouter adapters |
| Grounding | Evidence context construction, grounded prompts, citation extraction, citation enforcement, validated answers |
| Persistence | PostgreSQL-backed metadata, users, ownership, indexing state, chunks, embeddings, and retrieval records |
| Security | API-key bearer authentication and owner-scoped document/catalog operations |
| Runtime | Dependency injection, lifecycle readiness, structured logging, metrics, Gemini retry handling, graceful shutdown |
| Quality | Offline deterministic tests, Ruff, mypy, GitHub Actions CI, Docker packaging |
| Frontend | React/Vite workspace for authentication, documents, AskMe, citations, and engineering operations |

## Architecture Overview

LoreForge follows a Clean Architecture shape:

```text
FastAPI routes / React UI
  -> application services and container
  -> domain models, protocols, and workflows
  -> infrastructure adapters for databases and providers
```

The composition root wires concrete providers and repositories into framework-independent services. The core query engine does not know about FastAPI, environment variables, SQLAlchemy sessions, Gemini clients, or frontend transport models.

![High-level system architecture](docs/architecture/images/high-level-system-architecture.svg)

Additional architecture assets:

- [Document ingestion and indexing flow](docs/architecture/images/document-ingestion-and-indexing-flow.svg) ([source](docs/architecture/diagrams/document-ingestion-and-indexing-flow.mmd))
- [Clean architecture dependency direction](docs/architecture/images/clean-architecture-dependency-direction.svg) ([source](docs/architecture/diagrams/clean-architecture-dependency-direction.mmd))
- [Runtime lifecycle and readiness](docs/architecture/images/runtime-lifecycle-and-readiness.svg) ([source](docs/architecture/diagrams/runtime-lifecycle-and-readiness.mmd))
- [Mermaid source for high-level system architecture](docs/architecture/diagrams/high-level-system-architecture.mmd)

## How The RAG Pipeline Works

![AskMe grounded query flow](docs/architecture/images/askme-grounded-query-flow.svg)

[Mermaid source for the AskMe flow](docs/architecture/diagrams/askme-grounded-query-flow.mmd)

Important boundaries:

- `POST /documents/upload` validates and accepts a PDF, but does not durably store the PDF or index it.
- Actual indexing happens through the admin catalog/indexing workflow.
- Original PDF bytes are not durably stored.
- Query retrieval reconstructs temporary semantic/vector and lexical/BM25 structures from persisted metadata, chunks, embeddings, and retrieval records. Disaster recovery after loss of that indexed data still requires durable original-file storage or another recoverable source.
- `/ready` reports only in-process lifecycle readiness. It performs no live database, Gemini, reranker, query-engine, or external dependency checks at request time.

## Screenshots

![Grounded multi-source answer](docs/screenshots/grounded-answer.jpg)

*Grounded multi-source answer*

| Product overview | Indexed document collection | Operations dashboard |
| --- | --- | --- |
| ![Product overview](docs/screenshots/landing-page.jpg) | ![Indexed document collection](docs/screenshots/documents-workspace.jpg) | ![Operations dashboard](docs/screenshots/operations-dashboard.jpg) |

## Technology Stack

| Layer | Tools |
| --- | --- |
| Backend | Python 3.13, FastAPI, Uvicorn, uv |
| Data | PostgreSQL, SQLAlchemy, Alembic, psycopg |
| Documents | pypdf |
| Retrieval | local vector index, BM25, Reciprocal Rank Fusion |
| Models/providers | Sentence Transformers, local CrossEncoder, Gemini via `google-genai`, OpenRouter adapter |
| Quality | pytest, Ruff, mypy |
| Runtime | Docker, Docker Compose, structured logging, in-process metrics |
| Frontend | React, TypeScript, Vite, React Router, TanStack Query, React Hook Form, Zod, Vitest, React Testing Library |
| CI | GitHub Actions in `.github/workflows/ci.yml` |

## Project Structure

```text
frontend/         React product workspace
src/loreforge/
  api/              FastAPI routes and transport models
  application/      application container and composition root
  askme/            AskMe application service
  auth/             user identity, principals, API-key authentication
  catalog/          document metadata and lifecycle catalog
  database/         SQLAlchemy models, repositories, database runtime
  documents/        upload validation, parsing, normalization, chunking, ingestion
  embeddings/       embedding models and provider adapters
  evaluation/       fixture regression and offline retrieval benchmarks
  generation/       evidence, prompts, providers, citations, validation
  indexing/         ingestion-to-index orchestration
  observability/    request IDs, traces, metrics, runtime observations
  query/            production grounded-query engine
  reranking/        reranker contracts and local CrossEncoder adapter
  retrieval/        BM25, hybrid retrieval, durable retrieval contracts
  vector_index/     in-memory vector index primitives
migrations/       Alembic migrations
tests/            deterministic backend test suite
docs/             public engineering documentation
```

## Quick Start

Install backend dependencies:

```powershell
uv sync --all-groups
```

Run the backend natively:

```powershell
uv run --locked uvicorn loreforge.main:app --app-dir src
```

Useful backend endpoints:

- `GET /health`
- `GET /ready`
- `GET /metrics`
- `GET /docs`

Run the frontend separately:

```powershell
cd frontend
npm install
npm run dev
```

Docker prerequisite: Docker Desktop or another Docker daemon must be running.

Development Compose startup uses `docker-compose.override.yml`, mounts `./src`, enables Uvicorn reload, and uses a Hugging Face cache volume when local model providers are configured:

```powershell
docker compose up --build
```

Stop development Compose:

```powershell
docker compose down
```

Production-style local backend startup excludes the development override and uses only the base Compose file:

```powershell
docker compose -f docker-compose.yml up --build
```

Stop production-style local Compose:

```powershell
docker compose -f docker-compose.yml down
```

Compose loads optional `.env.docker` values when the file exists. Keep provider keys, database URLs, and API keys in environment variables or local env files that are never committed. The Docker image currently packages the backend only; run the Vite frontend separately.

## Configuration Overview

Configuration lives in `src/loreforge/settings.py` and is documented in `.env.example` and [docs/configuration.md](docs/configuration.md).

Default local posture:

- providers are `disabled`
- auth is `disabled`
- PostgreSQL is disabled when `LOREFORGE_DATABASE_URL` is empty
- live Gemini and database smoke tests are skipped
- `/ask` returns `503` until providers, retrieval data, and runtime dependencies are configured

Common production-facing settings include:

- `LOREFORGE_ENVIRONMENT=production`
- `LOREFORGE_PUBLIC_BASE_URL=...`
- `LOREFORGE_DATABASE_URL=...`
- `LOREFORGE_AUTH_PROVIDER=api_key`
- `LOREFORGE_AUTH_API_KEYS=...`
- `LOREFORGE_AUTH_DEMO_USER_IDS=...` for read-only demo users
- `LOREFORGE_DOCUMENT_EMBEDDINGS_PROVIDER=local|gemini`
- `LOREFORGE_QUERY_EMBEDDINGS_PROVIDER=local|gemini`
+ `LOREFORGE_RERANKER_PROVIDER=disabled|local` (disabled by default; `local` is an explicit opt-in)
- `LOREFORGE_LLM_PROVIDER=gemini|openrouter`

Secrets are supplied through environment variables and are not required for the default offline test path.

## Testing And Quality Gates

Backend checks:

```powershell
uv run --locked pytest
uv run --locked ruff format --check .
uv run --locked ruff check .
uv run --locked mypy src
git diff --check
```

Frontend checks:

```powershell
cd frontend
npm run typecheck
npm test
npm run lint
npm run build
```

GitHub Actions runs the backend and frontend checks without live provider calls. [CI workflow](.github/workflows/ci.yml)

## Docker Status

Docker support is implemented with `Dockerfile`, `.dockerignore`, `docker-compose.yml`, and `docker-compose.override.yml`.

Current Docker architecture:

- The Dockerfile builds a backend-only Python image with locked production dependencies from `uv.lock`.
- The runtime image copies `src/`, `alembic.ini`, and `migrations/`; `frontend/`, `docs/`, and tests are excluded from the image context by `.dockerignore`.
- The container runs as the non-root `loreforge` user and exposes port `8000`.
- The Dockerfile healthcheck calls `/health`.
- Compose publishes `${LOREFORGE_API_PORT:-8000}:8000`, uses the `loreforge` bridge network, and checks `/ready`.
- Base Compose optionally loads `.env.docker`.
- The development override mounts source code, enables reload, and adds a Hugging Face cache volume.

Verification status:

- `docker compose -f docker-compose.yml config` succeeded.
- `docker compose config` succeeded and confirmed the development override behavior.
- Production Docker image build succeeded.
- Production container smoke test succeeded.
- The container completed local CrossEncoder model warm-up and reached a healthy running state.
- `GET /health` returned HTTP 200 with the expected healthy response.
- The runtime image runs as the non-root `loreforge` user with a writable Hugging Face model cache.


## Known Limitations

- `POST /documents/upload` validates and accepts a PDF, but does not persist original PDF bytes or index documents.
- Actual indexing happens through the admin catalog/indexing workflow.
- Original PDF bytes are not durably stored anywhere yet.
- Document chunks, embeddings, and retrieval metadata are persisted in PostgreSQL. The production query path reconstructs temporary semantic/vector and lexical/BM25 structures from those durable rows, so a seeded corpus remains queryable after backend restart without a global manual rebuild.
- If persisted indexed data is lost, full re-indexing from the source PDF is not possible because original PDF bytes are not durably stored.
- Authenticated `/ask` requests are scoped to the requesting owner; demo identities can be configured as read/query-only with an in-process `/ask` rate limit.
- `/ready` is lifecycle-state only; it does not prove PostgreSQL, Gemini, OpenRouter, or model-cache reachability.
- Metrics are in-process and reset on restart.
- Evaluation covers stored regression fixtures and offline retrieval benchmarks. [Evidence limits](#evaluation)
- OAuth/OIDC, roles, RBAC, general-purpose/distributed rate limiting, object storage, Kubernetes, horizontal scaling, and distributed tracing are not implemented.
- Live provider behavior depends on configured API keys, provider availability, model limits, and local model cache state.

## Roadmap

Near term:

- Add durable original-file storage and a disaster-recovery re-indexing worker/runbook.

Mid term:

- Background indexing workers with retry and idempotency controls.
- External metrics export, dashboards, and alerts.
- Larger human-reviewed golden evaluation set.

Long term:

- OIDC/JWT enterprise identity integration.
- Durable vector/BM25 backend or fully rebuildable retrieval service.
- Backup/restore and disaster-recovery procedures.
- Optional model-assisted evaluation alongside deterministic gates.

## Engineering Highlights

- Demonstrates a RAG workflow from PDF ingestion through citation validation.
- Uses hybrid retrieval: semantic search plus BM25, fused with Reciprocal Rank Fusion.
- Supports optional CrossEncoder reranking before evidence is sent to generation.
- Enforces citations before returning answers to users.
- Preserves Clean Architecture with provider and repository abstractions.
- Includes API-key authentication, owner-scoped document operations, PostgreSQL persistence, readiness, retries, metrics, CI, and Docker packaging.
- Supports deterministic development and testing with live providers disabled by default.

For deeper context, see [docs/demo-guide.md](docs/demo-guide.md) and [docs/final-engineering-audit.md](docs/final-engineering-audit.md).
