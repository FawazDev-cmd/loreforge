from dataclasses import dataclass
from datetime import datetime, timezone
from hashlib import sha256
from json import dumps, loads
from os import environ
from pathlib import Path
from types import SimpleNamespace
from uuid import UUID

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.engine import URL
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import sessionmaker

from loreforge.catalog import CatalogEntry, DocumentStatus
from loreforge.database import (
    SqlAlchemyCatalogRepository,
    SqlAlchemyChunkRepository,
    SqlAlchemyEmbeddingRepository,
    SqlAlchemyRetrievalRepository,
)
from loreforge.database.base import Base
from loreforge.documents import DocumentChunk, DocumentSource
from loreforge.embeddings.models import EmbeddingVector
from loreforge.embeddings.pipeline import EmbeddedChunk
from loreforge.evaluation import live_cli
from loreforge.evaluation.live_dataset import ModelSnapshot, load_corpus_manifest
from loreforge.evaluation.live_integration import (
    PreflightError,
    bind_durable_retrieval,
    file_sha256,
    model_tree_sha256,
    open_benchmark_store,
    verify_corpus_rows,
    verify_model_snapshot,
)
from loreforge.retrieval.filters import RetrievalFilter
from loreforge.retrieval.hybrid_models import HybridSearchRequest

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "evaluation"


@dataclass(frozen=True)
class Inputs:
    manifest: Path
    dataset: Path
    database: Path
    embedding_dir: Path
    reranker_dir: Path

    def arguments(self) -> list[str]:
        return [
            "--dataset",
            str(self.dataset),
            "--corpus",
            str(self.manifest),
            "--database",
            str(self.database),
            "--database-sha256",
            file_sha256(self.database),
            "--embedding-dir",
            str(self.embedding_dir),
            "--reranker-dir",
            str(self.reranker_dir),
        ]


@pytest.fixture
def inputs(tmp_path: Path) -> Inputs:
    manifest = loads(
        (FIXTURES / "live_corpus_manifest.json").read_text(encoding="utf-8")
    )
    labels = loads((FIXTURES / "live_dataset.json").read_text(encoding="utf-8"))
    for key, directory in (
        ("embedding_model", "encoder"),
        ("reranker_model", "reranker"),
    ):
        artifact = tmp_path / directory
        artifact.mkdir()
        (artifact / "stand-in.txt").write_text(key, encoding="utf-8")
        manifest[key]["revision"] = model_tree_sha256(artifact)
    db = tmp_path / "bench #1.sqlite"
    engine = create_engine(URL.create("sqlite+pysqlite", database=str(db)))
    try:
        Base.metadata.create_all(engine)
        sessions = sessionmaker(bind=engine, expire_on_commit=False)
        for doc in manifest["documents"]:
            document_id = UUID(doc["document_id"])
            SqlAlchemyCatalogRepository(sessions).add(
                CatalogEntry(
                    document_id,
                    "synthetic.pdf",
                    datetime(2020, 1, 1, tzinfo=timezone.utc),
                    1,
                    len(doc["chunks"]),
                    DocumentStatus.UPLOADED,
                )
            )
            chunks = []
            for index, raw_chunk in enumerate(doc["chunks"]):
                chunk_text = (
                    "Borrow a book for two weeks." if index == 0 else "Cards are blue."
                )
                raw_chunk["text_sha256"] = sha256(chunk_text.encode()).hexdigest()
                chunks.append(
                    DocumentChunk(
                        UUID(raw_chunk["chunk_id"]),
                        document_id,
                        DocumentSource("synthetic.pdf", "application/pdf", 1),
                        1,
                        index,
                        chunk_text,
                    )
                )
            SqlAlchemyChunkRepository(sessions).add(tuple(chunks))
            SqlAlchemyEmbeddingRepository(sessions).add(
                tuple(
                    EmbeddedChunk(
                        chunk, EmbeddingVector(chunk.chunk_id, (1.0, float(index)))
                    )
                    for index, chunk in enumerate(chunks)
                )
            )
    finally:
        engine.dispose()
    corpus_path = tmp_path / "manifest.json"
    corpus_path.write_text(dumps(manifest), encoding="utf-8")
    labels["corpus_manifest_sha256"] = load_corpus_manifest(corpus_path).manifest_sha256
    labels_path = tmp_path / "queries.json"
    labels_path.write_text(dumps(labels), encoding="utf-8")
    return Inputs(
        corpus_path, labels_path, db, tmp_path / "encoder", tmp_path / "reranker"
    )


