# Evaluation Framework and Quality Regression

LoreForge supports deterministic fixture regression and offline retrieval
benchmarks. The fixture evaluator scores stored retrieval and answer
observations for ranking, citation, required-fact, and abstention regressions.
It runs without live providers, PostgreSQL, Docker, or the FastAPI server.
The [retrieval comparison](#offline-retrieval-comparison) and
[paired reranking runner](#offline-paired-runner) exercise retrieval against
frozen inputs. See the [pilot evidence](#acme-pilot-evidence) for what is
available for review.

## Why Evaluation Matters

RAG systems can regress without obvious unit-test failures. Ranking changes,
indexing bugs, prompt changes, provider behavior, or citation enforcement issues
can reduce answer quality while the API still returns `200`. The deterministic
gate provides a repeatable CI-ready signal before release.

## Dataset Format

Datasets are JSON files with schema version `1.0`.

Top-level fields:

- `name`
- `schema_version`
- `description`
- optional `metadata`
- `cases`

Each case may include:

- `case_id`
- `question`
- `tags`
- `expected_chunk_ids`
- `expected_source_document_ids`
- `expected_citation_ids`
- `relevance_grades`
- `required_facts`
- `forbidden_claims`
- `expect_no_evidence`
- `expect_abstention`
- deterministic fixture observations such as `observed_retrieved_chunk_ids`,
  `observed_evidence_chunk_ids`, `observed_citation_ids`, and
  `observed_answer_text`

Committed fixtures must use synthetic or public-safe content. Do not include
secrets, credentials, private customer text, production questions, raw document
content, or provider payloads.

## Golden Fixture

The current golden fixture is `tests/fixtures/evaluation/golden_dataset.json`.
It covers:

- exact lexical retrieval
- semantic retrieval
- hybrid retrieval value
- metadata filtering
- ownership isolation
- multi-source evidence
- insufficient-evidence abstention
- citation-relevant answers
- a near-match/distractor case

`tests/fixtures/evaluation/degraded_dataset.json` intentionally fails the gate
and proves that regression exit behavior works.

## Metrics

Retrieval metrics:

- hit rate at K
- precision at K
- recall at K
- reciprocal rank / MRR
- NDCG at K when relevance grades are present
- source-document recall
- empty-result correctness for no-evidence cases

Citation metrics:

- citation presence
- citation validity
- citation precision
- citation recall / coverage
- citation-to-evidence consistency
- unsupported, duplicate, and malformed citation counts
- source-level coverage

Groundedness checks:

- required fact coverage
- forbidden claim detection
- abstention correctness
- evidence coverage

The groundedness checks are deterministic phrase checks over explicitly authored
facts. They are not a semantic truth judge and do not replace human review or a
future optional model judge.

## Thresholds

Thresholds live in `tests/fixtures/evaluation/thresholds.json`.

Supported gates:

- `min_hit_rate_at_k`
- `min_recall_at_k`
- `min_mrr`
- `min_ndcg_at_k`
- `min_citation_validity`
- `min_citation_coverage`
- `min_required_fact_coverage`
- `min_abstention_correctness`
- `max_error_count`

Thresholds are version controlled and must not be silently lowered to make a
regression pass.

## Local Commands

Passing golden fixture:

```powershell
uv run --locked python -m loreforge.evaluation --dataset tests/fixtures/evaluation/golden_dataset.json --thresholds tests/fixtures/evaluation/thresholds.json --output .tmp/evaluation-golden-report.json --human
```

Intentional degraded fixture:

```powershell
uv run --locked python -m loreforge.evaluation --dataset tests/fixtures/evaluation/degraded_dataset.json --thresholds tests/fixtures/evaluation/thresholds.json --output .tmp/evaluation-degraded-report.json --human
```

Exit codes:

- `0`: passed
- `1`: quality regression
- `2`: configuration or evaluator setup error

## CI Readiness

The [backend CI job](../.github/workflows/ci.yml) runs pytest, including the
[golden and degraded gate tests](../tests/evaluation/test_day39_runner_cli.py).
Use the [local CLI commands](#local-commands) to write standalone fixture
reports. The CI workflow defines no separate evaluation CLI or report upload step.

## Report Privacy

Machine-readable reports include case IDs, aggregate metrics, thresholds, failed
threshold names, and failure categories. Reports intentionally omit raw questions,
full answers, document text, credentials, database URLs, provider payloads, and
secret-like values.

## Adding a Case

1. Add a synthetic or public-safe case to the JSON fixture.
2. Use stable IDs for chunks, sources, and citations.
3. Add relevance grades only when the ordering expectation is intentional.
4. Add `required_facts` for deterministic fact checks.
5. Add `forbidden_claims` for known unsafe or unsupported claims.
6. Run the golden and degraded evaluation commands.
7. Update thresholds only when the change is intentional and explainable.

## Current Limitations

- No live LLM judge is configured.
- No semantic fact verification is attempted.
- The fixture mode evaluates deterministic observations, not a live production
  database or provider stack.
- Reports are generated locally and are not persisted beyond the requested output
  file.

## Live retrieval benchmark inputs

The offline retrieval benchmark validates two UTF-8 JSON inputs locally through
`loreforge.evaluation.live_dataset.load_benchmark_dataset(dataset_path, corpus_path)`.
Both files use `schema_version` `"1.0"`. The
[synthetic corpus manifest](../tests/fixtures/evaluation/live_corpus_manifest.json)
and [synthetic query dataset](../tests/fixtures/evaluation/live_dataset.json) are
schema examples with dummy model revisions and hashes.

The corpus manifest identifies the exact eligible snapshot by `snapshot_id`.
It records `chunking` (`chunk_size` and `chunk_overlap`), `embedding_model`
and `reranker_model` (`model_name`, immutable `revision`, and `batch_size`),
and `documents` with stable `document_id` UUIDs, source SHA-256 digests, and
each chunk UUID and its text SHA-256 digest. Use a 40-character lowercase commit
hash or a 64-character lowercase artifact SHA-256 digest for each model revision.
Hash the original source bytes and the exact normalized chunk text encoded as
UTF-8. The loader validates digest syntax and manifest linkage. Verification of
the original source bytes belongs to corpus preparation. The local preflight
described below checks the stored chunks, vectors, and model artifacts.

The query dataset has a `name`, the same `snapshot_id`, the
`corpus_manifest_sha256`, and a `queries` array. Obtain the manifest digest from
`load_corpus_manifest(corpus_path).manifest_sha256`. It hashes the JSON serialized
with sorted object keys, ASCII escaping, and compact `,` and `:` separators.
Whitespace and object key order can change without invalidating the digest.
Array order and content contribute to the digest.

Each query has a stable `query_id`, a `question`, a `judgment_status`, and an
explicit `expected_chunk_ids` array. Optional `document_ids` restrict the eligible
documents. Omitting that array or leaving it empty restricts retrieval to all
document IDs declared in the snapshot. Version 1 supports document scope only.
Prepare an approved, pre-scoped corpus for owner-specific evaluation and run it
against an isolated benchmark store. The manifest carries no ownership metadata,
so production ownership checks are outside this input contract.

| Judgment status | Required evidence |
| --- | --- |
| `judged` | One or more relevant chunk UUIDs in scope. Optional `relevance_grades` map chunk UUIDs to integers from 0 to 3, with positive grades covering exactly the expected chunks. Zero can mark an explicitly judged irrelevant chunk in scope. |
| `unjudged` | Empty expected IDs and no grades. Review is pending and the query is ineligible for quality metrics. |
| `no_evidence` | Empty expected IDs and no grades. Reviewers verified the absence of relevant evidence in scope. Report separately from answerable-query metrics. |

For the real benchmark, supply both input files from an approved data location.
Freeze the corpus, chunk it reproducibly, retain its source bytes and stable IDs,
and give labelers access to the exact eligible chunk inventory. Select about 50
representative answerable questions before inspecting model rankings, covering
exact wording, paraphrases, mixed queries, and multi-document or document-scoped
questions. Keep pilot questions separate. Have two reviewers label independently
while blinded to both benchmark arms, adjudicate disagreements, and freeze the
judgments, rubric, and provenance with the corpus manifest. A `no_evidence` status
records the outcome of that review. Input validation checks its consistency with
the labels supplied. Retain private texts and annotation records in the approved
data location.

## Offline paired runner

Call `loreforge.evaluation.live_runner.run_paired_benchmark()` with a validated
`BenchmarkDataset`, a controlled candidate provider, and a `RerankerProvider`.
The candidate provider accepts a `HybridSearchRequest`, the query's
`RetrievalFilter`, and the RRF constant and returns a `HybridSearchResponse` in
RRF order. `PairedRunConfig` defaults to semantic/lexical/fused depths of
10/10/10 and an RRF constant of 60. The final cutoff is 5. Reports record these
settings and the declared dataset, corpus, and model identifiers. Callers supply
the actual providers and control their configuration.

Each judged query triggers one retrieval call. The runner checks that the
response matches the query, fits the requested depth, and contains only chunk
and document IDs within the query's scoped corpus. Both arms receive the same
candidate tuple. The baseline keeps RRF order, and the reranked arm scores the
full pool before taking five. The existing scorer receives only the top five
IDs for Recall@5, MRR@5, and optional nDCG@5. Aggregate quality averages use
successful pairs with per-metric counts. A binary-only query contributes to
recall and MRR, and nDCG uses the graded subset. Unjudged and verified
no-evidence queries are recorded and counted separately without provider calls.

Each query records candidate and final IDs and ranks, per-arm quality, and
reranked-minus-baseline deltas where both arms complete. Failed attempts retain
their measured stage time and a failure category, and a reranker failure keeps
the completed baseline. An empty candidate pool is a completed pair with zero
quality on judged queries and no reranker scoring call.

The runner measures the retrieval provider call, passthrough selection, and
reranking as separate intervals. It rejects nonfinite or backward clock readings
across the run. Baseline end-to-end latency is calculated per query as retrieval
plus selection. Reranked end-to-end latency is calculated as the same retrieval
time plus the reranking stage, including request construction, scoring, and
ordering. Measuring one pair executes retrieval only once.
Reranking-only latency is unavailable for empty pools, while reranked
end-to-end latency includes the empty-stage overhead. Candidate verification,
metric scoring, and report construction are outside timed stages. Latency
p50/p95 use nearest rank on each series of individual observations, with arm
totals calculated before taking percentiles. Sample counts include only
successful observations for that series and can differ between arms. Empty
series report a count of zero and absent statistics.

The runner returns one in-memory report for one pass in dataset order. Corpus
artifact verification, model warm-up, repeated-run orchestration, and report
export remain separate from this API.

## Local real-pipeline profile

Use a Git checkout and the existing locked Python 3.13 environment. Supply the
approved manifest and judged dataset, a standalone SQLite backup, and two
pre-staged standalone model directories. This profile uses the same SQLAlchemy
retrieval repositories, exact cosine search, BM25, RRF, and local CrossEncoder as
LoreForge. It measures the SQLite CPU runtime. PostgreSQL latency requires its
own run and environment.

Prepare the SQLite backup in a separate offline process. Initialize LoreForge's
SQLAlchemy schema with `Base.metadata.create_all(engine)` against a fresh
SQLite file. Use the existing ingestion/chunking and `embed_chunks()` helpers
with the manifest's stable document IDs, chunking settings, and pinned document
embedding model. Persist the catalog, chunks, and embeddings using the existing
SQLAlchemy repositories. Record original source hashes during preparation and
freeze the database with no active writers or `-wal`, `-shm`, or `-journal`
files. Retain the SHA-256 of the approved backup with the corpus artifacts.

Use a lowercase SHA-256 model tree digest as the manifest revision, or supply
`--embedding-tree-sha256` and `--reranker-tree-sha256` as appropriate for
commit-pinned models. For a commit revision, obtain the trusted tree digest
from the process that exported that revision. The digest function
`loreforge.evaluation.live_integration.model_tree_sha256(Path(...))` hashes each
relative POSIX path, a NUL byte, and that file's binary SHA-256 digest, in sorted
path order. Use standalone model copies with links dereferenced and built-in
text modules. Preflight rejects custom module declarations, module paths outside
the snapshot, external base adapters, and alternate tokenizer references. It
checks the pins again after the synthetic probes, before allowing measured
queries. The SQLite pin is also rechecked after a measured pass. Provenance
linking vectors to the declared document embedding model, original source bytes,
and a named upstream model commit comes from the approved preparation records.

Run this in a fresh process from the checkout with local paths and actual pins:

```powershell
.\.venv\Scripts\python.exe -m loreforge.evaluation.live_cli `
  --dataset queries.json --corpus corpus.json `
  --database benchmark.sqlite --database-sha256 '<approved-sha256>' `
  --embedding-dir embedding-model --reranker-dir reranker-model `
  --threads 1
```

The default command preflights the corpus and local models, including short
synthetic inference calls outside measured time, then writes metadata JSON to
stdout. The probe question is distinct from the judged queries. It warms the
model processes, and corpus verification warms SQLite and OS caches. Reported
latency includes query embedding, SQLite reads, temporary index construction,
search and fusion, and the measured reranking stage. It excludes preflight and
is neither a cold-start measurement nor a PostgreSQL timing. Add `--run` to
execute one paired pass and include its report. Exit
status `0` means success, `1` means the run recorded query failures, and `2`
means an input, preflight, or execution error. Use explicit safe dataset and
query identifiers. The JSON includes IDs, metrics, timings, failure categories,
artifact digests, model IDs, Git revision and dirty flag, Python and dependency
versions, retrieval settings, and device/thread settings.

The CLI opens SQLite in read-only, immutable mode. That mode assumes the backup
is frozen and does not provide a consistent snapshot against concurrent writers.
Model loading uses offline and local-file flags with remote code disabled. It
leaves `.env` and application configuration untouched. Preflight
checks exact catalog and chunk membership, chunk text digests, stored vector
dimensions and usability, and compatibility with query embeddings. Run on a
clean checkout for reproducible provenance and keep all inputs frozen for the
duration. This profile performs one pass with a synthetic warm-up. Repeated runs
and variability analysis require separate orchestration.

## Acme pilot corpus preparation

The five checked-in Acme PDFs are approved for the pilot. Their exact paths and
byte SHA-256 pins are in [`pilot_corpus.py`](../src/loreforge/evaluation/pilot_corpus.py).
[`inventory.json`](../demo-data/lf-eval-001-pilot/inventory.json) records page and
chunk positions, source and normalized text hashes, chunking, and parser
provenance. [`corpus.json`](../demo-data/lf-eval-001-pilot/corpus.json) is the
validated v1 manifest to which pilot judgments must bind. The Windows
checkout converts all five source blobs to CRLF, which triggered pypdf
`incorrect startxref pointer(1)` and object-stream recovery during the audit.
Preparation ingests the exact pinned Git blob bytes. It reverses CRLF conversion
only when the result matches the pinned digest and the original is its exact
CRLF rendering. With pypdf 6.14.2, the pinned bytes yielded 23 pages and 52
chunks without those warnings. Freeze the exact source bytes and parser version.
A repaired or regenerated PDF changes the source hash and requires a new
snapshot and judgment review.

Document IDs use UUIDv5 with the namespace recorded in the inventory and the
name `{source_path}:{source_sha256}`, where the path is relative to the checkout
with POSIX separators. The existing ingestion pipeline applies 1,000-character
chunks with 150 characters of overlap. Its chunk IDs bind the document ID,
page, chunk index, settings, and exact normalized text. Source pins are checked
before parsing. Both JSON files can be regenerated without a model into a new
directory with an existing parent:

```powershell
.\.venv\Scripts\python.exe -m loreforge.evaluation.pilot_corpus --output-dir pilot-rebuild
```

The manifest pins the upstream [MiniLM encoder revision](https://huggingface.co/sentence-transformers/all-MiniLM-L6-v2/tree/1110a243fdf4706b3f48f1d95db1a4f5529b4d41)
and [CrossEncoder revision](https://huggingface.co/cross-encoder/ms-marco-MiniLM-L6-v2/tree/233902d25c440f23af6f7d6e94d2946bac0bee0a)
with batches of eight. These are preparation settings, and the JSON inventory
does not certify local model files or stored vectors.

Once separately authorized and supplied with the approved standalone encoder
export and its trusted tree digest, the same command can build the SQLite store:

```powershell
.\.venv\Scripts\python.exe -m loreforge.evaluation.pilot_corpus `
  --output-dir pilot-with-vectors --build-store `
  --encoder-dir embedding-model --encoder-tree-sha256 '<trusted-sha256>'
```

The opt-in mode verifies the encoder before initializing it and again after
embedding. It uses the local-only CPU adapter at one thread and verifies the
stored membership, text hashes, and vectors. A successful build publishes
`benchmark.sqlite` and `provenance.json` with the two JSON files. Provenance
records the actual encoder tree digest, dimensions, runtime settings,
dependency versions, lockfile hash, and frozen database and manifest digests.
Use a new directory on local storage. The command rejects network and URL
output paths, preserves an existing output directory, and publishes no partial
artifacts on failure.

## Offline retrieval comparison

Use the live CLI with `--run --arms bm25 vector hybrid`. Omit the reranker
options. BM25 uses durable lexical search, vector uses durable cosine search
over frozen vectors, and hybrid uses the existing durable reciprocal rank
fusion with its default constant of 60. The comparison has no CrossEncoder
stage. The existing paired reranking mode remains available without
`--arms`. Each selected arm receives the same query and document scope.

Pass the primary label set with `--dataset` and an optional separate label set
with `--provisional-dataset`. Both datasets use the version 1 judgment schema
and the same corpus manifest. Depth defaults to 10 for
BM25, vector and the fused output. If changed, set all three depth options
to the same value of at least five.

Recall@5 counts retrieved chunks with grade above zero among the top five
and divides by all relevant in-scope chunks. nDCG@5 discounts gains of
`2**grade - 1` by `log2(rank + 1)` and divides by the ideal top-five gain.
Means weight each scored question equally within its label group. nDCG uses
only queries with grades. Per-arm latency spans durable retrieval and
includes query encoding for vector and hybrid. One synthetic encoder
warm-up runs before timing. Model initialization, preflight and metric
computation are outside the timed interval. p50 and p95 use nearest rank.

## Acme pilot evidence

The three-arm retrieval pilot contains eight human-reviewed queries. One query
was labeled by a human. The project owner confirmed that they personally
reviewed, verified, and approved the seven initially AI-assisted relevance
judgments. The existing reports retain their original groups, named `primary`
and `ai_provisional` by the CLI. These group names record the input provenance.
The eight-query pilot is too small to establish a general ranking advantage.
[LF-EVAL-001 engineering notes](agent/CURRENT_TASK.md#remaining-implementation-boundary)

The [corpus manifest](../demo-data/lf-eval-001-pilot/corpus.json) and
[inventory](../demo-data/lf-eval-001-pilot/inventory.json) document the frozen
corpus inputs and preparation provenance. The pilot judgments, SQLite snapshot,
and run reports are local artifacts. The committed
[schema examples](#live-retrieval-benchmark-inputs) use synthetic judgments.
The Acme comparison has no reranking stage, so evidence about CrossEncoder
effects requires a separate paired study. Latency from this profile describes
the warmed SQLite CPU runtime, with generation outside the timed stages.

### Replay the archived comparison

The [v1 replay manifest](../demo-data/lf-eval-001-pilot/replay-v1.json) pins the
checkout source tree, raw Git blobs, archived results and datasets, read-only
SQLite snapshot, and standalone encoder. Git blob hashes use repository bytes.
An exact CRLF checkout conversion is accepted. The canonical corpus digest is
separate from the raw JSON file hash.

Use Python 3.13 and the locked project environment. For a like-for-like replay,
match the recorded package versions and CPU build of PyTorch in the manifest.
Obtain the following files through an approved channel and place them under a
local artifact root using their manifest paths:

- `benchmark-results-v1/` contains both original label datasets, the source AI
  CSV, the original report and results, and the original provenance.
- `sqlite-store/` contains the original standalone database and its preparation
  provenance. Rebuilding a store can produce a different file hash.
- `provenance/artifact-verification.json` records how the local models were
  verified. The comparison needs only the ten pinned files under `encoder/`.
  Obtain the encoder from its [pinned upstream revision](https://huggingface.co/sentence-transformers/all-MiniLM-L6-v2/tree/1110a243fdf4706b3f48f1d95db1a4f5529b4d41)
  or an approved local cache, preserving the listed relative paths.

From a checkout with this replay script, use an unused worktree and output path.
Set `$artifacts` to the approved local artifact root.

```powershell
$checkout = Join-Path ([IO.Path]::GetTempPath()) 'loreforge-lf-eval-004-replay-6493b7a'
$output = Join-Path ([IO.Path]::GetTempPath()) 'LF-EVAL-004-replay-v1.json'
git worktree add --detach $checkout 6493b7a311034219a002e8c01c662bd2896275c3
.\.venv\Scripts\python.exe -B scripts/replay_acme_pilot.py --checkout $checkout --artifacts $artifacts --verify-only
.\.venv\Scripts\python.exe -B scripts/replay_acme_pilot.py --checkout $checkout --artifacts $artifacts --output $output
```

The script requires a clean worktree, the same `HEAD:src` Git tree as the
reference checkout, and matching hashes for the individually pinned files,
including the lockfile and corpus inputs. The reference commit names a known
checkout. Other commits with the same source tree and pinned inputs are
accepted, and the report records the commit actually used.

The existing offline CLI runs with one CPU thread. The script compares all 24
ranked outputs, quality metrics, settings, and input pins against the archive
before writing the new report. A failed replay or comparison leaves the
requested output path untouched.
Elapsed times and runtime metadata are retained in the new report and excluded
from equality. The historical report recorded a dirty checkout at `6e168bb`.
Its two comparison source hashes match the committed source used for replay.

The Phase 2A replay ran the commands above with the existing project virtual
environment on Windows AMD64, Python 3.13.13, SQLite 3.50.4, PyTorch
2.13.0+cpu, and Sentence Transformers 5.6.0. The package versions in the
new report matched the historical run. The merged commit
`0ebfee7fc383f1158aa981218e820b011e1b334a` has the same Git tree and can
be used for the detached checkout if the recorded revision is unavailable.
The first verification stopped at
Git's ownership check because the detached worktree and the verifier ran as
different Windows accounts. For the retry, the PowerShell process set
`GIT_CONFIG_COUNT=1`, `GIT_CONFIG_KEY_0=safe.directory`, and
`GIT_CONFIG_VALUE_0=$checkout.Replace('\','/')` for that known worktree.
Verification and replay passed. All 24 ranked outputs and quality metrics
matched, with `git_dirty=false`. The new local report SHA-256 is
`af4946c48eb8145ac0b9698f8d2690b3b01c5b9869bad4f449031000500cd3cd`.

The manifest and instructions contain no dataset contents or model bytes. The
encoder's upstream metadata declares Apache-2.0. Use upstream distribution
for the model, subject to its license terms. No redistribution grant for the
Acme PDFs or derived corpus artifacts was established in this review. The PDFs
being tracked in Git does not establish such a grant. Treat the SQLite snapshot,
labels, archived reports, and provenance as local until the rights holder
approves a reviewed bundle. The raw reports and provenance can expose local
paths or identifiers.
