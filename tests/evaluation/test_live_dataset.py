from json import dumps, loads
from pathlib import Path
from uuid import UUID

import pytest

from loreforge.evaluation.dataset import load_dataset
from loreforge.evaluation.live_dataset import (
    JudgmentStatus,
    load_benchmark_dataset,
    load_corpus_manifest,
)

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "evaluation"
CORPUS = FIXTURES / "live_corpus_manifest.json"
DATASET = FIXTURES / "live_dataset.json"
DOC_1 = "00000000-0000-4000-8000-0000000000d1"
CHUNK_1 = "00000000-0000-4000-8000-0000000000c1"
CHUNK_2 = "00000000-0000-4000-8000-0000000000c2"
CHUNK_3 = "00000000-0000-4000-8000-0000000000c3"
UNKNOWN_ID = "00000000-0000-4000-8000-000000000099"


def test_loads_graded_binary_unjudged_and_no_evidence_queries() -> None:
    dataset = load_benchmark_dataset(DATASET, CORPUS)

    assert dataset.corpus.snapshot_id == "synthetic-library-v1"
    assert dataset.corpus.documents[0].document_id == UUID(DOC_1)
    assert dataset.corpus.documents[0].chunks[0].chunk_id == UUID(CHUNK_1)
    assert dataset.corpus.embedding_model.batch_size == 32
    graded, binary, unjudged, no_evidence = dataset.queries
    assert graded.judgment_status is JudgmentStatus.JUDGED
    assert graded.filters.document_ids == (UUID(DOC_1),)
    assert graded.expected_chunk_ids == (UUID(CHUNK_1),)
    assert graded.relevance_grades == {UUID(CHUNK_1): 3, UUID(CHUNK_2): 0}
    assert binary.judgment_status is JudgmentStatus.JUDGED
    assert binary.filters.document_ids == tuple(
        document.document_id for document in dataset.corpus.documents
    )
    assert binary.expected_chunk_ids == (UUID(CHUNK_3),)
    assert not binary.relevance_grades
    assert unjudged.judgment_status is JudgmentStatus.UNJUDGED
    assert no_evidence.judgment_status is JudgmentStatus.NO_EVIDENCE
    assert unjudged.expected_chunk_ids == no_evidence.expected_chunk_ids == ()


def test_explicit_empty_scope_stays_inside_snapshot(tmp_path: Path) -> None:
    data = loads(DATASET.read_text(encoding="utf-8"))
    data["queries"][0]["document_ids"] = []
    dataset = load_benchmark_dataset(_write(tmp_path, data), CORPUS)

    scope = dataset.queries[0].filters.document_ids
    assert scope == tuple(document.document_id for document in dataset.corpus.documents)
    assert UUID(UNKNOWN_ID) not in scope


def test_legacy_fixture_retains_uuid_alias_precedence(tmp_path: Path) -> None:
    data = loads((FIXTURES / "golden_dataset.json").read_text(encoding="utf-8"))
    case = data["cases"][0]
    chunk_id = case["expected_chunk_ids"][0]
    case["relevance_grades"] = {chunk_id: 1, chunk_id.replace("-", ""): 2}

    dataset = load_dataset(_write(tmp_path, data))

    assert dataset.cases[0].relevance_grades == {UUID(chunk_id): 2}


def test_manifest_digest_survives_reformatting(tmp_path: Path) -> None:
    data = loads(CORPUS.read_text(encoding="utf-8"))
    reformatted = _write(tmp_path, dict(reversed(tuple(data.items()))))

    assert load_benchmark_dataset(DATASET, reformatted).corpus == load_corpus_manifest(
        CORPUS
    )


def test_changed_manifest_with_same_snapshot_id_is_rejected(tmp_path: Path) -> None:
    data = loads(CORPUS.read_text(encoding="utf-8"))
    data["documents"][0]["source_sha256"] = "a" * 63 + "b"

    with pytest.raises(ValueError, match="snapshot ID or manifest digest"):
        load_benchmark_dataset(DATASET, _write(tmp_path, data))


@pytest.mark.parametrize(
    ("key", "value", "error"),
    [
        ("snapshot_id", "another-corpus", "snapshot ID or manifest digest"),
        ("corpus_manifest_sha256", "0" * 64, "snapshot ID or manifest digest"),
        ("corpus_manifest_sha256", "broken-sha", "SHA-256"),
        ("schema_version", "2.0", "schema_version"),
        ("queries", [], "non-empty array"),
    ],
)
def test_rejects_invalid_dataset_metadata(
    tmp_path: Path, key: str, value: object, error: str
) -> None:
    data = loads(DATASET.read_text(encoding="utf-8"))
    data[key] = value

    with pytest.raises(ValueError, match=error):
        load_benchmark_dataset(_write(tmp_path, data), CORPUS)


