from dataclasses import replace
from hashlib import sha256
from json import loads
from pathlib import Path
from uuid import UUID, uuid5

import pytest

from loreforge.embeddings.models import (
    EmbeddingRequest,
    EmbeddingResult,
    EmbeddingVector,
)
from loreforge.evaluation import pilot_corpus
from loreforge.evaluation.live_dataset import load_corpus_manifest
from loreforge.evaluation.live_integration import (
    PreflightError,
    model_tree_sha256,
    open_benchmark_store,
    verify_corpus_rows,
)

CHECKOUT = Path(__file__).resolve().parents[2]
ARTIFACTS = CHECKOUT / "demo-data" / "lf-eval-001-pilot"


def test_inventory_regenerates_exactly_from_approved_sources(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        pilot_corpus,
        "create_cpu_embedding_provider",
        lambda *args, **kwargs: pytest.fail("inventory must not use the encoder"),
    )
    generated = tmp_path / "pilot"
    pilot_corpus.prepare_pilot(CHECKOUT, generated)
    canonical_checkout = tmp_path / "lf-checkout"
    crlf_checkout = tmp_path / "crlf-checkout"
    for relative, _ in pilot_corpus.SOURCE_PINS:
        canonical = (CHECKOUT / relative).read_bytes().replace(b"\r\n", b"\n")
        for root, content in (
            (canonical_checkout, canonical),
            (crlf_checkout, canonical.replace(b"\n", b"\r\n")),
        ):
            path = root / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(content)
    repeated = tmp_path / "repeat"
    converted = tmp_path / "converted"
    pilot_corpus.prepare_pilot(canonical_checkout, repeated)
    pilot_corpus.prepare_pilot(crlf_checkout, converted)
    assert {path.name for path in generated.iterdir()} == {
        "corpus.json",
        "inventory.json",
    }
    for path in generated.iterdir():
        assert path.read_bytes() == (repeated / path.name).read_bytes()
        assert path.read_bytes() == (converted / path.name).read_bytes()
        assert path.read_text(encoding="utf-8") == (ARTIFACTS / path.name).read_text(
            encoding="utf-8"
        )

    corpus = load_corpus_manifest(generated / "corpus.json")
    inventory = loads((generated / "inventory.json").read_bytes())
    assert inventory["corpus_manifest_sha256"] == corpus.manifest_sha256
    assert len(corpus.documents) == 5
    assert sum(len(doc.chunks) for doc in corpus.documents) == 52
    for doc, info in zip(corpus.documents, inventory["documents"], strict=True):
        source = info["source_path"]
        assert (
            doc.source_sha256
            == sha256((canonical_checkout / source).read_bytes()).hexdigest()
        )
        assert (
            uuid5(
                UUID(inventory["document_uuid_namespace"]),
                f"{source}:{doc.source_sha256}",
            )
            == doc.document_id
        )
        assert tuple(
            (str(chunk.chunk_id), chunk.text_sha256) for chunk in doc.chunks
        ) == tuple(
            (chunk["chunk_id"], chunk["text_sha256"]) for chunk in info["chunks"]
        )
        assert {chunk["page_number"] for chunk in info["chunks"]} == set(
            range(1, info["page_count"] + 1)
        )


@pytest.mark.parametrize("mixed_line_endings", [False, True])
def test_source_drift_fails_before_ingestion(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    mixed_line_endings: bool,
) -> None:
    root = tmp_path / "sources"
    relative = pilot_corpus.SOURCE_PINS[0][0]
    path = root / relative
    path.parent.mkdir(parents=True)
    if mixed_line_endings:
        canonical = (CHECKOUT / relative).read_bytes().replace(b"\r\n", b"\n")
        path.write_bytes(canonical.replace(b"\n", b"\r\n", 1))
    else:
        path.write_bytes(b"changed bytes")
    monkeypatch.setattr(
        pilot_corpus,
        "ingest_pdf",
        lambda **kwargs: pytest.fail("unverified PDF was passed to ingestion"),
    )

    with pytest.raises(PreflightError, match="PDF SHA-256 changed"):
        pilot_corpus.prepare_pilot(root, tmp_path / "pilot")
    assert not (tmp_path / "pilot").exists()


def test_duplicate_document_ids_are_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(pilot_corpus, "uuid5", lambda *args: UUID(int=5))

    with pytest.raises(PreflightError, match="duplicate pilot document ID"):
        pilot_corpus.inspect_pilot(CHECKOUT)


def test_duplicate_chunk_ids_are_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    ingest = pilot_corpus.ingest_pdf

    def duplicate_first_chunk(**kwargs: object) -> pilot_corpus.IngestionResult:
        result = ingest(**kwargs)
        return replace(result, chunks=(result.chunks[0], *result.chunks))

    monkeypatch.setattr(pilot_corpus, "ingest_pdf", duplicate_first_chunk)
    with pytest.raises(PreflightError, match="duplicate pilot chunk ID"):
        pilot_corpus.inspect_pilot(CHECKOUT)


