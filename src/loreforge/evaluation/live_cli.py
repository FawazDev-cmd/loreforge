"""Opt-in CPU benchmark for pinned, offline local models and a SQLite backup."""

import os
import platform
import sqlite3
import subprocess
import sys
from argparse import ArgumentParser, Namespace
from dataclasses import asdict
from importlib import import_module
from importlib.metadata import version
from json import dumps
from pathlib import Path
from types import ModuleType
from uuid import UUID

from loreforge.database.retrieval import (
    SqlAlchemyChunkRepository,
    SqlAlchemyEmbeddingRepository,
    SqlAlchemyRetrievalRepository,
)
from loreforge.embeddings.local import LocalSentenceTransformerProvider
from loreforge.evaluation.live_comparison import RetrievalArm, run_retrieval_comparison
from loreforge.evaluation.live_dataset import (
    CorpusManifest,
    JudgmentStatus,
    ModelSnapshot,
    load_benchmark_dataset,
)
from loreforge.evaluation.live_integration import (
    PreflightError,
    bind_durable_retrieval,
    file_sha256,
    model_tree_sha256,
    open_benchmark_store,
    verify_corpus_rows,
    verify_database_snapshot,
    verify_model_snapshot,
    verify_provider_inference,
)
from loreforge.evaluation.live_runner import (
    TOP_K,
    PairedRunConfig,
    run_paired_benchmark,
)
from loreforge.reranking.local import LocalCrossEncoderReranker
from loreforge.retrieval.bm25 import BM25Config


def main(argv: list[str] | None = None) -> int:
    parser = ArgumentParser(prog="python -m loreforge.evaluation.live_cli")
    parser.add_argument("--dataset", required=True, type=Path)
    parser.add_argument(
        "--corpus", required=True, type=Path, help="Corpus manifest JSON"
    )
    parser.add_argument(
        "--database", required=True, type=Path, help="Local SQLite backup"
    )
    parser.add_argument("--database-sha256", required=True)
    parser.add_argument("--embedding-dir", required=True, type=Path)
    parser.add_argument("--reranker-dir", type=Path)
    parser.add_argument(
        "--arms", nargs="+", choices=list(RetrievalArm), type=RetrievalArm
    )
    parser.add_argument("--provisional-dataset", type=Path)
    parser.add_argument(
        "--embedding-tree-sha256", help="Tree pin for a commit revision"
    )
    parser.add_argument("--reranker-tree-sha256", help="Tree pin for a commit revision")
    parser.add_argument("--threads", type=int, default=1)
    defaults = PairedRunConfig()
    parser.add_argument("--semantic-top-k", type=int, default=defaults.semantic_top_k)
    parser.add_argument("--lexical-top-k", type=int, default=defaults.lexical_top_k)
    parser.add_argument("--candidate-top-k", type=int, default=defaults.candidate_top_k)
    parser.add_argument("--rrf-k", type=int, default=defaults.rrf_k)
    parser.add_argument(
        "--run", action="store_true", help="Run one paired pass after preflight"
    )
    args = parser.parse_args(argv)

    if args.arms:
        if not args.run or args.reranker_dir or args.reranker_tree_sha256:
            parser.error("--arms requires --run and does not accept reranker options")
    elif args.reranker_dir is None or args.provisional_dataset:
        parser.error("paired mode requires --reranker-dir and accepts one dataset")

    try:
        output, failed = (
            (_execute_comparison(args), False) if args.arms else _execute(args)
        )
        sys.stdout.write(
            dumps(output, indent=2, default=_json_value, allow_nan=False) + "\n"
        )
    except PreflightError as exc:
        sys.stderr.write(f"benchmark preflight failed: {exc}\n")
        return 2
    except Exception as exc:
        sys.stderr.write(f"benchmark execution failed: {type(exc).__name__}\n")
        return 2
    return int(failed)


