"""Verify and replay the archived Acme retrieval pilot from a clean checkout."""

import argparse
import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path


def file_sha256(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def verify_files(root: Path, files: dict[str, str]) -> None:
    for relative, expected in files.items():
        path = root / relative
        if path.resolve() != path or not path.is_file():
            raise ValueError(f"missing or linked artifact: {relative}")
        if file_sha256(path) != expected:
            raise ValueError(f"SHA-256 mismatch: {relative}")


def git(checkout: Path, *args: str) -> bytes:
    return subprocess.check_output(["git", "-C", str(checkout), *args])


def verify_checkout(checkout: Path, manifest: dict) -> None:
    """Require the same source tree and pinned inputs on a clean checkout."""
    if (
        Path(
            os.fsdecode(git(checkout, "rev-parse", "--show-toplevel").strip())
        ).resolve()
        != checkout
        or git(checkout, "--no-optional-locks", "status", "--porcelain", "-uall")
        or git(checkout, "rev-parse", "HEAD:src").decode().strip()
        != manifest["checkout_source_tree"]
    ):
        raise ValueError("replay requires a clean checkout with the pinned source tree")
    for relative, expected in manifest["git_blobs_sha256"].items():
        blob = git(checkout, "show", f"HEAD:{relative}")
        actual = (checkout / relative).read_bytes()
        if hashlib.sha256(blob).hexdigest() != expected or actual not in (
            blob,
            blob.replace(b"\n", b"\r\n"),
        ):
            raise ValueError(f"Git blob or working copy differs: {relative}")


def reproducible_fields(report: dict) -> dict:
    """Keep experiment settings, ranks and quality while excluding elapsed time."""
    return {
        "pins": {
            key: report[key]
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
        "groups": {
            group: {
                **{key: values[key] for key in ("k", "depth", "rrf_k")},
                "arms": {
                    arm: {
                        **{
                            key: value
                            for key, value in metrics.items()
                            if key not in ("queries", "latency")
                        },
                        "queries": [
                            {
                                key: value
                                for key, value in row.items()
                                if key != "retrieval_ms"
                            }
                            for row in metrics["queries"]
                        ],
                    }
                    for arm, metrics in values["arms"].items()
                },
            }
            for group, values in report["groups"].items()
        },
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--checkout", type=Path, required=True)
    parser.add_argument("--artifacts", type=Path, required=True)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--verify-only", action="store_true")
    mode.add_argument("--output", type=Path)
    args = parser.parse_args()
    checkout = args.checkout.resolve()
    artifacts = args.artifacts.resolve()
    manifest = json.loads(
        (
            Path(__file__).resolve().parents[1]
            / "demo-data/lf-eval-001-pilot/replay-v1.json"
        ).read_bytes()
    )
    try:
        verify_checkout(checkout, manifest)
        verify_files(artifacts, manifest["local_files_sha256"])
        verify_files(artifacts / "encoder", manifest["encoder"]["files_sha256"])
        if args.verify_only:
            print("Pilot checkout and archived files verified.")
            return 0
        output = args.output.resolve()
        if output.is_relative_to(checkout) or output.is_relative_to(artifacts):
            raise ValueError("output must be outside the checkout and archive")
        archived = json.loads(
            (artifacts / "benchmark-results-v1/results.json").read_bytes()
        )
        env = os.environ.copy()
        env.update(
            PYTHONPATH=str(checkout / "src"),
            PYTHONIOENCODING="utf-8",
            PYTHONNOUSERSITE="1",
            HF_HUB_OFFLINE="1",
            TRANSFORMERS_OFFLINE="1",
            HF_HUB_DISABLE_XET="1",
            HF_HUB_DISABLE_PROGRESS_BARS="1",
            OPENBLAS_NUM_THREADS="1",
        )
        # Use the existing CLI with an additional guard against Python network I/O.
        entry_point = (
            "import os, runpy, sys; "
            "sys.addaudithook(lambda event, args: os._exit(93) "
            "if event in ('socket.connect','socket.getaddrinfo','socket.sendto') "
            "else None); "
            "runpy.run_module('loreforge.evaluation.live_cli', run_name='__main__')"
        )
        command = [
            sys.executable,
            "-B",
            "-c",
            entry_point,
            "--dataset",
            str(artifacts / "benchmark-results-v1/human.json"),
            "--provisional-dataset",
            str(artifacts / "benchmark-results-v1/ai-provisional.json"),
            "--corpus",
            "demo-data/lf-eval-001-pilot/corpus.json",
            "--database",
            str(artifacts / "sqlite-store/benchmark.sqlite"),
            "--database-sha256",
            manifest["local_files_sha256"]["sqlite-store/benchmark.sqlite"],
            "--embedding-dir",
            str(artifacts / "encoder"),
            "--embedding-tree-sha256",
            manifest["encoder"]["tree_sha256"],
            "--threads",
            "1",
            "--arms",
            "bm25",
            "vector",
            "hybrid",
            "--run",
        ]
        result = subprocess.run(
            command, cwd=checkout, env=env, stdout=subprocess.PIPE, check=True
        )
        replay = json.loads(result.stdout)
        if replay["runtime"]["git_dirty"] or replay["runtime"]["git_commit"] != (
            git(checkout, "rev-parse", "HEAD").decode().strip()
        ):
            raise ValueError("CLI did not report the verified clean checkout")
        if reproducible_fields(replay) != reproducible_fields(archived):
            raise ValueError("replay differs from archived rankings or metrics")
        with output.open("xb") as stream:
            stream.write(result.stdout)
    except (OSError, ValueError, subprocess.CalledProcessError) as exc:
        print(f"Pilot replay failed: {exc}", file=sys.stderr)
        return 1
    print(f"Pilot ranks and quality metrics match the archive: {output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
