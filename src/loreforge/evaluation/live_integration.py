"""Local benchmark artifact checks and adapters to the durable retrieval stack."""

import sqlite3
from collections.abc import Collection, Iterator
from contextlib import contextmanager
from hashlib import file_digest, sha256
from json import loads
from math import isfinite
from pathlib import Path, PureWindowsPath
from re import fullmatch
from uuid import UUID

from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from loreforge.database.engine import SessionFactory
from loreforge.database.models import (
    DocumentChunkRecord,
    DocumentRecord,
    EmbeddingRecord,
)
from loreforge.database.retrieval import SqlAlchemyEmbeddingRepository
from loreforge.embeddings.provider import QueryEmbeddingProvider
from loreforge.evaluation.live_dataset import CorpusManifest, ModelSnapshot
from loreforge.evaluation.live_runner import CandidateProvider
from loreforge.reranking.models import RerankingRequest
from loreforge.reranking.provider import RerankerProvider
from loreforge.retrieval.durable import durable_hybrid_search
from loreforge.retrieval.filters import RetrievalFilter
from loreforge.retrieval.hybrid_models import HybridSearchRequest, HybridSearchResponse
from loreforge.retrieval.repository import RetrievalRepository
from loreforge.vector_index.similarity import SimilarityError, cosine_similarity


class PreflightError(ValueError):
    """Benchmark inputs or their local runtime failed verification."""


# Sentence Transformers 5.6 can load repository-local Python modules even with
# trust_remote_code=False. This profile supports the built-in text pipelines.
_TEXT_MODEL_MODULES = frozenset(
    {
        "sentence_transformers.models.Transformer",
        "sentence_transformers.models.Pooling",
        "sentence_transformers.models.Normalize",
        "sentence_transformers.base.modules.Transformer",
        "sentence_transformers.base.modules.transformer.Transformer",
        "sentence_transformers.sentence_transformer.modules.Transformer",
        "sentence_transformers.sentence_transformer.modules.Pooling",
        "sentence_transformers.sentence_transformer.modules.pooling.Pooling",
        "sentence_transformers.sentence_transformer.modules.Normalize",
        "sentence_transformers.sentence_transformer.modules.normalize.Normalize",
        "sentence_transformers.cross_encoder.modules.Transformer",
        "sentence_transformers.cross_encoder.modules.LogitScore",
        "sentence_transformers.cross_encoder.modules.logit_score.LogitScore",
    }
)


def bind_durable_retrieval(
    *, embedder: QueryEmbeddingProvider, repository: RetrievalRepository
) -> CandidateProvider:
    """Adapt the existing durable hybrid search to the paired runner."""

    def retrieve(
        *, request: HybridSearchRequest, filters: RetrievalFilter, rrf_k: int
    ) -> HybridSearchResponse:
        return durable_hybrid_search(
            request=request,
            semantic_provider=embedder,
            repository=repository,
            filters=filters,
            rrf_k=rrf_k,
        )

    return retrieve


def file_sha256(path: Path) -> str:
    with path.open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


def model_tree_sha256(directory: Path) -> str:
    """Hash relative paths and file contents in a standalone model snapshot."""
    root = _local_path(directory)
    if not root.is_dir():
        msg = "model snapshot must be a local directory"
        raise PreflightError(msg)
    files: list[Path] = []

    def raise_walk_error(error: OSError) -> None:
        raise error

    for parent, dirs, names in root.walk(on_error=raise_walk_error):
        for name in (*dirs, *names):
            path = parent / name
            if path.is_symlink() or path.is_junction():
                msg = "model snapshots must use standalone files without links"
                raise PreflightError(msg)
        for name in names:
            path = parent / name
            if not path.is_file():
                msg = "model snapshot contains a non-regular file"
                raise PreflightError(msg)
            files.append(path.relative_to(root))
    if not files:
        msg = "model snapshot is empty"
        raise PreflightError(msg)
    tree = sha256()
    for relative in sorted(files, key=Path.as_posix):
        tree.update(relative.as_posix().encode("utf-8") + b"\x00")
        tree.update(bytes.fromhex(file_sha256(root / relative)))
    return tree.hexdigest()