def _execute_comparison(args: Namespace) -> dict[str, object]:
    depth = args.candidate_top_k
    if depth < TOP_K or args.rrf_k < 1 or args.threads < 1:
        raise PreflightError("invalid comparison depth, RRF constant or thread count")
    if args.semantic_top_k != depth or args.lexical_top_k != depth:
        raise PreflightError(
            "comparison arms require equal lexical, semantic and output depths"
        )
    if len(set(args.arms)) != len(args.arms):
        raise PreflightError("comparison arms must be distinct")
    paths = {"primary": args.dataset}
    if args.provisional_dataset is not None:
        paths["ai_provisional"] = args.provisional_dataset
    pins = {group: file_sha256(path) for group, path in paths.items()}
    datasets = {
        group: load_benchmark_dataset(path, args.corpus)
        for group, path in paths.items()
    }
    corpus = datasets["primary"].corpus
    queries = [query for dataset in datasets.values() for query in dataset.queries]
    if len({query.query_id for query in queries}) != len(queries) or any(
        dataset.corpus != corpus for dataset in datasets.values()
    ):
        raise PreflightError("comparison groups need distinct queries and one corpus")
    if any(
        not any(q.judgment_status == JudgmentStatus.JUDGED for q in dataset.queries)
        for dataset in datasets.values()
    ):
        raise PreflightError("each comparison group must contain judged queries")
    runtime = _runtime_metadata()
    embedder = None
    tree = None
    with open_benchmark_store(
        args.database, expected_sha256=args.database_sha256
    ) as sessions:
        dimensions = verify_corpus_rows(sessions, corpus)
        if set(args.arms) != {RetrievalArm.BM25}:
            tree = verify_model_snapshot(
                corpus.embedding_model, args.embedding_dir, args.embedding_tree_sha256
            )
            embedder, threads = create_cpu_embedding_provider(
                corpus.embedding_model, args.embedding_dir, threads=args.threads
            )
            runtime.update(threads)
            probe = "Synthetic model readiness check for the offline comparison."
            if any(query.question == probe for query in queries):
                raise PreflightError("warm-up text overlaps an evaluation question")
            if len(embedder.embed_query(probe).values) != dimensions:
                raise PreflightError(
                    "query vector dimension differs from the frozen store"
                )
        repository = SqlAlchemyRetrievalRepository(
            chunk_repository=SqlAlchemyChunkRepository(sessions),
            embedding_repository=SqlAlchemyEmbeddingRepository(sessions),
        )
        reports = {
            group: run_retrieval_comparison(
                dataset,
                tuple(args.arms),
                repository,
                embedder,
                depth=depth,
                rrf_k=args.rrf_k,
            )
            for group, dataset in datasets.items()
        }
    verify_database_snapshot(args.database, args.database_sha256)
    if tree is not None:
        verify_model_snapshot(corpus.embedding_model, args.embedding_dir, tree)
    if pins != {group: file_sha256(path) for group, path in paths.items()}:
        raise PreflightError("comparison dataset changed during execution")
    return {
        "schema_version": "1.0",
        "snapshot_id": corpus.snapshot_id,
        "corpus_manifest_sha256": corpus.manifest_sha256,
        "database_sha256": args.database_sha256,
        "embedding_model": asdict(corpus.embedding_model) | {"tree_sha256": tree},
        "embedding_dimensions": dimensions,
        "runtime": runtime,
        "bm25": asdict(BM25Config()),
        "reranking": False,
        "group_dataset_sha256": pins,
        "group_dataset_names": {
            group: dataset.name for group, dataset in datasets.items()
        },
        "groups": reports,
    }


