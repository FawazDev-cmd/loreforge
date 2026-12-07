from pathlib import Path

import pytest

from scripts import replay_acme_pilot as replay


def test_verify_files_requires_all_pinned_bytes(tmp_path: Path) -> None:
    artifact = tmp_path / "labels.json"
    artifact.write_bytes(b"original")
    pins = {artifact.name: replay.file_sha256(artifact)}
    replay.verify_files(tmp_path, pins)

    artifact.write_bytes(b"changed")
    with pytest.raises(ValueError, match="SHA-256 mismatch"):
        replay.verify_files(tmp_path, pins)
    artifact.unlink()
    with pytest.raises(ValueError, match="missing or linked"):
        replay.verify_files(tmp_path, pins)


def test_checkout_rejects_dirty_sources(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def git(checkout: Path, *args: str) -> bytes:
        assert checkout == tmp_path
        if args == ("rev-parse", "--show-toplevel"):
            return str(tmp_path).encode()
        assert "status" in args
        return b"?? untracked.py\n"

    monkeypatch.setattr(replay, "git", git)
    with pytest.raises(ValueError, match="clean checkout"):
        replay.verify_checkout(tmp_path, {})


def test_checkout_accepts_only_exact_git_blob_or_crlf_conversion(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    artifact = tmp_path / "corpus.json"
    blob = b"{}\n"
    artifact.write_bytes(blob)
    pins = {
        "checkout_source_tree": "expected-tree",
        "git_blobs_sha256": {artifact.name: replay.file_sha256(artifact)},
    }

    def git(checkout: Path, *args: str) -> bytes:
        return {
            "rev-parse --show-toplevel": str(checkout).encode(),
            "--no-optional-locks status --porcelain -uall": b"",
            "rev-parse HEAD:src": b"expected-tree\n",
            "show HEAD:corpus.json": blob,
        }[" ".join(args)]

    monkeypatch.setattr(replay, "git", git)
    artifact.write_bytes(b"{}\r\n")
    replay.verify_checkout(tmp_path, pins)
    artifact.write_bytes(b"{ }\r\n")
    with pytest.raises(ValueError, match="working copy differs"):
        replay.verify_checkout(tmp_path, pins)


def test_replay_compares_pins_and_order_but_ignores_timing() -> None:
    def report(ranks: list[str], latency: float) -> dict:
        return {
            **{
                key: None
                for key in (
                    "snapshot_id",
                    "corpus_manifest_sha256",
                    "database_sha256",
                    "embedding_model",
                    "embedding_dimensions",
                    "bm25",
                    "reranking",
                    "group_dataset_sha256",
                    "group_dataset_names",
                )
            },
            "runtime": {"git_commit": str(latency)},
            "groups": {
                "primary": {
                    "k": 5,
                    "depth": 10,
                    "rrf_k": 60,
                    "arms": {
                        "bm25": {
                            "latency": {"p50_ms": latency},
                            "queries": [
                                {
                                    "query_id": "P01",
                                    "ranked_chunk_ids": ranks,
                                    "recall_at_5": 1,
                                    "retrieval_ms": latency,
                                }
                            ],
                        }
                    },
                }
            },
        }

    expected = replay.reproducible_fields(report(["first", "second"], 1.0))
    assert replay.reproducible_fields(report(["first", "second"], 2.0)) == expected
    assert replay.reproducible_fields(report(["second", "first"], 2.0)) != expected
    different = report(["first", "second"], 2.0)
    different["database_sha256"] = "different"
    assert replay.reproducible_fields(different) != expected
