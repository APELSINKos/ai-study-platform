"""Command-line entry point for the retrieval evaluation."""

import argparse
import sys
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Final

from alembic.util import CommandError
from pydantic import ValidationError
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import Settings, get_settings
from app.core.logging import configure_logging
from app.llm.base import EmbeddingProvider, LLMProvider, ProviderError
from app.llm.factory import (
    build_chat_llm_provider,
    build_chat_query_embedder,
    build_embedding_provider,
    build_llm_provider,
    selected_models,
)
from app.llm.mock_provider import HashingEmbeddingProvider, MockLLMProvider
from app.llm.probe import UNSENDABLE_KEY_MESSAGE, probe_chat, probe_embedding
from app.rag.service import CHAT_TOP_K
from app.schemas.search import SearchMode
from evaluation.metrics import METRIC_VERSION
from evaluation.report import (
    evaluate_gates,
    render_markdown,
    validate_report_prefix,
    write_report,
)
from evaluation.runner import (
    DEFAULT_MODES,
    EvaluationError,
    load_dataset,
    resolve_eval_database_url,
    run_evaluation,
)
from evaluation.schema import EvaluationReport

DEFAULT_OUTPUT_DIR: Final = Path(__file__).resolve().parent / "results"
_BASELINE_PREFIX: Final = "baseline-offline"


class _Options(argparse.Namespace):
    modes: tuple[SearchMode, ...]
    top_k: int
    live: bool
    output_dir: Path
    output_prefix: str | None
    update_baseline: bool
    no_save: bool
    check_gates: bool
    baseline: Path | None
    skip_sweep: bool
    skip_duplicate_probe: bool
    database_url: str | None


def _modes(value: str) -> tuple[SearchMode, ...]:
    choices: dict[str, SearchMode] = {mode: mode for mode in DEFAULT_MODES}
    try:
        return tuple(choices[name.strip()] for name in value.split(","))
    except KeyError:
        raise argparse.ArgumentTypeError("choose from vector, keyword, hybrid") from None


def _arguments(argv: Sequence[str] | None) -> _Options:
    parser = argparse.ArgumentParser(
        prog="python -m evaluation.run",
        description="Evaluate grounded retrieval on the study corpus.",
    )
    parser.add_argument(
        "--modes", type=_modes, default=DEFAULT_MODES, help="comma-separated retrieval modes"
    )
    parser.add_argument("--top-k", type=int, default=CHAT_TOP_K, help="number of passages to score")
    parser.add_argument("--live", action="store_true", help="use the configured API models")
    parser.add_argument(
        "--output-dir", type=Path, default=DEFAULT_OUTPUT_DIR, help="report directory"
    )
    parser.add_argument("--output-prefix", help="filename stem for both reports")
    parser.add_argument("--update-baseline", action="store_true", help="write the offline baseline")
    parser.add_argument(
        "--no-save", action="store_true", help="print the report without saving files"
    )
    parser.add_argument("--check-gates", action="store_true", help="fail if regression checks fail")
    parser.add_argument("--baseline", type=Path, help="saved JSON report for regression checks")
    parser.add_argument(
        "--skip-sweep", action="store_true", help="skip similarity threshold calibration"
    )
    parser.add_argument(
        "--skip-duplicate-probe", action="store_true", help="skip the HNSW diagnostic"
    )
    parser.add_argument("--database-url", help="override the connection URL for study_eval")
    return parser.parse_args(argv, namespace=_Options())


def _validate(options: _Options) -> None:
    if options.update_baseline and (
        options.live or options.no_save or options.output_prefix is not None
    ):
        raise ValueError(
            "--update-baseline cannot be combined with --live, --no-save or --output-prefix."
        )
    if options.update_baseline and ("hybrid" not in options.modes or options.top_k != CHAT_TOP_K):
        raise ValueError(f"--update-baseline requires hybrid mode and --top-k {CHAT_TOP_K}.")
    if options.baseline is not None and not options.check_gates:
        raise ValueError("--baseline requires --check-gates.")
    if options.live and options.check_gates and options.baseline is None:
        raise ValueError("--live with --check-gates requires a saved --baseline.")
    if options.top_k < 1:
        raise ValueError("--top-k must be at least 1.")
    if not options.no_save:
        prefix = _prefix(options)
        validate_report_prefix(prefix)
        if options.baseline is not None:
            baseline_path = options.baseline.resolve()
            json_dest = (options.output_dir / f"{prefix}.json").resolve()
            md_dest = (options.output_dir / f"{prefix}.md").resolve()
            if baseline_path in {json_dest, md_dest}:
                raise ValueError(
                    "Report output would overwrite --baseline; "
                    "pass --no-save or another --output-prefix."
                )
    if (
        not options.no_save
        and options.output_prefix is not None
        and options.output_prefix.casefold() == _BASELINE_PREFIX.casefold()
        and options.output_dir.resolve() == DEFAULT_OUTPUT_DIR.resolve()
    ):
        raise ValueError("Use --update-baseline to replace the saved offline baseline.")