def _execute(args: Namespace) -> tuple[dict[str, object], bool]:
    try:
        config = PairedRunConfig(
            semantic_top_k=args.semantic_top_k,
            lexical_top_k=args.lexical_top_k,
            candidate_top_k=args.candidate_top_k,
            rrf_k=args.rrf_k,
        )
    except ValueError as exc:
        raise PreflightError(str(exc)) from None
    if args.threads < 1:
        msg = "CPU thread count must be positive"
        raise PreflightError(msg)
    runtime = _runtime_metadata()
    dataset_digest = file_sha256(args.dataset)
    try:
        dataset = load_benchmark_dataset(args.dataset, args.corpus)
    except ValueError as exc:
        msg = f"invalid benchmark dataset or corpus manifest: {exc}"
        raise PreflightError(msg) from None
    if dataset_digest != file_sha256(args.dataset):
        msg = "dataset changed while loading"
        raise PreflightError(msg)
    judged_questions = tuple(
        query.question
        for query in dataset.queries
        if query.judgment_status is JudgmentStatus.JUDGED
    )
    if not judged_questions:
        msg = "benchmark dataset has no judged queries"
        raise PreflightError(msg)

    report = None
    with open_benchmark_store(
        args.database, expected_sha256=args.database_sha256
    ) as sessions:
        dimensions = verify_corpus_rows(sessions, dataset.corpus)
        embedding_hash = verify_model_snapshot(
            dataset.corpus.embedding_model,
            args.embedding_dir,
            args.embedding_tree_sha256,
        )
        reranker_hash = verify_model_snapshot(
            dataset.corpus.reranker_model, args.reranker_dir, args.reranker_tree_sha256
        )
        embedder, reranker, threads = _local_models(
            dataset.corpus, args.embedding_dir, args.reranker_dir, args.threads
        )
        verify_provider_inference(
            embedder=embedder,
            reranker=reranker,
            dimensions=dimensions,
            judged_questions=judged_questions,
        )
        verify_database_snapshot(args.database, args.database_sha256)
        if (
            model_tree_sha256(args.embedding_dir) != embedding_hash
            or model_tree_sha256(args.reranker_dir) != reranker_hash
        ):
            msg = "local model tree digest changed during preflight"
            raise PreflightError(msg)
        output: dict[str, object] = {
            "schema_version": "1.0",
            "dataset_name": dataset.name,
            "dataset_sha256": dataset_digest,
            "snapshot_id": dataset.corpus.snapshot_id,
            "corpus_manifest_sha256": dataset.corpus.manifest_sha256,
            "database_sha256": args.database_sha256,
            "document_count": len(dataset.corpus.documents),
            "chunk_count": sum(len(doc.chunks) for doc in dataset.corpus.documents),
            "chunking": asdict(dataset.corpus.chunking),
            "embedding_dimensions": dimensions,
            "embedding_model": asdict(dataset.corpus.embedding_model)
            | {"tree_sha256": embedding_hash},
            "reranker_model": asdict(dataset.corpus.reranker_model)
            | {"tree_sha256": reranker_hash},
            "retrieval": asdict(config)
            | {
                "top_k": TOP_K,
                "backend": "sqlalchemy-sqlite-durable",
                "bm25": asdict(BM25Config()),
            },
            "runtime": runtime | threads,
            "report": None,
        }
        if args.run:
            repository = SqlAlchemyRetrievalRepository(
                chunk_repository=SqlAlchemyChunkRepository(sessions),
                embedding_repository=SqlAlchemyEmbeddingRepository(sessions),
            )
            report = run_paired_benchmark(
                dataset=dataset,
                candidate_provider=bind_durable_retrieval(
                    embedder=embedder, repository=repository
                ),
                reranker=reranker,
                config=config,
            )
    if report is None:
        return output, False
    verify_database_snapshot(args.database, args.database_sha256)
    output["report"] = asdict(report)
    return output, any(report.failure_counts.values())


