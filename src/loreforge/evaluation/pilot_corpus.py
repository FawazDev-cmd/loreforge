"""Prepare the approved Acme pilot corpus and optionally its offline SQLite store."""

from argparse import ArgumentParser
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from hashlib import sha256
from importlib.metadata import version
from json import dumps
from pathlib import Path, PureWindowsPath
from platform import python_version
from re import fullmatch
from sys import stderr
from tempfile import TemporaryDirectory
from uuid import UUID, uuid5

from sqlalchemy import create_engine
from sqlalchemy.engine import URL
from sqlalchemy.orm import sessionmaker

from loreforge.catalog.models import CatalogEntry, DocumentStatus
from loreforge.database.base import Base
from loreforge.database.catalog import SqlAlchemyCatalogRepository
from loreforge.database.retrieval import (
    SqlAlchemyChunkRepository,
    SqlAlchemyEmbeddingRepository,
)
from loreforge.documents.chunking import ChunkingConfig
from loreforge.documents.ingestion import IngestionResult, ingest_pdf
from loreforge.documents.models import DocumentSource
from loreforge.embeddings.local import DEFAULT_LOCAL_MODEL_NAME
from loreforge.embeddings.pipeline import embed_chunks
from loreforge.embeddings.provider import EmbeddingProvider
from loreforge.evaluation.live_cli import create_cpu_embedding_provider
from loreforge.evaluation.live_dataset import (
    CorpusManifest,
    ModelSnapshot,
    load_corpus_manifest,
)
from loreforge.evaluation.live_integration import (
    PreflightError,
    file_sha256,
    verify_corpus_rows,
    verify_database_snapshot,
    verify_model_snapshot,
)
from loreforge.reranking.local import DEFAULT_CROSS_ENCODER_MODEL_NAME

SNAPSHOT_ID = "lf-eval-001-acme-pilot-v1"
SOURCE_CHECKPOINT = "d15da55c0c4361a5540e98ae648a51bb7527efad"
DOCUMENT_NAMESPACE = UUID("942e9625-b13a-5bba-8b08-1a5401f38b34")
CHUNKING = ChunkingConfig(chunk_size=1000, chunk_overlap=150)
ENCODER = ModelSnapshot(
    DEFAULT_LOCAL_MODEL_NAME, "1110a243fdf4706b3f48f1d95db1a4f5529b4d41", 8
)
RERANKER = ModelSnapshot(
    DEFAULT_CROSS_ENCODER_MODEL_NAME, "233902d25c440f23af6f7d6e94d2946bac0bee0a", 8
)

SOURCE_PINS = (
    (
        "demo-data/Acme Technologies - Cloud Operations Runbook.pdf",
        "6436c2cee3f26e5644242e46cc300f6faf1fc183f04772c10c2e91bd465cfa1f",
    ),
    (
        "demo-data/Acme Technologies - Employee Handbook.pdf",
        "32b032a9a0a675ba772794e55d41e49bf0a24365e0895ed248c89d371a533a2c",
    ),
    (
        "demo-data/Acme Technologies - Engineering Handbook.pdf",
        "70b8cf160e0e651b1b2ff9cc442d4cbad4ad3cd0f2f9915e7c357764ed858f5a",
    ),
    (
        "demo-data/Acme Technologies - Incident Response Playbook.pdf",
        "2555e45606d71a327f9babe716adda20a5525f7285a7282b8d165b40d79bd53f",
    ),
    (
        "demo-data/Acme Technologies - Information Security Policy.pdf",
        "1067847d0e06929c88fff3821722e12a0fa476edfbb4d3db95a5e8b5bb99e82f",
    ),
)


@dataclass(frozen=True, slots=True)
class PilotDocument:
    source_path: str
    source_sha256: str
    ingestion: IngestionResult


def inspect_pilot(checkout: Path) -> tuple[PilotDocument, ...]:
    """Inspect only the approved PDF bytes and return their deterministic chunks."""
    root = checkout.resolve()
    documents = []
    document_ids: set[UUID] = set()
    chunk_ids: set[UUID] = set()
    for relative, expected in SOURCE_PINS:
        path = root / relative
        if path.resolve() != path or not path.is_file():
            msg = f"approved pilot PDF is unavailable or linked: {relative}"
            raise PreflightError(msg)
        content = _pinned_source_bytes(path, relative, expected)
        document_id = uuid5(DOCUMENT_NAMESPACE, f"{relative}:{expected}")
        if document_id in document_ids:
            msg = "duplicate pilot document ID"
            raise PreflightError(msg)
        document_ids.add(document_id)
        ingestion = ingest_pdf(
            document_id=document_id,
            source=DocumentSource(path.name, "application/pdf", len(content)),
            content=content,
            chunking_config=CHUNKING,
        )
        for chunk in ingestion.chunks:
            if chunk.chunk_id in chunk_ids:
                msg = "duplicate pilot chunk ID"
                raise PreflightError(msg)
            chunk_ids.add(chunk.chunk_id)
        documents.append(PilotDocument(relative, expected, ingestion))
    return tuple(documents)