@pytest.mark.parametrize(
    ("path", "value", "error"),
    [
        (("schema_version",), "2.0", "schema_version"),
        (("documents",), [], "non-empty array"),
        (("documents", 1, "document_id"), DOC_1.replace("-", ""), "document IDs"),
        (("documents", 0, "source_sha256"), "a" * 63, "SHA-256"),
        (("documents", 0, "chunks"), [], "non-empty array"),
        (("documents", 1, "chunks", 0, "chunk_id"), CHUNK_1, "chunk IDs"),
        (("documents", 0, "chunks", 0, "chunk_id"), "bad", "valid UUID"),
        (("documents", 0, "chunks", 0, "text_sha256"), "z" * 64, "SHA-256"),
        (("chunking", "chunk_overlap"), 1000, "smaller than chunk_size"),
        (("embedding_model", "revision"), "main", "revision"),
        (("reranker_model", "batch_size"), True, "integer"),
    ],
)
def test_rejects_invalid_corpus(
    tmp_path: Path, path: tuple[str | int, ...], value: object, error: str
) -> None:
    data = loads(CORPUS.read_text(encoding="utf-8"))
    target = data
    for key in path[:-1]:
        target = target[key]
    target[path[-1]] = value

    with pytest.raises(ValueError, match=error):
        load_corpus_manifest(_write(tmp_path, data))


@pytest.mark.parametrize(
    ("changes", "error"),
    [
        ({"query_id": "reading-room"}, "query IDs"),
        ({"question": " "}, "question"),
        ({"question": "\ud800"}, "valid Unicode text"),
        ({"judgment_status": "unknown"}, "judgment_status"),
        ({"judgment_status": "unjudged"}, "empty judgments"),
        ({"judgment_status": "no_evidence"}, "empty judgments"),
        ({"expected_chunk_ids": []}, "at least one relevant chunk"),
        ({"expected_chunk_ids": [CHUNK_1, CHUNK_1.upper()]}, "unique"),
        ({"document_ids": [DOC_1, DOC_1]}, "unique"),
        ({"document_ids": [UNKNOWN_ID]}, "document ID missing from the corpus"),
        (
            {"expected_chunk_ids": [UNKNOWN_ID], "relevance_grades": {}},
            "chunk ID missing",
        ),
        ({"relevance_grades": {CHUNK_1: 3, UNKNOWN_ID: 0}}, "chunk ID missing"),
        ({"relevance_grades": {CHUNK_1: 3, CHUNK_3: 0}}, "outside the document scope"),
        ({"relevance_grades": {CHUNK_1: 0}}, "positive relevance grades"),
        ({"relevance_grades": {CHUNK_1: 3, CHUNK_2: 1}}, "positive relevance grades"),
        ({"relevance_grades": {CHUNK_1: 3, CHUNK_1.upper(): 2}}, "grade chunk IDs"),
        ({"relevance_grades": {CHUNK_1: True}}, "integers from 0 to 3"),
        ({"relevance_grades": {CHUNK_1: 4}}, "integers from 0 to 3"),
        ({"relevance_grades": {CHUNK_1: -1}}, "integers from 0 to 3"),
        ({"relevance_grades": {CHUNK_1: 1.5}}, "integers from 0 to 3"),
        ({"owner_user_ids": [UNKNOWN_ID]}, "unknown fields"),
        ({"observed_retrieved_chunk_ids": []}, "unknown fields"),
    ],
)
def test_rejects_invalid_query(
    tmp_path: Path, changes: dict[str, object], error: str
) -> None:
    data = loads(DATASET.read_text(encoding="utf-8"))
    data["queries"][0].update(changes)

    with pytest.raises(ValueError, match=error):
        load_benchmark_dataset(_write(tmp_path, data), CORPUS)


@pytest.mark.parametrize("field", ["judgment_status", "expected_chunk_ids"])
def test_rejects_missing_explicit_judgments(tmp_path: Path, field: str) -> None:
    data = loads(DATASET.read_text(encoding="utf-8"))
    del data["queries"][2][field]

    with pytest.raises(ValueError, match=rf"missing required fields: {field}"):
        load_benchmark_dataset(_write(tmp_path, data), CORPUS)


def test_rejects_duplicate_raw_json_keys(tmp_path: Path) -> None:
    text = DATASET.read_text(encoding="utf-8")
    path = tmp_path / "input.json"
    path.write_text(text.replace('"queries":', '"name": "duplicate", "queries":'))

    with pytest.raises(ValueError, match="JSON object keys must be unique"):
        load_benchmark_dataset(path, CORPUS)


def _write(tmp_path: Path, data: object) -> Path:
    path = tmp_path / "input.json"
    path.write_text(dumps(data), encoding="utf-8")
    return path