def _runtime_metadata() -> dict[str, object]:
    if sys.version_info[:2] != (3, 13):
        msg = "the benchmark requires LoreForge's Python 3.13 runtime"
        raise PreflightError(msg)
    checkout = Path(__file__).resolve().parents[3]

    def git(*args: str) -> str:
        return subprocess.check_output(
            ["git", *args], cwd=checkout, stderr=subprocess.DEVNULL, text=True
        ).strip()

    try:
        if Path(git("rev-parse", "--show-toplevel")).resolve() != checkout:
            msg = "run the benchmark from a LoreForge source checkout"
            raise PreflightError(msg)
        commit = git("rev-parse", "HEAD")
        dirty = bool(
            git(
                "--no-optional-locks",
                "status",
                "--porcelain",
                "--untracked-files=normal",
            )
        )
    except (OSError, subprocess.CalledProcessError) as exc:
        msg = "benchmark provenance requires Git and a LoreForge source checkout"
        raise PreflightError(msg) from exc
    return {
        "git_commit": commit,
        "git_dirty": dirty,
        "lock_sha256": file_sha256(checkout / "uv.lock"),
        "python": platform.python_version(),
        "system": platform.system(),
        "architecture": platform.machine(),
        "logical_cpus": os.cpu_count(),
        "sqlite": sqlite3.sqlite_version,
        "packages": {
            name: version(name)
            for name in (
                "loreforge",
                "SQLAlchemy",
                "torch",
                "sentence-transformers",
                "transformers",
                "tokenizers",
                "huggingface-hub",
                "numpy",
            )
        },
    }


_CPU_MODEL_OPTIONS = dict(
    device="cpu",
    backend="torch",
    local_files_only=True,
    trust_remote_code=False,
    token=False,
)


def _cpu_runtime(threads: int) -> tuple[ModuleType, dict[str, object]]:
    os.environ.update(
        HF_HUB_OFFLINE="1",
        TRANSFORMERS_OFFLINE="1",
        HF_HUB_DISABLE_TELEMETRY="1",
        HF_HUB_DISABLE_IMPLICIT_TOKEN="1",
        TOKENIZERS_PARALLELISM="false",
        OMP_NUM_THREADS=str(threads),
        MKL_NUM_THREADS=str(threads),
    )
    torch = import_module("torch")
    torch.set_num_threads(threads)
    torch.set_num_interop_threads(1)
    return import_module("sentence_transformers"), {
        "device": "cpu",
        "torch_threads": torch.get_num_threads(),
        "torch_interop_threads": torch.get_num_interop_threads(),
        "omp_threads": threads,
        "mkl_threads": threads,
        "tokenizer_parallelism": False,
        "local_files_only": True,
    }


def _cpu_embedder(
    snapshot: ModelSnapshot, directory: Path, library: ModuleType
) -> LocalSentenceTransformerProvider:
    path = str(directory.resolve())
    return LocalSentenceTransformerProvider(
        model_name=snapshot.model_name,
        batch_size=snapshot.batch_size,
        _model_factory=lambda _: library.SentenceTransformer(
            path, **_CPU_MODEL_OPTIONS
        ),
    )


def create_cpu_embedding_provider(
    snapshot: ModelSnapshot, directory: Path, threads: int
) -> tuple[LocalSentenceTransformerProvider, dict[str, object]]:
    """Configure the local CPU encoder for an already verified snapshot."""
    library, runtime = _cpu_runtime(threads)
    return _cpu_embedder(snapshot, directory, library), runtime


def _local_models(
    corpus: CorpusManifest,
    embedding_dir: Path,
    reranker_dir: Path,
    threads: int,
) -> tuple[
    LocalSentenceTransformerProvider, LocalCrossEncoderReranker, dict[str, object]
]:
    library, runtime = _cpu_runtime(threads)
    embedder = _cpu_embedder(corpus.embedding_model, embedding_dir, library)
    reranker_path = str(reranker_dir.resolve())
    reranker = LocalCrossEncoderReranker(
        model_name=corpus.reranker_model.model_name,
        batch_size=corpus.reranker_model.batch_size,
        _model_factory=lambda _: library.CrossEncoder(
            reranker_path, **_CPU_MODEL_OPTIONS
        ),
    )
    return (
        embedder,
        reranker,
        runtime | {"warmup": "synthetic-query-and-pair-preflight"},
    )


def _json_value(value: object) -> str:
    if isinstance(value, UUID):
        return str(value)
    msg = "unsupported benchmark report value"
    raise TypeError(msg)


if __name__ == "__main__":
    raise SystemExit(main())
