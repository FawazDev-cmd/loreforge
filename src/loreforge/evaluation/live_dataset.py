"""Offline input validation for the live retrieval benchmark."""

from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum
from hashlib import sha256
from json import dumps, loads
from pathlib import Path
from re import fullmatch
from types import MappingProxyType
from uuid import UUID

from loreforge.documents.chunking import ChunkingConfig
from loreforge.evaluation.dataset import parse_relevance_grades
from loreforge.retrieval.filters import RetrievalFilter

SCHEMA_VERSION = "1.0"


class JudgmentStatus(StrEnum):
    JUDGED = "judged"
    UNJUDGED = "unjudged"
    NO_EVIDENCE = "no_evidence"


@dataclass(frozen=True, slots=True)
class ModelSnapshot:
    model_name: str
    revision: str
    batch_size: int


@dataclass(frozen=True, slots=True)
class CorpusChunk:
    chunk_id: UUID
    text_sha256: str


@dataclass(frozen=True, slots=True)
class CorpusDocument:
    document_id: UUID
    source_sha256: str
    chunks: tuple[CorpusChunk, ...]


@dataclass(frozen=True, slots=True)
class CorpusManifest:
    snapshot_id: str
    manifest_sha256: str
    chunking: ChunkingConfig
    embedding_model: ModelSnapshot
    reranker_model: ModelSnapshot
    documents: tuple[CorpusDocument, ...]


@dataclass(frozen=True, slots=True)
class BenchmarkQuery:
    query_id: str
    question: str
    filters: RetrievalFilter
    judgment_status: JudgmentStatus
    expected_chunk_ids: tuple[UUID, ...]
    relevance_grades: Mapping[UUID, int]


@dataclass(frozen=True, slots=True)
class BenchmarkDataset:
    name: str
    corpus: CorpusManifest
    queries: tuple[BenchmarkQuery, ...]