class FakeModels:
    def __init__(
        self,
        monkeypatch: pytest.MonkeyPatch,
        *,
        vector: tuple[float, ...] = (1.0, 0.0),
        failure: str | None = None,
    ) -> None:
        self.vector = vector
        self.failure = failure
        self.queries: list[str] = []
        self.batches: list[tuple[tuple[str, str], ...]] = []
        self.constructed: list[tuple[Path, dict[str, object]]] = []
        for key in (
            "HF_HUB_OFFLINE",
            "TRANSFORMERS_OFFLINE",
            "HF_HUB_DISABLE_TELEMETRY",
            "HF_HUB_DISABLE_IMPLICIT_TOKEN",
            "TOKENIZERS_PARALLELISM",
            "OMP_NUM_THREADS",
            "MKL_NUM_THREADS",
        ):
            monkeypatch.setenv(key, "0")
        threads: dict[str, int] = {}
        modules = {
            "torch": SimpleNamespace(
                set_num_threads=lambda value: threads.update(intra=value),
                set_num_interop_threads=lambda value: threads.update(inter=value),
                get_num_threads=lambda: threads["intra"],
                get_num_interop_threads=lambda: threads["inter"],
            ),
            "sentence_transformers": SimpleNamespace(
                SentenceTransformer=self.load, CrossEncoder=self.load
            ),
        }
        monkeypatch.setattr(live_cli, "import_module", modules.__getitem__)

    def load(self, path: str, **options: object) -> "FakeModels":
        assert environ["HF_HUB_OFFLINE"] == environ["TRANSFORMERS_OFFLINE"] == "1"
        self.constructed.append((Path(path), options))
        return self

    def encode_query(
        self, texts: tuple[str, ...], *, batch_size: int
    ) -> tuple[tuple[float, ...], ...]:
        assert batch_size == 32
        self.queries.extend(texts)
        if self.failure == "retrieval" and len(self.queries) > 1:
            raise RuntimeError("private backend details")
        return (self.vector,)

    def predict(
        self, pairs: tuple[tuple[str, str], ...], *, batch_size: int
    ) -> tuple[float, ...]:
        assert batch_size == 32
        self.batches.append(pairs)
        if self.failure == "reranking" and len(self.batches) > 1:
            raise RuntimeError("private backend details")
        return tuple(float(index) for index in range(len(pairs)))