def verify_model_snapshot(
    snapshot: ModelSnapshot, directory: Path, expected_tree: str | None
) -> str:
    """Bind a manifest revision to an independently pinned local artifact."""
    if len(snapshot.revision) == 64:
        if expected_tree is not None and expected_tree != snapshot.revision:
            msg = "model tree pin disagrees with the manifest revision"
            raise PreflightError(msg)
        expected_tree = snapshot.revision
    if expected_tree is None or fullmatch(r"[0-9a-f]{64}", expected_tree) is None:
        msg = "commit-pinned models require a trusted SHA-256 model tree digest"
        raise PreflightError(msg)
    actual = model_tree_sha256(directory)
    if actual != expected_tree:
        msg = "local model tree digest does not match the pin"
        raise PreflightError(msg)
    _verify_model_layout(directory.resolve())
    return actual


def _read_model_config(path: Path) -> object:
    try:
        return loads(path.read_text(encoding="utf-8"))
    except ValueError:
        msg = "invalid model configuration JSON"
        raise PreflightError(msg) from None


def _verify_model_layout(root: Path) -> None:
    if any(root.rglob("adapter_config.json")):
        msg = "the benchmark requires standalone models without external base adapters"
        raise PreflightError(msg)
    for config_path in root.rglob("sentence_*_config.json"):
        config = _read_model_config(config_path)
        if not isinstance(config, dict):
            msg = "invalid model configuration object"
            raise PreflightError(msg)
        if config.get("tokenizer_name_or_path") is not None:
            msg = "model snapshots must not reference an alternate tokenizer"
            raise PreflightError(msg)

    module_path = root / "modules.json"
    if not module_path.exists():
        return
    modules = _read_model_config(module_path)
    if not isinstance(modules, list):
        msg = "invalid model configuration for modules"
        raise PreflightError(msg)
    for module in modules:
        if not isinstance(module, dict) or not isinstance(module.get("path"), str):
            msg = "invalid model configuration for module path"
            raise PreflightError(msg)
        class_ref = module.get("type")
        if not isinstance(class_ref, str) or class_ref not in _TEXT_MODEL_MODULES:
            msg = "model snapshot must use only built-in benchmark modules"
            raise PreflightError(msg)
        subfolder = module["path"]
        portable = PureWindowsPath(subfolder)
        if (
            portable.anchor
            or ".." in portable.parts
            or not (root / subfolder).resolve().is_relative_to(root)
        ):
            msg = "model module path points outside its snapshot"
            raise PreflightError(msg)


def verify_database_snapshot(database: Path, expected_sha256: str) -> Path:
    """Check that the pinned SQLite backup is a standalone local file."""
    path = _local_path(database)
    if not path.is_file():
        msg = "benchmark database must be a local SQLite file"
        raise PreflightError(msg)
    if any(Path(f"{path}{suffix}").exists() for suffix in ("-wal", "-shm", "-journal")):
        msg = "benchmark database must be a standalone backup without journal files"
        raise PreflightError(msg)
    with path.open("rb") as stream:
        if stream.read(16) != b"SQLite format 3\x00":
            msg = "benchmark database is not a SQLite file"
            raise PreflightError(msg)
    if (
        fullmatch(r"[0-9a-f]{64}", expected_sha256) is None
        or file_sha256(path) != expected_sha256
    ):
        msg = "benchmark database SHA-256 does not match the pin"
        raise PreflightError(msg)
    return path


def _local_path(path: Path) -> Path:
    if path.drive.startswith(("\\\\", "//")) or fullmatch(
        r"[a-zA-Z][a-zA-Z0-9+.-]+:/.*", path.as_posix()
    ):
        msg = "benchmark artifacts require a local SQLite file or model directory"
        raise PreflightError(msg)
    if path.is_symlink() or path.is_junction():
        msg = "benchmark artifact roots must not be links"
        raise PreflightError(msg)
    resolved = path.resolve()
    if resolved.drive.startswith(("\\\\", "//")):
        msg = "benchmark artifacts must be on a local filesystem"
        raise PreflightError(msg)
    return resolved


