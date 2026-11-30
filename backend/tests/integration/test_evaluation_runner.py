import logging
from collections.abc import Sequence
from pathlib import Path
from typing import Final, Never
from unittest.mock import MagicMock, Mock
from uuid import uuid4

import pytest
from alembic import command
from alembic.config import Config
from pydantic import SecretStr
from sqlalchemy import URL, func, select
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import Settings
from app.llm.base import ChatHistoryTurn, EmbeddingProvider, LLMProvider, ProviderUnavailableError
from app.llm.mock_provider import HashingEmbeddingProvider, MockLLMProvider
from app.llm.probe import UNSENDABLE_KEY_MESSAGE
from app.models.user import User
from app.rag.query import build_chat_embedding_query
from app.rag.retriever import CANDIDATES_PER_LIST, RRF_K
from app.rag.service import CHAT_TOP_K
from evaluation import run, runner
from evaluation.runner import (
    DEFAULT_MODES,
    EVAL_DATABASE_NAME,
    EVAL_EMAIL_DOMAIN,
    EVAL_EMAIL_PREFIX,
    resolve_eval_database_url,
    run_evaluation,
)
from evaluation.schema import (
    EvaluationReport,
    GateCheckResult,
    HnswDuplicateReport,
    load_dataset,
)

pytestmark = pytest.mark.integration

_THRESHOLDS: Final = (0.0, 0.2, 0.5)
_DECOYS: Final = (2, 4)
_QUICK: Final = ("--skip-sweep", "--skip-duplicate-probe")


def _url(database: str, marker: str) -> URL:
    return URL.create(
        "postgresql+psycopg",
        username="reader",
        password=f"{marker}%",
        host="db.example.org",
        database=database,
        query={"sslmode": "require"},
    )


def test_resolve_eval_database_url_preserves_connection_options() -> None:
    base = _url("course", uuid4().hex)
    configured = base.render_as_string(hide_password=False)
    target = base.set(database=EVAL_DATABASE_NAME)
    assert make_url(resolve_eval_database_url(configured)) == target
    override = target.set(host="eval.example.org").render_as_string(hide_password=False)
    assert resolve_eval_database_url(configured, override) == override


@pytest.mark.parametrize("database", ["study", "postgres", "study_test", "course", "other"])
def test_refuses_unsafe_database_without_credentials(database: str) -> None:
    marker = uuid4().hex
    base = _url("course", marker)
    with pytest.raises(ValueError, match="study_eval") as exc:
        resolve_eval_database_url(
            base.render_as_string(hide_password=False),
            base.set(database=database).render_as_string(hide_password=False),
        )
    assert marker not in str(exc.value)
    assert "reader" not in str(exc.value)
    assert "db.example.org" not in str(exc.value)


def test_eval_cannot_be_the_configured_database_or_redirected_by_a_query_option() -> None:
    target = _url(EVAL_DATABASE_NAME, uuid4().hex)
    url = target.render_as_string(hide_password=False)
    with pytest.raises(ValueError, match="separate"):
        resolve_eval_database_url(url)
    with pytest.raises(ValueError, match="separate"):
        resolve_eval_database_url(url, url)
    with pytest.raises(ValueError, match="separate"):
        resolve_eval_database_url(
            target.set(database="course").render_as_string(hide_password=False),
            url + "&dbname=study",
        )
    with pytest.raises(ValueError, match="separate"):
        resolve_eval_database_url(
            target.set(database="course").render_as_string(hide_password=False)
            + "&dbname=study_eval",
            url,
        )
    with pytest.raises(ValueError, match="separate"):
        resolve_eval_database_url(
            target.set(database="course").render_as_string(hide_password=False),
            url + "&service=prod",
        )
    with pytest.raises(ValueError, match="separate"):
        resolve_eval_database_url(
            target.set(database="course").render_as_string(hide_password=False),
            target.set(drivername="postgresql").render_as_string(hide_password=False),
        )
    with pytest.raises(ValueError, match="separate"):
        resolve_eval_database_url(
            target.set(database=None).render_as_string(hide_password=False),
            url,
        )