@pytest.mark.parametrize("available", [False, True])
def test_unverified_encoder_fails_before_provider_setup(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    available: bool,
) -> None:
    encoder = tmp_path / "encoder"
    if available:
        encoder.mkdir()
        (encoder / "fixture.txt").write_text("test stand-in", encoding="utf-8")
    monkeypatch.setattr(
        pilot_corpus,
        "create_cpu_embedding_provider",
        lambda *args, **kwargs: pytest.fail("unverified encoder reached runtime"),
    )
    output = tmp_path / "pilot"
    expected = (
        "tree digest does not match" if available else "must be a local directory"
    )

    with pytest.raises(PreflightError, match=expected):
        pilot_corpus.prepare_pilot(
            CHECKOUT, output, encoder_dir=encoder, encoder_tree_sha256="0" * 64
        )
    assert set(tmp_path.iterdir()) == ({encoder} if available else set())


@pytest.mark.parametrize("fail", [False, True])
def test_store_verification_and_failed_build_cleanup(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    fail: bool,
) -> None:
    class StubEncoder:
        calls = 0

        def embed(self, requests: tuple[EmbeddingRequest, ...]) -> EmbeddingResult:
            self.calls += 1
            if fail and self.calls == 2:
                raise RuntimeError("test writer interrupted after the first document")
            vectors = tuple(
                EmbeddingVector(item.item_id, (1.0, 0.0)) for item in requests
            )
            return EmbeddingResult(pilot_corpus.ENCODER.model_name, 2, vectors)

    stub = StubEncoder()
    encoder_dir = tmp_path / "encoder"
    encoder_dir.mkdir()
    (encoder_dir / "fixture.txt").write_text("test stand-in", encoding="utf-8")
    tree = model_tree_sha256(encoder_dir)
    monkeypatch.setattr(
        pilot_corpus,
        "create_cpu_embedding_provider",
        lambda *args, **kwargs: (stub, {"device": "cpu"}),
    )
    output = tmp_path / "pilot"
    options = dict(encoder_dir=encoder_dir, encoder_tree_sha256=tree)
    if fail:
        with pytest.raises(RuntimeError, match="writer interrupted"):
            pilot_corpus.prepare_pilot(CHECKOUT, output, **options)
        assert stub.calls == 2
        assert set(tmp_path.iterdir()) == {encoder_dir}
        return

    pilot_corpus.prepare_pilot(CHECKOUT, output, **options)
    provenance = loads((output / "provenance.json").read_bytes())
    corpus = load_corpus_manifest(output / "corpus.json")
    assert provenance["corpus_manifest_sha256"] == corpus.manifest_sha256
    assert provenance["embedding_model"]["tree_sha256"] == tree
    assert stub.calls == len(corpus.documents)
    with open_benchmark_store(
        output / "benchmark.sqlite", expected_sha256=provenance["database_sha256"]
    ) as sessions:
        assert (
            verify_corpus_rows(sessions, corpus)
            == provenance["embedding_dimensions"]
            == 2
        )


def test_existing_output_is_preserved(tmp_path: Path) -> None:
    target = tmp_path / "existing"
    target.mkdir()
    marker = target / "marker.txt"
    marker.write_text("original", encoding="utf-8")
    with pytest.raises(PreflightError, match="output directory already exists"):
        pilot_corpus.prepare_pilot(CHECKOUT, target)
    assert marker.read_text(encoding="utf-8") == "original"


@pytest.mark.parametrize(
    "target", [r"\\example.invalid\share\pilot", "https://example.invalid/pilot"]
)
def test_nonlocal_output_is_rejected_before_filesystem_probe(
    target: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    output = Path(target)
    with monkeypatch.context() as patch:
        patch.setattr(
            type(output),
            "exists",
            lambda *args: pytest.fail("nonlocal output was probed"),
        )
        patch.setattr(
            type(output),
            "resolve",
            lambda *args: pytest.fail("nonlocal output was resolved"),
        )
        with pytest.raises(PreflightError, match="local filesystem path"):
            pilot_corpus.prepare_pilot(CHECKOUT, output)


def test_output_parent_resolving_to_unc_is_rejected(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    resolve = Path.resolve
    remote = Path(r"\\example.invalid\share")

    def resolve_parent(path: Path) -> Path:
        return remote if path == tmp_path else resolve(path)

    monkeypatch.setattr(type(tmp_path), "resolve", resolve_parent)
    with pytest.raises(PreflightError, match="local filesystem path"):
        pilot_corpus.prepare_pilot(CHECKOUT, tmp_path / "pilot")


def test_cli_store_build_requires_explicit_local_pins(tmp_path: Path) -> None:
    output = tmp_path / "pilot"
    with pytest.raises(SystemExit, match="2"):
        pilot_corpus.main(["--output-dir", str(output), "--build-store"])
    assert not output.exists()
