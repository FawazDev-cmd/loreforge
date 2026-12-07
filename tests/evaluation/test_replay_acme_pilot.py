import importlib.util
import json
import subprocess
import sys
from pathlib import Path

import pytest

_SCRIPT = Path(__file__).resolve().parents[2] / "scripts/replay_acme_pilot.py"
_SPEC = importlib.util.spec_from_file_location("replay_acme_pilot", _SCRIPT)
assert _SPEC is not None and _SPEC.loader is not None
replay = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(replay)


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


@pytest.mark.parametrize("outcome", ["cli_failure", "quality_mismatch", "match"])
def test_only_validated_replay_creates_output(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, outcome: str
) -> None:
    checkout = tmp_path / "checkout"
    artifacts = tmp_path / "artifacts"
    output = tmp_path / "result.json"
    archive = artifacts / "benchmark-results-v1/results.json"
    archive.parent.mkdir(parents=True)
    report = {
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
        "runtime": {"git_commit": "sha", "git_dirty": False},
        "groups": {
            "primary": {
                "k": 5,
                "depth": 10,
                "rrf_k": 60,
                "arms": {
                    "bm25": {
                        "mean_recall_at_5": 1.0,
                        "queries": [{"query_id": "P01", "recall_at_5": 1.0}],
                    },
                },
            }
        },
    }
    archive.write_text(json.dumps(report), encoding="utf-8")
    output_report = json.loads(archive.read_bytes())
    if outcome == "quality_mismatch":
        output_report["groups"]["primary"]["arms"]["bm25"]["queries"][0][
            "recall_at_5"
        ] = 0.0
    stdout = json.dumps(output_report).encode()

    def run(command: list[str], **kwargs: object) -> subprocess.CompletedProcess[bytes]:
        if outcome == "cli_failure":
            raise subprocess.CalledProcessError(1, command, output=b"partial result")
        return subprocess.CompletedProcess(command, 0, stdout)

    monkeypatch.setattr(replay, "verify_checkout", lambda *_: None)
    monkeypatch.setattr(replay, "verify_files", lambda *_: None)
    monkeypatch.setattr(replay, "git", lambda *_: b"sha\n")
    monkeypatch.setattr(replay.subprocess, "run", run)
    monkeypatch.setattr(
        sys,
        "argv",
        [
            str(_SCRIPT),
            "--checkout",
            str(checkout),
            "--artifacts",
            str(artifacts),
            "--output",
            str(output),
        ],
    )

    if outcome == "match":
        assert replay.main() == 0
        assert output.read_bytes() == stdout
    else:
        assert replay.main() == 1
        assert not output.exists()