def _pinned_source_bytes(path: Path, relative: str, expected: str) -> bytes:
    checkout_bytes = path.read_bytes()
    if sha256(checkout_bytes).hexdigest() == expected:
        return checkout_bytes
    # Git's text heuristic can convert these PDFs to CRLF on Windows checkout.
    # Only reverse the exact checkout conversion of the pinned Git blob.
    canonical = checkout_bytes.replace(b"\r\n", b"\n")
    if (
        sha256(canonical).hexdigest() == expected
        and canonical.replace(b"\n", b"\r\n") == checkout_bytes
    ):
        return canonical
    msg = f"approved pilot PDF SHA-256 changed: {relative}"
    raise PreflightError(msg)


def _write_json(path: Path, value: dict[str, object]) -> None:
    path.write_bytes(
        (dumps(value, indent=2, sort_keys=True, allow_nan=False) + "\n").encode("utf-8")
    )


def _write_artifacts(
    stage: Path, documents: tuple[PilotDocument, ...]
) -> CorpusManifest:
    manifest_docs = []
    inventory_docs = []
    for doc in documents:
        common = {
            "document_id": str(doc.ingestion.document.document_id),
            "source_sha256": doc.source_sha256,
        }
        manifest_chunks = []
        inventory_chunks = []
        for chunk in doc.ingestion.chunks:
            identity = {
                "chunk_id": str(chunk.chunk_id),
                "text_sha256": sha256(chunk.text.encode("utf-8")).hexdigest(),
            }
            manifest_chunks.append(identity)
            inventory_chunks.append(
                identity
                | {"page_number": chunk.page_number, "chunk_index": chunk.chunk_index}
            )
        manifest_docs.append(common | {"chunks": manifest_chunks})
        inventory_docs.append(
            common
            | {
                "source_path": doc.source_path,
                "page_count": len(doc.ingestion.document.pages),
                "chunks": inventory_chunks,
            }
        )
    header: dict[str, object] = {
        "schema_version": "1.0",
        "snapshot_id": SNAPSHOT_ID,
        "chunking": asdict(CHUNKING),
    }
    manifest_path = stage / "corpus.json"
    _write_json(
        manifest_path,
        header
        | {
            "embedding_model": asdict(ENCODER),
            "reranker_model": asdict(RERANKER),
            "documents": manifest_docs,
        },
    )
    corpus = load_corpus_manifest(manifest_path)
    _write_json(
        stage / "inventory.json",
        header
        | {
            "source_checkpoint": SOURCE_CHECKPOINT,
            "pypdf_version": version("pypdf"),
            "document_uuid_namespace": str(DOCUMENT_NAMESPACE),
            "document_uuid_name": "{source_path}:{source_sha256}",
            "corpus_manifest_sha256": corpus.manifest_sha256,
            "documents": inventory_docs,
        },
    )
    return corpus


def _build_store(
    database: Path,
    documents: tuple[PilotDocument, ...],
    corpus: CorpusManifest,
    embedder: EmbeddingProvider,
) -> int:
    engine = create_engine(URL.create("sqlite+pysqlite", database=str(database)))
    try:
        Base.metadata.create_all(engine)
        sessions = sessionmaker(bind=engine, expire_on_commit=False)
        catalog = SqlAlchemyCatalogRepository(sessions)
        chunks = SqlAlchemyChunkRepository(sessions)
        embeddings = SqlAlchemyEmbeddingRepository(sessions)
        for doc in documents:
            parsed = doc.ingestion.document
            embedded = embed_chunks(chunks=doc.ingestion.chunks, provider=embedder)
            catalog.add(
                CatalogEntry(
                    document_id=parsed.document_id,
                    filename=parsed.source.filename,
                    uploaded_at=datetime(1970, 1, 1, tzinfo=timezone.utc),
                    page_count=len(parsed.pages),
                    chunk_count=len(doc.ingestion.chunks),
                    status=DocumentStatus.READY,
                )
            )
            chunks.add(doc.ingestion.chunks)
            embeddings.add(embedded)
        return verify_corpus_rows(sessions, corpus)
    finally:
        engine.dispose()