@dataclass(frozen=True, slots=True)
class _Providers:
    llm: LLMProvider
    embedder: EmbeddingProvider
    chat_llm: LLMProvider
    query_embedder: EmbeddingProvider


def _probe(kind: str, call: Callable[[], float]) -> bool:
    try:
        call()
    except UnicodeEncodeError:
        print(f"The {kind} probe failed because {UNSENDABLE_KEY_MESSAGE}")
        return False
    except ProviderError as error:
        print(f"The {kind} probe failed ({error.code}).")
        return False
    return True


def _providers(settings: Settings, *, live: bool) -> _Providers | None:
    if not live:
        print("Using offline models. Use --live to exercise the configured API models.")
        mock = MockLLMProvider()
        hashing = HashingEmbeddingProvider()
        return _Providers(mock, hashing, mock, hashing)
    selection = selected_models(settings)
    if selection.chat.provider != "openai" or selection.embedding.provider != "openai":
        print(
            f"--live requires both providers to be openai. Chat is {selection.chat.provider} "
            f"and embedding is {selection.embedding.provider}."
        )
        return None
    embedder = build_embedding_provider(settings)
    llm = build_llm_provider(settings)
    embedding_ok = _probe("embedding", lambda: probe_embedding(embedder))
    chat_ok = _probe("chat", lambda: probe_chat(llm))
    if not (embedding_ok and chat_ok):
        return None
    return _Providers(
        llm, embedder, build_chat_llm_provider(settings), build_chat_query_embedder(settings)
    )


def _prefix(options: _Options) -> str:
    if options.update_baseline:
        return _BASELINE_PREFIX
    if options.output_prefix is not None:
        return options.output_prefix
    return "latest-live" if options.live else "latest-offline"


def _load_baseline(options: _Options) -> EvaluationReport | None:
    if not options.check_gates or options.baseline is None:
        return None
    try:
        baseline = EvaluationReport.model_validate_json(options.baseline.read_bytes())
    except (OSError, ValidationError):
        raise ValueError(
            "--baseline must name a readable evaluation report in JSON format."
        ) from None
    if baseline.provenance.live != options.live:
        raise ValueError("Baseline live/offline mode must match the current evaluation run.")
    if baseline.provenance.top_k != options.top_k:
        raise ValueError("Baseline top_k does not match --top-k.")
    if baseline.provenance.metric_version != METRIC_VERSION:
        raise ValueError("Baseline metric_version does not match the current scoring version.")
    _, _, dataset_sha256 = load_dataset()
    if baseline.provenance.dataset_sha256 != dataset_sha256:
        raise ValueError("Baseline dataset_sha256 does not match the current dataset.")
    return baseline


def _evaluate(
    options: _Options,
    settings: Settings,
    url: str,
    session_factory: sessionmaker[Session] | None,
) -> EvaluationReport | None:
    try:
        providers = _providers(settings, live=options.live)
        if providers is None:
            return None
        return run_evaluation(
            settings,
            llm=providers.llm,
            embedder=providers.embedder,
            chat_llm=providers.chat_llm,
            query_embedder=providers.query_embedder,
            live=options.live,
            modes=options.modes,
            top_k=options.top_k,
            skip_sweep=options.skip_sweep,
            skip_duplicate_probe=options.skip_duplicate_probe,
            database_url=url,
            session_factory=session_factory,
        )
    except (SQLAlchemyError, CommandError):
        print(
            "Evaluation database operation failed. Check the connection and migration permissions."
        )
    except UnicodeEncodeError:
        print(f"A model request failed because {UNSENDABLE_KEY_MESSAGE}")
    except ProviderError as error:
        print(f"A model request failed ({error.code}).")
    except EvaluationError as error:
        print(error)
    except (RuntimeError, OSError, ValueError):
        print("Evaluation could not complete. Check the corpus and model settings.")
    return None


def main(
    argv: Sequence[str] | None = None,
    *,
    settings: Settings | None = None,
    session_factory: sessionmaker[Session] | None = None,
) -> int:
    options = _arguments(argv)
    try:
        _validate(options)
        settings = get_settings() if settings is None else settings
        url = resolve_eval_database_url(settings.database_url, options.database_url)
        baseline = _load_baseline(options)
    except ValidationError:
        print("Invalid evaluation settings.")
        return 1
    except ValueError as error:
        print(error)
        return 1
    configure_logging("WARNING", settings.log_format)
    report = _evaluate(options, settings, url, session_factory)
    if report is None:
        return 1
    if options.check_gates:
        try:
            gates = evaluate_gates(report, baseline=baseline)
        except ValueError as error:
            print(error)
            return 1
        report = report.model_copy(update={"gates": gates})
    failed = any(not gate.passed for gate in report.gates)
    if not options.no_save and not (options.update_baseline and failed):
        try:
            write_report(report, options.output_dir, _prefix(options))
        except (ValueError, OSError):
            print("Could not write the reports. Check --output-dir and --output-prefix.")
            return 1
    print(render_markdown(report), end="")
    return int(failed)


if __name__ == "__main__":
    sys.exit(main())