@contextmanager
def open_benchmark_store(
    path: Path, *, expected_sha256: str
) -> Iterator[SessionFactory]:
    """Open a verified backup read-only, without application settings or migrations."""
    database = verify_database_snapshot(path, expected_sha256)

    def connect() -> sqlite3.Connection:
        return sqlite3.connect(f"{database.as_uri()}?mode=ro&immutable=1", uri=True)

    engine = create_engine("sqlite+pysqlite://", creator=connect, poolclass=StaticPool)
    try:
        yield sessionmaker(bind=engine, expire_on_commit=False)
    finally:
        engine.dispose()


def verify_corpus_rows(session_factory: SessionFactory, corpus: CorpusManifest) -> int:
    """Check catalog and chunk membership, normalized text, and stored vectors."""
    expected_chunks = {
        chunk.chunk_id: (doc.document_id, chunk.text_sha256)
        for doc in corpus.documents
        for chunk in doc.chunks
    }
    with session_factory() as session:
        document_ids = session.scalars(select(DocumentRecord.document_id)).all()
        if len(document_ids) != len(corpus.documents) or set(document_ids) != {
            doc.document_id for doc in corpus.documents
        }:
            msg = "stored document membership does not match the corpus manifest"
            raise PreflightError(msg)
        chunk_rows = (
            session.execute(
                select(DocumentChunkRecord.chunk_id, DocumentChunkRecord.document_id)
            )
            .tuples()
            .all()
        )
        if len(chunk_rows) != len(expected_chunks) or dict(chunk_rows) != {
            chunk_id: doc_id for chunk_id, (doc_id, _) in expected_chunks.items()
        }:
            msg = "stored chunk membership does not match the corpus manifest"
            raise PreflightError(msg)
        embedding_rows = (
            session.execute(
                select(EmbeddingRecord.chunk_id, EmbeddingRecord.dimensions)
            )
            .tuples()
            .all()
        )
        dimensions = dict(embedding_rows)
        if (
            len(embedding_rows) != len(expected_chunks)
            or dimensions.keys() != expected_chunks.keys()
            or len(set(dimensions.values())) != 1
        ):
            msg = "stored embeddings must cover every manifest chunk with one dimension"
            raise PreflightError(msg)
    embeddings = SqlAlchemyEmbeddingRepository(session_factory)
    for doc in corpus.documents:
        for embedded in embeddings.list_for_document(doc.document_id):
            chunk = embedded.chunk
            if (
                sha256(chunk.text.encode("utf-8")).hexdigest()
                != expected_chunks[chunk.chunk_id][1]
            ):
                msg = "stored chunk text does not match the corpus manifest"
                raise PreflightError(msg)
            _verify_vector(embedded.vector.values, dimensions[chunk.chunk_id])
    return next(iter(dimensions.values()))


def verify_provider_inference(
    *,
    embedder: QueryEmbeddingProvider,
    reranker: RerankerProvider,
    dimensions: int,
    judged_questions: Collection[str],
) -> None:
    """Check local model loading and inference with public synthetic inputs."""
    query = "Which color is the practice card?"
    measured = {question.casefold() for question in judged_questions}
    while query.casefold() in measured:
        query += " This is a synthetic preflight probe."
    _verify_vector(embedder.embed_query(query).values, dimensions)
    request = RerankingRequest(UUID(int=0), query, "The practice card is blue.")
    scores = reranker.score((request,))
    if len(scores) != 1 or scores[0].item_id != request.item_id:
        msg = "reranker failed the synthetic preflight scoring contract"
        raise PreflightError(msg)


def _verify_vector(values: tuple[float, ...], dimensions: int) -> None:
    if len(values) != dimensions:
        msg = "embedding dimensions do not match the benchmark store"
        raise PreflightError(msg)
    try:
        similarity = cosine_similarity(values, values)
    except SimilarityError:
        similarity = float("nan")
    if not isfinite(similarity):
        msg = "benchmark embeddings must be usable for cosine similarity"
        raise PreflightError(msg)