def prepare_pilot(
    checkout: Path,
    output: Path,
    *,
    encoder_dir: Path | None = None,
    encoder_tree_sha256: str | None = None,
) -> None:
    """Publish validated artifacts together after all requested preparation succeeds."""
    if _nonlocal_output(output):
        msg = "pilot output must be a local filesystem path"
        raise PreflightError(msg)
    output = output.absolute()
    parent = output.parent.resolve()
    if _nonlocal_output(parent):
        msg = "pilot output must be a local filesystem path"
        raise PreflightError(msg)
    output = parent / output.name
    if output.exists() or output.is_symlink():
        msg = "pilot output directory already exists"
        raise PreflightError(msg)
    if (encoder_dir is None) != (encoder_tree_sha256 is None):
        msg = "building the store requires a local encoder and its trusted tree SHA-256"
        raise PreflightError(msg)
    documents = inspect_pilot(checkout)
    with TemporaryDirectory(prefix=".lf-pilot-", dir=output.parent) as scratch:
        stage = Path(scratch) / "artifacts"
        stage.mkdir()
        corpus = _write_artifacts(stage, documents)
        if encoder_dir is not None:
            tree = verify_model_snapshot(
                corpus.embedding_model, encoder_dir, encoder_tree_sha256
            )
            embedder, runtime = create_cpu_embedding_provider(
                corpus.embedding_model, encoder_dir, threads=1
            )
            database = stage / "benchmark.sqlite"
            dimensions = _build_store(database, documents, corpus, embedder)
            verify_model_snapshot(corpus.embedding_model, encoder_dir, tree)
            database_digest = file_sha256(database)
            verify_database_snapshot(database, database_digest)
            _write_json(
                stage / "provenance.json",
                {
                    "schema_version": "1.0",
                    "snapshot_id": corpus.snapshot_id,
                    "corpus_manifest_sha256": corpus.manifest_sha256,
                    "database_sha256": database_digest,
                    "embedding_model": asdict(corpus.embedding_model)
                    | {"tree_sha256": tree},
                    "embedding_dimensions": dimensions,
                    "pypdf_version": version("pypdf"),
                    "python_version": python_version(),
                    "lock_sha256": file_sha256(checkout / "uv.lock"),
                    "packages": {
                        name: version(name)
                        for name in (
                            "torch",
                            "sentence-transformers",
                            "transformers",
                            "SQLAlchemy",
                        )
                    },
                    "runtime": runtime,
                },
            )
        if output.exists() or output.is_symlink():
            msg = "pilot output directory already exists"
            raise PreflightError(msg)
        stage.rename(output)


def _nonlocal_output(path: Path) -> bool:
    return (
        path.as_posix().startswith("//")
        or PureWindowsPath(path).drive.startswith("\\\\")
        or fullmatch(r"[a-zA-Z][a-zA-Z0-9+.-]+:/.*", path.as_posix()) is not None
    )


def main(argv: list[str] | None = None) -> int:
    parser = ArgumentParser(prog="python -m loreforge.evaluation.pilot_corpus")
    parser.add_argument("--output-dir", required=True, type=Path)
    parser.add_argument(
        "--build-store",
        action="store_true",
        help="Embed with the verified local encoder and build SQLite",
    )
    parser.add_argument("--encoder-dir", type=Path)
    parser.add_argument("--encoder-tree-sha256")
    args = parser.parse_args(argv)
    if args.build_store:
        if args.encoder_dir is None or args.encoder_tree_sha256 is None:
            parser.error(
                "--build-store requires --encoder-dir and --encoder-tree-sha256"
            )
    elif args.encoder_dir is not None or args.encoder_tree_sha256 is not None:
        parser.error("encoder options require --build-store")
    try:
        prepare_pilot(
            Path(__file__).resolve().parents[3],
            args.output_dir,
            encoder_dir=args.encoder_dir,
            encoder_tree_sha256=args.encoder_tree_sha256,
        )
    except PreflightError as error:
        stderr.write(f"pilot preparation failed: {error}\n")
        return 2
    except Exception as error:
        stderr.write(f"pilot preparation failed: {type(error).__name__}\n")
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