def test_retrieval_arms_match_durable_scope_and_paired_hybrid(
    inputs: Inputs,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    models = FakeModels(monkeypatch)
    args = inputs.arguments()
    comparison = args[:-2] + ["--run", "--arms", "bm25", "vector", "hybrid"]
    assert live_cli.main(comparison) == 0
    result = loads(capsys.readouterr().out)
    report = result["groups"]["primary"]
    assert report["k"] == 5 and report["depth"] == 10
    assert list(report["arms"]) == ["bm25", "vector", "hybrid"]
    assert [path for path, _ in models.constructed] == [inputs.embedding_dir]
    assert len(models.queries) == 5 and not models.batches
    scoped_ids = set()
    for doc in load_corpus_manifest(inputs.manifest).documents:
        if doc.document_id == UUID("00000000-0000-4000-8000-0000000000d1"):
            scoped_ids = {str(chunk.chunk_id) for chunk in doc.chunks}
    for arm in report["arms"].values():
        assert arm["judged_count"] == arm["latency"]["count"] == 2
        assert arm["queries"][0]["recall_at_5"] == 1
        assert set(arm["queries"][0]["ranked_chunk_ids"]) <= scoped_ids
    assert live_cli.main(args + ["--run"]) == 0
    paired = loads(capsys.readouterr().out)["report"]["queries"]
    assert [row["ranked_chunk_ids"] for row in report["arms"]["hybrid"]["queries"]] == [
        [item["chunk_id"] for item in row["candidates"]]
        for row in paired
        if row["candidates"] is not None
    ]


def test_bm25_only_does_not_load_models(
    inputs: Inputs, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    models = FakeModels(monkeypatch)
    args = inputs.arguments()[:-2]
    assert live_cli.main(args + ["--run", "--arms", "bm25"]) == 0
    report = loads(capsys.readouterr().out)["groups"]["primary"]
    assert list(report["arms"]) == ["bm25"]
    assert not models.constructed
    assert live_cli.main(args + ["--run", "--arms", "bm25", "bm25"]) == 2
    assert "distinct" in capsys.readouterr().err


def test_default_preflight_checks_runtime_without_measuring_queries(
    inputs: Inputs,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    models = FakeModels(monkeypatch)
    assert live_cli.main(inputs.arguments() + ["--threads", "2"]) == 0
    result = loads(capsys.readouterr().out)

    assert len(models.queries) == len(models.batches) == 1
    assert result["report"] is None
    assert result["dataset_sha256"] == file_sha256(inputs.dataset)
    assert (
        result["corpus_manifest_sha256"]
        == load_corpus_manifest(inputs.manifest).manifest_sha256
    )
    assert result["database_sha256"] == file_sha256(inputs.database)
    assert len(result["runtime"]["git_commit"]) in (40, 64)
    assert (
        result["runtime"]["device"] == "cpu" and result["runtime"]["torch_threads"] == 2
    )
    assert result["retrieval"]["top_k"] == 5 and result["retrieval"]["rrf_k"] == 60
    assert [path for path, _ in models.constructed] == [
        inputs.embedding_dir,
        inputs.reranker_dir,
    ]
    assert all(
        options["local_files_only"] and not options["trust_remote_code"]
        for _, options in models.constructed
    )


@pytest.mark.parametrize("failure", [None, "retrieval", "reranking"])
def test_opt_in_run_uses_durable_scope_and_retains_baseline_on_failure(
    inputs: Inputs,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    failure: str | None,
) -> None:
    models = FakeModels(monkeypatch, failure=failure)
    original_db_hash = file_sha256(inputs.database)
    assert live_cli.main(inputs.arguments() + ["--run", "--rrf-k", "7"]) == int(
        failure is not None
    )
    captured = capsys.readouterr()
    result = loads(captured.out)
    graded, binary, unjudged, no_evidence = result["report"]["queries"]

    assert len(models.queries) == 3  # preflight and two judged queries
    assert len(models.batches) == (1 if failure == "retrieval" else 3)
    scope = load_corpus_manifest(inputs.manifest).documents[0]
    if failure == "retrieval":
        assert graded["candidates"] is graded["baseline"] is None
    else:
        assert {item["chunk_id"] for item in graded["candidates"]} == {
            str(chunk.chunk_id) for chunk in scope.chunks
        }
        assert graded["baseline"]["results"] == graded["candidates"][:5]
    assert (graded["reranked"] is None) is (failure is not None)
    assert graded["failure"] == binary["failure"] == failure
    assert unjudged["candidates"] is no_evidence["candidates"] is None
    assert result["report"]["config"]["rrf_k"] == 7
    assert result["report"]["baseline_quality"]["recall_at_5"]["count"] == (
        0 if failure else 2
    )
    assert "private backend details" not in captured.out + captured.err
    assert "Borrow a book" not in captured.out
    assert file_sha256(inputs.database) == original_db_hash


@pytest.mark.parametrize(
    ("change", "error"),
    [
        ("database pin", "SHA-256"),
        ("model bytes", "model tree digest"),
        ("dimension probe", "embedding dimensions"),
        ("scope", "missing from the corpus"),
        ("snapshot", "manifest digest does not match"),
        ("rrf", "positive integer"),
        ("threads", "thread count must be positive"),
        ("journal", "without journal files"),
        ("unavailable", "local SQLite file"),
        ("corrupt SQLite", "not a SQLite file"),
        ("database URL", "local SQLite"),
    ],
)
def test_preflight_rejects_mismatched_inputs(
    inputs: Inputs,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    change: str,
    error: str,
) -> None:
    models = FakeModels(
        monkeypatch, vector=(1.0,) if change == "dimension probe" else (1.0, 0.0)
    )
    arguments = inputs.arguments()
    if change == "database pin":
        arguments[arguments.index("--database-sha256") + 1] = "0" * 64
    elif change == "model bytes":
        (inputs.embedding_dir / "stand-in.txt").write_text(
            "different weights", encoding="utf-8"
        )
    elif change == "scope":
        data = loads(inputs.dataset.read_text(encoding="utf-8"))
        data["queries"][0]["document_ids"] = [str(UUID(int=42))]
        inputs.dataset.write_text(dumps(data), encoding="utf-8")
    elif change == "snapshot":
        data = loads(inputs.dataset.read_text(encoding="utf-8"))
        data["corpus_manifest_sha256"] = "0" * 64
        inputs.dataset.write_text(dumps(data), encoding="utf-8")
    elif change == "rrf":
        arguments += ["--rrf-k", "0"]
    elif change == "threads":
        arguments += ["--threads", "0"]
    elif change == "journal":
        inputs.database.with_name(inputs.database.name + "-wal").touch()
    elif change == "unavailable":
        arguments[arguments.index("--database") + 1] = str(
            inputs.database.with_name("missing.sqlite")
        )
    elif change == "corrupt SQLite":
        inputs.database.write_bytes(b"not SQLite")
        arguments = inputs.arguments()
    elif change == "database URL":
        arguments[arguments.index("--database") + 1] = (
            "postgresql://example.invalid/benchmark"
        )

    assert live_cli.main(arguments + ["--run"]) == 2
    captured = capsys.readouterr()
    assert captured.out == "" and error in captured.err
    assert len(models.queries) == (1 if change == "dimension probe" else 0)


@pytest.mark.parametrize(
    ("filename", "contents", "message"),
    [
        (
            "modules.json",
            '[{"type":"synthetic.CustomModule","path":""}]',
            "built-in benchmark modules",
        ),
        (
            "modules.json",
            '[{"type":"sentence_transformers.models.Pooling","path":"../other"}]',
            "outside its snapshot",
        ),
        ("modules.json", "not JSON", "invalid model configuration"),
        ("adapter_config.json", "{}", "standalone models"),
        (
            "sentence_bert_config.json",
            '{"tokenizer_name_or_path":"other"}',
            "alternate tokenizer",
        ),
    ],
)
def test_model_preflight_rejects_pinned_but_unsafe_layouts(
    inputs: Inputs, filename: str, contents: str, message: str
) -> None:
    (inputs.embedding_dir / filename).write_text(contents, encoding="utf-8")
    snapshot = ModelSnapshot(
        "synthetic/model", model_tree_sha256(inputs.embedding_dir), 32
    )
    with pytest.raises(PreflightError, match=message):
        verify_model_snapshot(snapshot, inputs.embedding_dir, None)


def test_preflight_accepts_builtin_text_modules(inputs: Inputs) -> None:
    modules = [
        {"type": "sentence_transformers.models.Transformer", "path": ""},
        {"type": "sentence_transformers.models.Pooling", "path": "1_Pooling"},
        {"type": "sentence_transformers.models.Normalize", "path": "2_Normalize"},
    ]
    (inputs.embedding_dir / "modules.json").write_text(dumps(modules), encoding="utf-8")
    digest = model_tree_sha256(inputs.embedding_dir)
    snapshot = ModelSnapshot("synthetic/model", digest, 32)

    assert verify_model_snapshot(snapshot, inputs.embedding_dir, None) == digest


@pytest.mark.parametrize("changed", ["database", "model"])
@pytest.mark.parametrize("execute", [False, True])
def test_preflight_rejects_artifact_changes_during_probe(
    inputs: Inputs,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    changed: str,
    execute: bool,
) -> None:
    models = FakeModels(monkeypatch)
    encode = models.encode_query

    def change_then_encode(
        texts: tuple[str, ...], *, batch_size: int
    ) -> tuple[tuple[float, ...], ...]:
        if changed == "database":
            inputs.database.with_name(inputs.database.name + "-wal").touch()
        else:
            (inputs.embedding_dir / "stand-in.txt").write_text(
                "changed", encoding="utf-8"
            )
        return encode(texts, batch_size=batch_size)

    monkeypatch.setattr(models, "encode_query", change_then_encode)
    assert live_cli.main(inputs.arguments() + (["--run"] if execute else [])) == 2
    captured = capsys.readouterr()
    assert captured.out == ""
    assert (
        "without journal files" if changed == "database" else "model tree digest"
    ) in captured.err
    assert len(models.queries) == 1


def test_preflight_question_is_disjoint_from_measured_questions(
    inputs: Inputs,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    models = FakeModels(monkeypatch)
    data = loads(inputs.dataset.read_text(encoding="utf-8"))
    question = "Which color is the practice card?"
    data["queries"][0]["question"] = question
    inputs.dataset.write_text(dumps(data), encoding="utf-8")

    assert live_cli.main(inputs.arguments() + ["--run"]) == 0
    assert models.queries.count(question) == 1
    assert models.batches[0][0][0] == models.queries[0] != question
    assert loads(capsys.readouterr().out)["report"] is not None


@pytest.mark.parametrize(
    ("sql", "error"),
    [
        ("DELETE FROM documents", "document membership"),
        ("DELETE FROM document_chunks", "chunk membership"),
        ("DELETE FROM embeddings", "embeddings must cover"),
        (
            "UPDATE document_chunks SET text = 'different text'",
            "chunk text does not match",
        ),
        ("UPDATE embeddings SET \"values\" = '[0.0, 0.0]'", "cosine similarity"),
        ("UPDATE embeddings SET dimensions = 3", "embedding dimensions"),
    ],
)
def test_store_preflight_rejects_content_even_with_a_valid_file_pin(
    inputs: Inputs, sql: str, error: str
) -> None:
    engine = create_engine(URL.create("sqlite+pysqlite", database=str(inputs.database)))
    try:
        with engine.begin() as connection:
            connection.execute(text(sql))
    finally:
        engine.dispose()
    with open_benchmark_store(
        inputs.database, expected_sha256=file_sha256(inputs.database)
    ) as sessions:
        with pytest.raises(PreflightError, match=error):
            verify_corpus_rows(sessions, load_corpus_manifest(inputs.manifest))


def test_read_only_store_and_adapter_keep_requested_rrf_depth(inputs: Inputs) -> None:
    class Embedder:
        def embed_query(self, question: str) -> EmbeddingVector:
            return EmbeddingVector(UUID(int=1), (1.0, 0.0))

    doc = load_corpus_manifest(inputs.manifest).documents[0]
    with open_benchmark_store(
        inputs.database, expected_sha256=file_sha256(inputs.database)
    ) as sessions:
        with sessions() as session, pytest.raises(OperationalError, match="readonly"):
            session.execute(text("DELETE FROM embeddings"))
        provider = bind_durable_retrieval(
            embedder=Embedder(),
            repository=SqlAlchemyRetrievalRepository(
                chunk_repository=SqlAlchemyChunkRepository(sessions),
                embedding_repository=SqlAlchemyEmbeddingRepository(sessions),
            ),
        )
        response = provider(
            request=HybridSearchRequest(
                "Borrow a book", top_k=1, semantic_top_k=1, lexical_top_k=1
            ),
            filters=RetrievalFilter(document_ids=(doc.document_id,)),
            rrf_k=7,
        )
    (hit,) = response.results
    assert hit.chunk.chunk_id == doc.chunks[0].chunk_id
    assert hit.fused_score == 2 / 8 and len(hit.contributions) == 2


def test_commit_pinned_model_requires_independent_tree_digest(inputs: Inputs) -> None:
    snapshot = ModelSnapshot("synthetic/model", "a" * 40, 32)
    with pytest.raises(PreflightError, match="trusted SHA-256"):
        verify_model_snapshot(snapshot, inputs.embedding_dir, None)
    expected = sha256(
        b"stand-in.txt\0" + sha256(b"embedding_model").digest()
    ).hexdigest()
    assert verify_model_snapshot(snapshot, inputs.embedding_dir, expected) == expected