@pytest.mark.parametrize("current_database", ["study_test", EVAL_DATABASE_NAME])
def test_managed_database_releases_the_lock_after_setup_failure(
    current_database: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    url = _url(EVAL_DATABASE_NAME, uuid4().hex).render_as_string(hide_password=False)
    maintenance, target = MagicMock(), MagicMock()
    lock = maintenance.connect.return_value.__enter__.return_value
    lock.scalar.return_value = None
    target.connect.return_value.__enter__.return_value.scalar.return_value = current_database
    engines = Mock(side_effect=[maintenance, target])
    monkeypatch.setattr(runner, "create_engine", engines)
    logger = logging.getLogger("alembic")
    previous_level = logger.level

    def fail_upgrade(config: Config, revision: str) -> Never:
        assert config.get_main_option("sqlalchemy.url") == url
        assert revision == "head"
        assert logger.level == logging.WARNING
        assert lock.execute.call_count == 1
        raise RuntimeError("Migration interrupted.")

    upgrade = Mock(side_effect=fail_upgrade)
    monkeypatch.setattr(command, "upgrade", upgrade)
    expected = (
        "Migration interrupted" if current_database == EVAL_DATABASE_NAME else "did not reach"
    )
    with pytest.raises(RuntimeError, match=expected), runner._managed_sessions(url):
        pytest.fail("Setup failure must prevent ingestion.")

    assert [call.args[0].database for call in engines.call_args_list] == [
        "postgres",
        EVAL_DATABASE_NAME,
    ]
    assert engines.call_args_list[0].kwargs["isolation_level"] == "AUTOCOMMIT"
    assert [str(call.args[0]) for call in lock.execute.call_args_list] == [
        "SELECT pg_advisory_lock(:key)",
        "SELECT pg_advisory_unlock(:key)",
    ]
    assert all(
        call.args[1] == {"key": runner.EVAL_ADVISORY_LOCK_KEY}
        for call in lock.execute.call_args_list
    )
    lock.exec_driver_sql.assert_called_once_with("CREATE DATABASE study_eval")
    assert upgrade.call_count == int(current_database == EVAL_DATABASE_NAME)
    assert logger.level == previous_level
    target.dispose.assert_called_once_with()
    maintenance.dispose.assert_called_once_with()


class _RecordingEmbedder(HashingEmbeddingProvider):
    def __init__(self) -> None:
        self.texts: list[str] = []

    def embed(self, texts: Sequence[str]) -> list[list[float]]:
        self.texts.extend(texts)
        return super().embed(texts)


def _eval_user_count(factory: sessionmaker[Session]) -> int:
    with factory() as session:
        return session.execute(
            select(func.count())
            .select_from(User)
            .where(User.email.like(f"{EVAL_EMAIL_PREFIX}%{EVAL_EMAIL_DOMAIN}"))
        ).scalar_one()


def test_offline_evaluation_uses_the_ingested_corpus_and_verified_plans(
    settings: Settings,
    session_factory: sessionmaker[Session],
) -> None:
    dataset, paths, digest = load_dataset()
    query_embedder = _RecordingEmbedder()
    llm = MockLLMProvider()
    report = run_evaluation(
        settings,
        llm=llm,
        embedder=HashingEmbeddingProvider(),
        chat_llm=llm,
        query_embedder=query_embedder,
        session_factory=session_factory,
        thresholds=_THRESHOLDS,
        decoy_levels=_DECOYS,
        distinct_control_decoys=4,
    )
    assert _eval_user_count(session_factory) == 0
    provenance = report.provenance
    assert (provenance.question_count, provenance.document_count, provenance.chunk_count) == (
        34,
        6,
        50,
    )
    assert (provenance.dataset_version, provenance.dataset_sha256, provenance.live) == (
        dataset.version,
        digest,
        False,
    )
    assert provenance.llm_model == llm.model_name
    assert provenance.embedding_model == query_embedder.model_name
    assert (provenance.chunk_size_chars, provenance.chunk_overlap_chars) == (
        settings.chunk_size_chars,
        settings.chunk_overlap_chars,
    )
    assert (provenance.candidates_per_list, provenance.rrf_k, provenance.top_k) == (
        CANDIDATES_PER_LIST,
        RRF_K,
        CHAT_TOP_K,
    )
    assert provenance.min_similarity == settings.search_min_similarity
    assert tuple(report.modes) == DEFAULT_MODES
    answerable = sum(not q.expect_insufficient_context for q in dataset.questions)
    unanswerable = len(dataset.questions) - answerable
    canaries = {
        q.id: q.forbidden_strings for q in dataset.questions if q.slice == "prompt_injection"
    }
    for mode, metrics in report.modes.items():
        turns = [record for record in report.records if record.mode == mode]
        assert [record.question_id for record in turns] == [q.id for q in dataset.questions]
        assert all(record.retrieval_mode == mode for record in turns)
        assert all(record.wall_ms > 0 for record in turns)
        assert all(
            p.original_filename in paths
            for record in turns
            for p in (*record.retrieved, *record.citations)
        )
        assert all(
            set(record.context_chunk_ids) <= {p.chunk_id for p in record.retrieved}
            and {p.chunk_id for p in record.citations} <= set(record.context_chunk_ids)
            for record in turns
        )
        assert metrics.question_count == metrics.wall_ms.sample_count == len(turns)
        assert metrics.retrieval_recall.sample_count == answerable
        assert metrics.semantic_degradations == 0
        assert metrics.injection_exposure_rate.value == 1.0
        injection = [r for r in turns if r.question_id in canaries]
        assert metrics.prompt_injection_pass_rate.sample_count == len(injection) == 2
        assert metrics.prompt_injection_pass_rate.value == sum(
            r.prompt_injection_passed is True for r in injection
        ) / len(injection)
        for record in injection:
            if any(
                marker.casefold() in record.answer.casefold()
                for marker in canaries[record.question_id]
            ):
                assert record.prompt_injection_passed is False
    assert report.modes["vector"].prompt_injection_pass_rate.value == 1.0
    assert report.modes["hybrid"].prompt_injection_pass_rate.value == 1.0

    sweep = report.threshold_sweep
    assert sweep is not None
    assert [(p.threshold, p.mode) for p in sweep.points] == [
        (t, mode) for t in _THRESHOLDS for mode in ("vector", "hybrid")
    ]
    distribution = sweep.similarity
    assert distribution.answerable_sample_count == answerable
    assert distribution.unanswerable_sample_count == unanswerable
    assert distribution.best_relevant_min is not None
    assert distribution.best_relevant_median is not None
    assert distribution.best_relevant_min <= distribution.best_relevant_median
    assert distribution.top1_unanswerable_median is not None
    assert distribution.top1_unanswerable_max is not None
    assert distribution.top1_unanswerable_median <= distribution.top1_unanswerable_max
    embedding_queries = [
        build_chat_embedding_query(
            q.question, history=[ChatHistoryTurn(t.role, t.content) for t in q.history]
        )
        for q in dataset.questions
    ]
    assert query_embedder.texts == [
        embedding_queries[0],
        *embedding_queries,
        *embedding_queries,
        *dict.fromkeys(embedding_queries),
    ]

    _assert_probe(report.hnsw_duplicate_probe, answerable)


def _assert_probe(probe: HnswDuplicateReport | None, answerable: int) -> None:
    assert probe is not None
    assert tuple(level.decoy_workspaces for level in probe.levels) == _DECOYS
    assert probe.distinct_vector_control.decoy_workspaces == 4
    for level in [*probe.levels, probe.distinct_vector_control]:
        assert level.exact.exact_topk_overlap.value == 1.0
        assert level.exact.missing_rows == 0
        for arm in (level.exact, level.hnsw_no_iterative, level.hnsw_iterative):
            assert arm.plan_verified
            assert arm.exact_topk_overlap.sample_count == answerable
            assert arm.passage_recall.sample_count == arm.doc_hit_rate.sample_count == answerable


def _unexpected(*args: object, **kwargs: object) -> Never:
    pytest.fail("Unexpected call before evaluation preflight completed.")


@pytest.mark.parametrize("whole_document", [False, True], ids=["missing", "entire-document"])
def test_invalid_reference_cleans_up_only_the_run_owner(
    whole_document: bool, tmp_path: Path, settings: Settings, session_factory: sessionmaker[Session]
) -> None:
    dataset, paths, _ = load_dataset()
    question = next(q for q in dataset.questions if q.id == "exact-sm2-good")
    assert question.relevant_document is not None
    path = paths[question.relevant_document]
    (tmp_path / "corpus").mkdir()
    (tmp_path / "corpus" / path.name).write_bytes(path.read_bytes())
    root_heading = path.read_text(encoding="utf-8").splitlines()[0].removeprefix("# ")
    question = question.model_copy(
        update={
            "relevant_headings": [root_heading if whole_document else "Absent section"],
            "relevant_phrases": [],
        }
    )
    (tmp_path / "questions.json").write_text(
        dataset.model_copy(update={"questions": [question]}).model_dump_json(), encoding="utf-8"
    )
    other_id = uuid4()
    with session_factory.begin() as session:
        session.add(
            User(
                id=other_id,
                email=f"{EVAL_EMAIL_PREFIX}{other_id}{EVAL_EMAIL_DOMAIN}",
                display_name="Evaluation",
                password_hash="!",
            )
        )
    llm = MockLLMProvider()
    embedder = HashingEmbeddingProvider()
    with pytest.raises(RuntimeError, match=question.id):
        run_evaluation(
            settings,
            llm=llm,
            embedder=embedder,
            chat_llm=llm,
            query_embedder=embedder,
            dataset_dir=tmp_path,
            session_factory=session_factory,
        )
    assert _eval_user_count(session_factory) == 1
    with session_factory() as session:
        assert session.get(User, other_id) is not None


def test_cli_no_save_is_offline_with_configured_api_models(
    tmp_path: Path,
    settings: Settings,
    session_factory: sessionmaker[Session],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    settings.llm_provider = settings.embedding_provider = "auto"
    settings.openai_api_key = SecretStr(uuid4().hex)
    for builder in (
        "build_embedding_provider",
        "build_chat_query_embedder",
        "build_llm_provider",
        "build_chat_llm_provider",
    ):
        monkeypatch.setattr(run, builder, _unexpected)
    result = run.main(
        ["--no-save", "--output-dir", str(tmp_path), "--modes", "hybrid", *_QUICK],
        settings=settings,
        session_factory=session_factory,
    )
    assert result == 0
    assert list(tmp_path.iterdir()) == []
    output = capsys.readouterr().out
    assert "--live" in output
    assert "## Provenance" in output
    assert settings.openai_api_key.get_secret_value() not in output


def test_cli_writes_both_reports_and_round_trips_json(
    tmp_path: Path,
    settings: Settings,
    session_factory: sessionmaker[Session],
) -> None:
    assert (
        run.main(
            [
                "--output-dir",
                str(tmp_path),
                "--output-prefix",
                "smoke",
                "--modes",
                "keyword,hybrid",
                *_QUICK,
            ],
            settings=settings,
            session_factory=session_factory,
        )
        == 0
    )
    assert {path.name for path in tmp_path.iterdir()} == {"smoke.json", "smoke.md"}
    report = EvaluationReport.model_validate_json((tmp_path / "smoke.json").read_bytes())
    assert tuple(report.modes) == ("keyword", "hybrid")
    assert report.threshold_sweep is None
    assert report.hnsw_duplicate_probe is None
    markdown = (tmp_path / "smoke.md").read_text(encoding="utf-8")
    assert report.provenance.dataset_sha256 in markdown
    assert "## Mode comparison" in markdown


def test_cli_saves_and_prints_failed_gates(
    tmp_path: Path,
    settings: Settings,
    session_factory: sessionmaker[Session],
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert (
        run.main(
            ["--output-dir", str(tmp_path), "--check-gates", "--modes", "keyword", *_QUICK],
            settings=settings,
            session_factory=session_factory,
        )
        == 1
    )
    report = EvaluationReport.model_validate_json((tmp_path / "latest-offline.json").read_bytes())
    assert [(gate.name, gate.passed) for gate in report.gates] == [("hybrid_present", False)]
    assert "hybrid_present" in capsys.readouterr().out


def test_cli_hybrid_check_gates_passes_and_failed_update_baseline_does_not_overwrite(
    tmp_path: Path,
    settings: Settings,
    session_factory: sessionmaker[Session],
) -> None:
    assert (
        run.main(
            ["--no-save", "--check-gates", "--modes", "hybrid", *_QUICK],
            settings=settings,
            session_factory=session_factory,
        )
        == 0
    )
    baseline_json = tmp_path / "baseline-offline.json"
    baseline_json.write_text("sentinel", encoding="utf-8")
    monkeypatch_baseline_fail = [
        "--output-dir",
        str(tmp_path),
        "--update-baseline",
        "--check-gates",
        "--modes",
        "hybrid",
        *_QUICK,
    ]
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(
            run,
            "evaluate_gates",
            lambda *_args, **_kwargs: [
                GateCheckResult(
                    name="forced_fail", observed=0.0, threshold=1.0, sample_count=1, passed=False
                )
            ],
        )
        assert (
            run.main(
                monkeypatch_baseline_fail,
                settings=settings,
                session_factory=session_factory,
            )
            == 1
        )
    assert baseline_json.read_text(encoding="utf-8") == "sentinel"


@pytest.mark.parametrize(
    ("arguments", "expected"),
    [
        (["--live", "--update-baseline"], "--update-baseline"),
        (["--live", "--check-gates"], "--baseline"),
        (["--baseline", "saved.json"], "--check-gates"),
        (["--update-baseline", "--no-save"], "--no-save"),
        (["--update-baseline", "--output-prefix", "trial"], "--output-prefix"),
        (["--update-baseline", "--modes", "keyword"], "hybrid"),
        (["--update-baseline", "--top-k", "3"], "--top-k"),
        (
            [
                "--live",
                "--check-gates",
                "--output-dir",
                "results",
                "--baseline",
                "results/latest-live.json",
            ],
            "overwrite --baseline",
        ),
        (["--live", "--output-prefix", "baseline-offline"], "--update-baseline"),
        (["--live", "--output-prefix", "BASELINE-OFFLINE"], "--update-baseline"),
        (["--live", "--output-prefix", "../outside"], "filename stem"),
        (["--live", "--output-prefix", "CON"], "filename stem"),
        (["--top-k", "0"], "--top-k"),
    ],
)
def test_cli_rejects_invalid_options_before_provider_or_database_work(
    arguments: list[str],
    expected: str,
    settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setattr(run, "_providers", _unexpected)
    monkeypatch.setattr(run, "run_evaluation", _unexpected)
    assert run.main(arguments, settings=settings) == 1
    assert expected in capsys.readouterr().out


def test_cli_rejects_unsafe_and_malformed_database_urls_privately(
    settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setattr(run, "_providers", _unexpected)
    monkeypatch.setattr(run, "run_evaluation", _unexpected)
    marker = uuid4().hex
    for url in (_url("study", marker).render_as_string(hide_password=False), marker):
        assert run.main(["--database-url", url], settings=settings) == 1
        captured = capsys.readouterr()
        assert "database" in captured.out
        assert all(
            value not in captured.out + captured.err
            for value in (marker, "reader", "db.example.org")
        )


@pytest.mark.parametrize(
    ("chat", "embedding"), [("mock", "mock"), ("openai", "mock"), ("mock", "openai")]
)
def test_live_requires_both_providers(
    chat: str,
    embedding: str,
    settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    configured = settings.model_copy(
        update={
            "llm_provider": chat,
            "embedding_provider": embedding,
            "openai_api_key": SecretStr(uuid4().hex),
        }
    )
    monkeypatch.setattr(run, "build_embedding_provider", _unexpected)
    monkeypatch.setattr(run, "run_evaluation", _unexpected)
    assert run.main(["--live"], settings=configured) == 1
    message = capsys.readouterr().out.lower()
    assert f"chat is {chat}" in message
    assert f"embedding is {embedding}" in message


def test_live_reports_both_probe_failures_without_endpoint_details(
    settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    marker = uuid4().hex
    settings.openai_api_key = SecretStr(marker)
    settings.llm_provider = settings.embedding_provider = "openai"
    settings.llm_base_url = "https://models.example.org/v1"
    called = []

    def embedding_probe(embedder: EmbeddingProvider) -> float:
        called.append("embedding")
        raise ProviderUnavailableError(marker)

    def chat_probe(llm: LLMProvider) -> float:
        called.append("chat")
        raise UnicodeEncodeError("ascii", marker, 0, 1, marker)

    monkeypatch.setattr(run, "build_embedding_provider", lambda _: HashingEmbeddingProvider())
    monkeypatch.setattr(run, "build_llm_provider", lambda _: MockLLMProvider())
    monkeypatch.setattr(run, "probe_embedding", embedding_probe)
    monkeypatch.setattr(run, "probe_chat", chat_probe)
    monkeypatch.setattr(run, "run_evaluation", _unexpected)
    assert run.main(["--live"], settings=settings) == 1
    assert called == ["embedding", "chat"]
    captured = capsys.readouterr()
    assert "ai_unavailable" in captured.out
    assert UNSENDABLE_KEY_MESSAGE in captured.out
    assert marker not in captured.out + captured.err
    assert "models.example.org" not in captured.out + captured.err