def load_corpus_manifest(path: Path | str) -> CorpusManifest:
    """Read corpus metadata and compute its canonical JSON digest."""
    data = _load_object(
        path,
        "corpus manifest",
        "schema_version snapshot_id chunking embedding_model reranker_model documents",
    )
    chunking = _object(data["chunking"], "chunking", "chunk_size chunk_overlap")
    documents = tuple(
        _document(item) for item in _array(data["documents"], "documents")
    )
    _require_unique(tuple(doc.document_id for doc in documents), "document IDs")
    _require_unique(
        tuple(chunk.chunk_id for doc in documents for chunk in doc.chunks), "chunk IDs"
    )
    canonical = dumps(data, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
    return CorpusManifest(
        snapshot_id=_string(data["snapshot_id"], "snapshot_id"),
        manifest_sha256=sha256(canonical.encode("ascii")).hexdigest(),
        chunking=ChunkingConfig(
            chunk_size=_integer(chunking["chunk_size"], "chunk_size", minimum=1),
            chunk_overlap=_integer(chunking["chunk_overlap"], "chunk_overlap"),
        ),
        embedding_model=_model(data["embedding_model"], "embedding_model"),
        reranker_model=_model(data["reranker_model"], "reranker_model"),
        documents=documents,
    )


def load_benchmark_dataset(
    path: Path | str, corpus_path: Path | str
) -> BenchmarkDataset:
    """Read queries and verify their corpus reference, scope, and judgments."""
    corpus = load_corpus_manifest(corpus_path)
    data = _load_object(
        path,
        "benchmark dataset",
        "schema_version name snapshot_id corpus_manifest_sha256 queries",
    )
    if (
        _string(data["snapshot_id"], "snapshot_id") != corpus.snapshot_id
        or _sha256(data["corpus_manifest_sha256"], "corpus_manifest_sha256")
        != corpus.manifest_sha256
    ):
        msg = "benchmark dataset corpus snapshot ID or manifest digest does not match"
        raise ValueError(msg)

    corpus_filter = RetrievalFilter(
        document_ids=tuple(doc.document_id for doc in corpus.documents)
    )
    document_ids = set(corpus_filter.document_ids)
    chunk_documents = {
        chunk.chunk_id: doc.document_id
        for doc in corpus.documents
        for chunk in doc.chunks
    }
    queries = tuple(
        _query(item, corpus_filter, document_ids, chunk_documents)
        for item in _array(data["queries"], "queries")
    )
    _require_unique(tuple(query.query_id for query in queries), "query IDs")
    return BenchmarkDataset(_string(data["name"], "name"), corpus, queries)


def _query(
    value: object,
    corpus_filter: RetrievalFilter,
    document_ids: set[UUID],
    chunk_documents: dict[UUID, UUID],
) -> BenchmarkQuery:
    data = _object(
        value,
        "query",
        "query_id question judgment_status expected_chunk_ids",
        "document_ids relevance_grades",
    )
    scope = _uuid_array(data.get("document_ids", []), "query document IDs")
    expected = _uuid_array(data["expected_chunk_ids"], "expected_chunk_ids")
    grades = parse_relevance_grades(
        data.get("relevance_grades", {}), require_unique_ids=True
    )
    status_value = _string(data["judgment_status"], "judgment_status")
    try:
        status = JudgmentStatus(status_value)
    except ValueError:
        msg = "judgment_status must be judged, unjudged, or no_evidence"
        raise ValueError(msg) from None
    if status == JudgmentStatus.JUDGED and not expected:
        msg = "judged queries require at least one relevant chunk"
        raise ValueError(msg)
    if status != JudgmentStatus.JUDGED and (expected or grades):
        msg = "unjudged and no_evidence queries require empty judgments"
        raise ValueError(msg)
    if grades and {chunk_id for chunk_id, grade in grades.items() if grade} != set(
        expected
    ):
        msg = "positive relevance grades must match expected_chunk_ids"
        raise ValueError(msg)
    if not document_ids.issuperset(scope):
        msg = "query scope contains a document ID missing from the corpus"
        raise ValueError(msg)
    scoped_documents = set(scope)
    for chunk_id in set(expected).union(grades):
        document_id = chunk_documents.get(chunk_id)
        if document_id is None:
            msg = "query judgments contain a chunk ID missing from the corpus"
            raise ValueError(msg)
        if scoped_documents and document_id not in scoped_documents:
            msg = "query judgments contain a chunk ID outside the document scope"
            raise ValueError(msg)
    return BenchmarkQuery(
        query_id=_string(data["query_id"], "query_id"),
        question=_string(data["question"], "question"),
        filters=RetrievalFilter(document_ids=scope) if scope else corpus_filter,
        judgment_status=status,
        expected_chunk_ids=expected,
        relevance_grades=MappingProxyType(grades),
    )


def _document(value: object) -> CorpusDocument:
    data = _object(value, "document", "document_id source_sha256 chunks")
    chunks = []
    for item in _array(data["chunks"], "chunks"):
        chunk = _object(item, "chunk", "chunk_id text_sha256")
        chunks.append(
            CorpusChunk(
                _uuid(chunk["chunk_id"], "chunk_id"),
                _sha256(chunk["text_sha256"], "text_sha256"),
            )
        )
    return CorpusDocument(
        _uuid(data["document_id"], "document_id"),
        _sha256(data["source_sha256"], "source_sha256"),
        tuple(chunks),
    )


def _model(value: object, label: str) -> ModelSnapshot:
    data = _object(value, label, "model_name revision batch_size")
    revision = _string(data["revision"], f"{label} revision")
    if fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", revision) is None:
        msg = f"{label} revision must be a commit hash or SHA-256 digest"
        raise ValueError(msg)
    return ModelSnapshot(
        _string(data["model_name"], f"{label} model_name"),
        revision,
        _integer(data["batch_size"], f"{label} batch_size", minimum=1),
    )


def _load_object(path: Path | str, label: str, required: str) -> dict[str, object]:
    value = loads(
        Path(path).read_text(encoding="utf-8"), object_pairs_hook=_unique_object
    )
    data = _object(value, label, required)
    if data["schema_version"] != SCHEMA_VERSION:
        msg = f"unsupported {label} schema_version"
        raise ValueError(msg)
    return data


def _unique_object(pairs: list[tuple[str, object]]) -> dict[str, object]:
    data = dict(pairs)
    if len(data) != len(pairs):
        msg = "JSON object keys must be unique"
        raise ValueError(msg)
    return data


def _object(
    value: object, label: str, required: str, optional: str = ""
) -> dict[str, object]:
    if not isinstance(value, dict):
        msg = f"{label} must be an object"
        raise ValueError(msg)
    required_keys = set(required.split())
    if missing := required_keys.difference(value):
        msg = f"{label} missing required fields: {', '.join(sorted(missing))}"
        raise ValueError(msg)
    if value.keys() - required_keys - set(optional.split()):
        msg = f"{label} contains unknown fields"
        raise ValueError(msg)
    return value


def _array(value: object, label: str, *, allow_empty: bool = False) -> list[object]:
    if not isinstance(value, list) or (not value and not allow_empty):
        requirement = "an array" if allow_empty else "a non-empty array"
        msg = f"{label} must be {requirement}"
        raise ValueError(msg)
    return value


def _string(value: object, label: str) -> str:
    if not isinstance(value, str) or not value or value != value.strip():
        msg = f"{label} must be a non-blank string without outer whitespace"
        raise ValueError(msg)
    try:
        value.encode("utf-8")
    except UnicodeEncodeError:
        msg = f"{label} must contain valid Unicode text"
        raise ValueError(msg) from None
    return value


def _integer(value: object, label: str, *, minimum: int = 0) -> int:
    if type(value) is not int or value < minimum:
        msg = f"{label} must be an integer of at least {minimum}"
        raise ValueError(msg)
    return value


def _uuid(value: object, label: str) -> UUID:
    text = _string(value, label)
    try:
        return UUID(text)
    except ValueError:
        msg = f"{label} must contain valid UUIDs"
        raise ValueError(msg) from None


def _uuid_array(value: object, label: str) -> tuple[UUID, ...]:
    ids = tuple(_uuid(item, label) for item in _array(value, label, allow_empty=True))
    _require_unique(ids, label)
    return ids


def _require_unique(values: tuple[UUID | str, ...], label: str) -> None:
    if len(set(values)) != len(values):
        msg = f"{label} must be unique"
        raise ValueError(msg)


def _sha256(value: object, label: str) -> str:
    text = _string(value, label)
    if fullmatch(r"[0-9a-f]{64}", text) is None:
        msg = f"{label} must be a lowercase SHA-256 hex digest"
        raise ValueError(msg)
    return text
