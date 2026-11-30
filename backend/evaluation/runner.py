"""Run the retrieval evaluation against an isolated, freshly ingested corpus."""

import logging
import math
import random
import time
from collections import Counter
from collections.abc import Iterable, Iterator, Mapping, Sequence
from contextlib import contextmanager, nullcontext
from dataclasses import dataclass
from datetime import UTC, datetime
from hashlib import sha256
from pathlib import Path
from statistics import fmean
from tempfile import TemporaryDirectory
from typing import Final, Literal
from uuid import UUID, uuid4, uuid5

from alembic import command
from alembic.config import Config
from sqlalchemy import (
    URL,
    ClauseElement,
    Connection,
    Executable,
    Select,
    create_engine,
    delete,
    func,
    insert,
    select,
    text,
    update,
)
from sqlalchemy.engine import make_url
from sqlalchemy.exc import ArgumentError, SQLAlchemyError
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.sql.compiler import SQLCompiler

from app.core.config import Settings
from app.core.timing import MS_PER_SECOND
from app.documents.cleaning import clean_text
from app.documents.storage import FileStorage
from app.llm.base import ChatHistoryTurn, EmbeddingProvider, LLMProvider
from app.models.document import Document, DocumentContentType
from app.models.document_chunk import EMBEDDING_DIMENSIONS, DocumentChunk
from app.models.user import User
from app.models.workspace import Workspace
from app.rag.citations import CitationSnapshot, clean_chat_text
from app.rag.context import build_context
from app.rag.query import build_chat_embedding_query, build_chat_keyword_query
from app.rag.retriever import CANDIDATES_PER_LIST, RRF_K, RetrievedChunk, Retriever
from app.rag.service import CHAT_TOP_K, RAGService
from app.rag.vector_store import (
    ITERATIVE_SCAN_MODE,
    VectorCandidate,
    VectorStore,
    nearest_statement,
)
from app.schemas.search import SearchMode
from evaluation.metrics import (
    METRIC_VERSION,
    IngestedChunk,
    RawTurnOutcome,
    aggregate_mode_metrics,
    compute_similarity_distribution,
    compute_threshold_point,
    compute_tie_aware_overlap,
    evaluate_turn,
    rank_passages,
    resolve_relevant_chunks,
)
from evaluation.schema import (
    DEFAULT_DATASET_DIR,
    EvalPassage,
    EvalProvenance,
    EvalQuestion,
    EvaluationReport,
    HnswArmMetrics,
    HnswDuplicateReport,
    HnswLevelReport,
    MetricValue,
    QuestionEvalRecord,
    SimilarityDistribution,
    ThresholdSweepReport,
    load_dataset,
)

__all__ = [
    "DEFAULT_DATASET_DIR",
    "DEFAULT_MODES",
    "DEFAULT_THRESHOLDS",
    "DISTINCT_CONTROL_DECOYS",
    "DUPLICATE_DECOY_LEVELS",
    "EVAL_ADVISORY_LOCK_KEY",
    "EVAL_DATABASE_NAME",
    "EVAL_EMAIL_DOMAIN",
    "EVAL_EMAIL_PREFIX",
    "FORBIDDEN_EVAL_DATABASES",
    "HNSW_INDEX_NAME",
    "MAINTENANCE_DATABASE",
    "EvaluationError",
    "load_dataset",
    "resolve_eval_database_url",
    "run_evaluation",
    "run_hnsw_duplicate_probe",
    "run_threshold_sweep",
]

EVAL_DATABASE_NAME: Final = "study_eval"
MAINTENANCE_DATABASE: Final = "postgres"
FORBIDDEN_EVAL_DATABASES: Final = frozenset({"study", "postgres", "study_test"})
EVAL_ADVISORY_LOCK_KEY: Final = 710_202_610
EVAL_EMAIL_PREFIX: Final = "eval-"
EVAL_EMAIL_DOMAIN: Final = "@example.invalid"
DEFAULT_MODES: Final[tuple[SearchMode, ...]] = ("vector", "keyword", "hybrid")
DEFAULT_THRESHOLDS: Final[tuple[float, ...]] = (0.0, 0.05, 0.10, 0.15, 0.20, 0.30, 0.40, 0.50, 0.60)
DUPLICATE_DECOY_LEVELS: Final[tuple[int, ...]] = (8, 40, 64)
DISTINCT_CONTROL_DECOYS: Final = 64
HNSW_INDEX_NAME: Final = "ix_document_chunks_embedding_hnsw"
_CONTROL_SEED: Final = 710_202_611
_CONTENT_TYPES: Final[dict[str, DocumentContentType]] = {
    ".md": "text/markdown",
    ".txt": "text/plain",
}
_SWEEP_MODES: Final[tuple[Literal["vector", "hybrid"], ...]] = ("vector", "hybrid")
_REQUIRED_DRIVER: Final = "postgresql+psycopg"
_FORBIDDEN_QUERY_OPTIONS: Final = frozenset(
    {"dbname", "database", "service", "servicefile", "conninfo", "options"}
)
_MAINTENANCE_KEEPALIVES: Final[dict[str, int]] = {
    "keepalives": 1,
    "keepalives_idle": 30,
    "keepalives_interval": 10,
    "keepalives_count": 5,
}
_MANIFOLD_PARENTS: Final = 3
_MANIFOLD_NOISE_NORM: Final = 0.15
_MANIFOLD_COORD_SIGMA: Final = _MANIFOLD_NOISE_NORM / math.sqrt(EMBEDDING_DIMENSIONS)
_RUN_PREFIX_SHIFT: Final = 32
_DOC_ORDER_SHIFT: Final = 16
_BASE_AMBIGUOUS_OPTIONS: Final = frozenset({"service", "servicefile", "conninfo", "options"})
_logger = logging.getLogger(__name__)


class EvaluationError(RuntimeError):
    """A corpus or database invariant prevented evaluation."""


def _query_database_names(url: URL) -> set[str]:
    names: set[str] = set()
    for key in ("dbname", "database"):
        raw = url.query.get(key)
        if isinstance(raw, str):
            names.add(raw)
        elif raw is not None:
            names.update(raw)
    return names


def resolve_eval_database_url(base_url: str, override_url: str | None = None) -> str:
    """Preserve connection options while keeping evaluation separate from the application DB."""
    try:
        base = make_url(base_url)
        target = (
            base.set(database=EVAL_DATABASE_NAME)
            if override_url is None
            else make_url(override_url)
        )
    except (ArgumentError, ValueError):
        raise ValueError("Invalid evaluation database URL.") from None
    base_databases = {name for name in (base.database, *_query_database_names(base)) if name}
    if (
        not base_databases
        or _BASE_AMBIGUOUS_OPTIONS.intersection(base.query)
        or target.database != EVAL_DATABASE_NAME
        or target.database in FORBIDDEN_EVAL_DATABASES
        or target.database in base_databases
        or target.drivername != _REQUIRED_DRIVER
        or _FORBIDDEN_QUERY_OPTIONS.intersection(target.query)
    ):
        raise ValueError("Evaluation requires a separate PostgreSQL database named study_eval.")
    return target.render_as_string(hide_password=False)


@contextmanager
def _locked_maintenance(target: URL) -> Iterator[Connection]:
    engine = create_engine(
        target.set(database=MAINTENANCE_DATABASE),
        isolation_level="AUTOCOMMIT",
        hide_parameters=True,
        connect_args=_MAINTENANCE_KEEPALIVES,
    )
    try:
        with engine.connect() as connection:
            params = {"key": EVAL_ADVISORY_LOCK_KEY}
            connection.execute(text("SELECT pg_advisory_lock(:key)"), params)
            try:
                yield connection
            finally:
                try:
                    connection.execute(text("SELECT pg_advisory_unlock(:key)"), params)
                except SQLAlchemyError:
                    # Disposing the maintenance engine below closes the session and frees the lock.
                    _logger.warning("evaluation_advisory_unlock_skipped")
    finally:
        engine.dispose()


def _migrate(url: str) -> None:
    # A programmatic config keeps the migration env from reinstalling the CLI's log handlers.
    config = Config()
    script_location = str(Path(__file__).resolve().parents[1] / "alembic").replace("%", "%%")
    config.set_main_option("script_location", script_location)
    config.set_main_option("sqlalchemy.url", url.replace("%", "%%"))
    logger = logging.getLogger("alembic")
    previous_level = logger.level
    logger.setLevel(logging.WARNING)
    try:
        command.upgrade(config, "head")
    finally:
        logger.setLevel(previous_level)


@contextmanager
def _managed_sessions(url: str) -> Iterator[sessionmaker[Session]]:
    target = make_url(url)
    with _locked_maintenance(target) as maintenance:
        exists = maintenance.scalar(
            text("SELECT 1 FROM pg_database WHERE datname = :name"), {"name": EVAL_DATABASE_NAME}
        )
        if not exists:
            maintenance.exec_driver_sql(f"CREATE DATABASE {EVAL_DATABASE_NAME}")
        engine = create_engine(target, hide_parameters=True)
        try:
            with engine.connect() as connection:
                if connection.scalar(text("SELECT current_database()")) != EVAL_DATABASE_NAME:
                    raise EvaluationError("The connection did not reach study_eval.")
            _migrate(url)
            factory = sessionmaker(bind=engine, expire_on_commit=False)
            with factory.begin() as session:
                session.execute(
                    delete(User).where(User.email.like(f"{EVAL_EMAIL_PREFIX}%{EVAL_EMAIL_DOMAIN}"))
                )
            yield factory
        finally:
            engine.dispose()


@dataclass(frozen=True, slots=True)
class _Corpus:
    workspace_id: UUID
    filenames: dict[UUID, str]
    chunks: dict[UUID, IngestedChunk]

    def passages(
        self, hits: Iterable[RetrievedChunk | CitationSnapshot | VectorCandidate]
    ) -> tuple[EvalPassage, ...]:
        return tuple(
            EvalPassage(
                document_id=hit.document_id,
                chunk_id=hit.chunk_id,
                original_filename=self.filenames[hit.document_id],
                chunk_index=self.chunks[hit.chunk_id].chunk_index,
            )
            for hit in hits
        )


@dataclass(frozen=True, slots=True)
class _Question:
    reference: EvalQuestion
    history: tuple[ChatHistoryTurn, ...]
    document_id: UUID | None
    relevant_ids: tuple[UUID, ...]


@contextmanager
def _run_user(factory: sessionmaker[Session]) -> Iterator[UUID]:
    owner_id = uuid4()
    with factory.begin() as session:
        session.add(
            User(
                id=owner_id,
                email=f"{EVAL_EMAIL_PREFIX}{owner_id}{EVAL_EMAIL_DOMAIN}",
                password_hash="!",  # noqa: S106 -- disabled account with an unusable hash
                display_name="Evaluation",
                is_active=False,
            )
        )
    body_failed = False
    try:
        yield owner_id
    except BaseException:
        body_failed = True
        raise
    finally:
        try:
            with factory.begin() as session:
                session.execute(delete(User).where(User.id == owner_id))
        except SQLAlchemyError:
            if not body_failed:
                raise
            _logger.warning("evaluation_user_cleanup_failed")


def _upload(
    session: Session,
    owner_id: UUID,
    workspace_id: UUID,
    paths: Mapping[str, Path],
    storage: FileStorage,
) -> list[UUID]:
    session.add(Workspace(id=workspace_id, owner_id=owner_id, name="Evaluation corpus"))
    session.flush()
    ids = []
    for name, path in paths.items():
        document_id = uuid5(workspace_id, name)
        key = storage.key_for(workspace_id, document_id, path.suffix)
        content_type = _CONTENT_TYPES.get(path.suffix.lower())
        if content_type is None:
            raise EvaluationError("The evaluation corpus requires .md or .txt files.")
        data = path.read_bytes()
        with storage.temp_file() as temp:
            temp.write_bytes(data)
            storage.commit_temp(temp, key)
        session.add(
            Document(
                id=document_id,
                workspace_id=workspace_id,
                original_filename=name,
                storage_key=key,
                content_type=content_type,
                sha256=sha256(data).hexdigest(),
                size_bytes=len(data),
                status="uploaded",
            )
        )
        ids.append(document_id)
    return ids


def _read_corpus(session: Session, workspace_id: UUID) -> _Corpus:
    rows = session.execute(
        select(
            DocumentChunk.id,
            Document.id,
            Document.original_filename,
            DocumentChunk.chunk_index,
            DocumentChunk.heading,
            DocumentChunk.content,
        )
        .join(Document, DocumentChunk.document_id == Document.id)
        .where(Document.workspace_id == workspace_id, Document.status == "ready")
        .order_by(Document.original_filename, DocumentChunk.chunk_index)
    )
    chunks = [IngestedChunk(*row) for row in rows]
    return _Corpus(
        workspace_id,
        {chunk.document_id: chunk.original_filename for chunk in chunks},
        {chunk.chunk_id: chunk for chunk in chunks},
    )


def _references(questions: Sequence[EvalQuestion], corpus: _Corpus) -> list[_Question]:
    docs = {name: doc_id for doc_id, name in corpus.filenames.items()}
    chunks = list(corpus.chunks.values())
    counts = Counter(chunk.original_filename for chunk in chunks)
    resolved = []
    for question in questions:
        name = question.relevant_document
        relevant = resolve_relevant_chunks(question, chunks) if name is not None else ()
        if name is not None and not relevant:
            raise EvaluationError(f"No relevant chunk for {question.id}.")
        if name is not None and len(relevant) == counts[name] > 1:
            raise EvaluationError(f"The reference for {question.id} matches its entire document.")
        history = tuple(ChatHistoryTurn(turn.role, turn.content) for turn in question.history)
        resolved.append(
            _Question(question, history, docs[name] if name is not None else None, relevant)
        )
    return resolved


def _rebuild_index(session: Session) -> None:
    session.execute(text(f"REINDEX INDEX {HNSW_INDEX_NAME}"))
    session.execute(text("ANALYZE documents"))
    session.execute(text("ANALYZE document_chunks"))


def _stabilize_chunk_ids(session: Session, owner_id: UUID, workspace_id: UUID) -> None:
    """Assign run-unique chunk UUIDs ordered by (filename, chunk_index) for deterministic ties."""
    rows = session.execute(
        select(DocumentChunk.id, Document.original_filename, DocumentChunk.chunk_index)
        .join(Document, DocumentChunk.document_id == Document.id)
        .where(Document.workspace_id == workspace_id, Document.status == "ready")
        .order_by(Document.original_filename, DocumentChunk.chunk_index)
    ).all()
    prefix = (owner_id.int >> _RUN_PREFIX_SHIFT) << _RUN_PREFIX_SHIFT
    doc_order: dict[str, int] = {}
    for old_id, filename, chunk_index in rows:
        doc_pos = doc_order.setdefault(filename, len(doc_order) + 1)
        new_id = UUID(int=prefix | (doc_pos << _DOC_ORDER_SHIFT) | chunk_index)
        session.execute(update(DocumentChunk).where(DocumentChunk.id == old_id).values(id=new_id))


def _ingest(  # noqa: PLR0913 -- the pipeline has separate analysis and embedding providers
    factory: sessionmaker[Session],
    owner_id: UUID,
    paths: Mapping[str, Path],
    *,
    settings: Settings,
    llm: LLMProvider,
    embedder: EmbeddingProvider,
) -> _Corpus:
    # Imported here so --help and invalid-settings CLI errors never trigger celery_app import.
    from app.documents.pipeline import run_pipeline  # noqa: PLC0415

    workspace_id = uuid5(owner_id, "corpus")
    with TemporaryDirectory() as directory:
        storage = FileStorage(Path(directory))
        with factory.begin() as session:
            ids = _upload(session, owner_id, workspace_id, paths, storage)
        for document_id in ids:
            outcome = run_pipeline(
                document_id,
                session_factory=factory,
                storage=storage,
                llm=llm,
                embedder=embedder,
                settings=settings,
                clock=lambda: datetime.now(UTC),
                final_attempt=True,
            )
            if outcome.kind != "ready":
                raise EvaluationError(
                    f"Corpus ingestion ended with {outcome.kind} ({outcome.code})."
                )
    with factory.begin() as session:
        _stabilize_chunk_ids(session, owner_id, workspace_id)
    with factory() as session:
        return _read_corpus(session, workspace_id)


def _score_turn(  # noqa: PLR0913 -- scores the unmodified production turn
    service: RAGService,
    session: Session,
    corpus: _Corpus,
    case: _Question,
    *,
    mode: SearchMode,
    top_k: int,
) -> QuestionEvalRecord:
    started = time.perf_counter()
    result = service.answer(
        corpus.workspace_id,
        case.reference.question,
        history=case.history,
        mode=mode,
        top_k=top_k,
        end_read_tx=session.rollback,
    )
    wall_ms = (time.perf_counter() - started) * MS_PER_SECOND
    context = build_context(result.retrieved_chunks)
    source_by_chunk = {source.chunk.chunk_id: source for source in context.sources}
    cited_texts = []
    for citation in result.citations:
        source = source_by_chunk.get(citation.chunk_id)
        if source is not None:
            heading = source.chunk.heading
            cited_texts.append(
                f"{heading}\n{source.prompt_content}" if heading else source.prompt_content
            )
        else:
            chunk = corpus.chunks[citation.chunk_id]
            cited_texts.append(
                f"{chunk.heading}\n{chunk.content}" if chunk.heading else chunk.content
            )
    return evaluate_turn(
        RawTurnOutcome(
            question=case.reference,
            mode=mode,
            retrieval_mode=result.retrieval_mode,
            relevant_document_id=case.document_id,
            relevant_chunk_ids=case.relevant_ids,
            retrieved=corpus.passages(result.retrieved_chunks),
            context_chunk_ids=tuple(source.chunk.chunk_id for source in context.sources),
            context_texts=tuple(source.prompt_content for source in context.sources),
            citations=corpus.passages(result.citations),
            cited_texts=tuple(cited_texts),
            answer=result.content,
            insufficient_context=result.insufficient_context,
            skipped_llm=result.skipped_llm,
            grounding_overridden=result.grounding_overridden,
            semantic_available=result.semantic_available,
            wall_ms=wall_ms,
            embedding_ms=result.embedding_ms,
            retrieval_ms=result.retrieval_ms,
            generation_ms=None if result.skipped_llm else result.generation_ms,
            prompt_tokens=result.prompt_tokens,
            completion_tokens=result.completion_tokens,
        ),
        top_k=top_k,
    )


@dataclass(frozen=True, slots=True)
class _SearchQuery:
    case: _Question
    keywords: str
    vector: list[float]


type _VectorCache = dict[tuple[str, str], list[float]]


def _search_queries(
    cases: Iterable[_Question], embedder: EmbeddingProvider, cache: _VectorCache | None
) -> list[_SearchQuery]:
    vectors = {} if cache is None else cache
    queries = []
    for case in cases:
        cleaned = " ".join(clean_text(clean_chat_text(case.reference.question)).split())
        query = build_chat_embedding_query(cleaned, history=case.history)
        key = (embedder.model_name, query)
        if key not in vectors:
            [vector] = embedder.embed([query])
            vectors[key] = vector
        keywords = build_chat_keyword_query(cleaned, history=case.history)
        queries.append(_SearchQuery(case, keywords, vectors[key]))
    return queries


def _similarities(
    session: Session, workspace_id: UUID, queries: Sequence[_SearchQuery], embedding_model: str
) -> SimilarityDistribution:
    best_relevant: list[float] = []
    top_unanswerable: list[float] = []
    for query in queries:
        cosine = 1.0 - DocumentChunk.embedding.cosine_distance(query.vector)
        statement = (
            select(func.max(cosine))
            .select_from(DocumentChunk)
            .join(Document)
            .where(
                DocumentChunk.workspace_id == workspace_id,
                Document.status == "ready",
                Document.embedding_model == embedding_model,
            )
        )
        if query.case.relevant_ids:
            statement = statement.where(DocumentChunk.id.in_(query.case.relevant_ids))
        best = session.scalar(statement)
        if best is not None:
            population = best_relevant if query.case.relevant_ids else top_unanswerable
            population.append(max(-1.0, min(1.0, float(best))))
    return compute_similarity_distribution(best_relevant, top_unanswerable)


def run_threshold_sweep(  # noqa: PLR0913 -- the two retrieval settings are independent
    factory: sessionmaker[Session],
    corpus: _Corpus,
    cases: Sequence[_Question],
    *,
    query_embedder: EmbeddingProvider,
    thresholds: Sequence[float] = DEFAULT_THRESHOLDS,
    top_k: int = CHAT_TOP_K,
    vector_cache: _VectorCache | None = None,
) -> ThresholdSweepReport:
    """Embed the queries before opening a read transaction, then vary only the retrieval floor."""
    queries = _search_queries(cases, query_embedder, vector_cache)
    embedding_model = query_embedder.model_name
    points = []
    with factory() as session:
        similarity = _similarities(session, corpus.workspace_id, queries, embedding_model)
        store = VectorStore(session)
        for threshold in thresholds:
            retriever = Retriever(store, min_similarity=threshold)
            for mode in _SWEEP_MODES:
                results = []
                for query in queries:
                    hits = retriever.retrieve(
                        corpus.workspace_id,
                        "" if mode == "vector" else query.keywords,
                        query.vector,
                        embedding_model=embedding_model,
                        mode=mode,
                        limit=top_k,
                    )
                    case = query.case
                    results.append(
                        (case.reference, case.document_id, case.relevant_ids, corpus.passages(hits))
                    )
                points.append(compute_threshold_point(threshold, mode, results, top_k=top_k))
    return ThresholdSweepReport(similarity=similarity, points=points)


class _ExplainAnalyze(Executable, ClauseElement):
    inherit_cache = False

    def __init__(self, statement: Select[UUID, UUID, float]) -> None:
        self.statement = statement


@compiles(_ExplainAnalyze)
def _compile_explain(element: _ExplainAnalyze, compiler: SQLCompiler, **kwargs: object) -> str:
    return "EXPLAIN (ANALYZE, FORMAT JSON) " + compiler.process(element.statement, **kwargs)


def _uses_hnsw(node: Mapping[str, object]) -> bool:
    if node.get("Index Name") == HNSW_INDEX_NAME:
        return True
    children = node.get("Plans", [])
    return isinstance(children, list) and any(_uses_hnsw(child) for child in children)


type _Arm = Literal["exact", "hnsw_no_iterative", "hnsw_iterative"]


@dataclass(frozen=True, slots=True)
class _ArmResults:
    verified: bool
    candidates: list[list[VectorCandidate]]


def _read_arm(  # noqa: PLR0913 -- explicit probe arm inputs
    factory: sessionmaker[Session],
    workspace_id: UUID,
    queries: Sequence[_SearchQuery],
    embedding_model: str,
    arm: _Arm,
    *,
    limit: int,
) -> _ArmResults:
    verified = True
    candidates = []
    # Closing this read transaction rolls back SET LOCAL even inside a test savepoint.
    with factory() as session:
        session.execute(text("SET LOCAL plan_cache_mode = force_custom_plan"))
        session.execute(text("SET LOCAL enable_bitmapscan = off"))
        # Disabled plan nodes have a high cost that would trigger JIT on these small probes.
        session.execute(text("SET LOCAL jit = off"))
        if arm == "exact":
            session.execute(text("SET LOCAL enable_indexscan = off"))
        else:
            session.execute(text("SET LOCAL enable_seqscan = off"))
            session.execute(text("SET LOCAL enable_sort = off"))
        if arm == "hnsw_no_iterative":
            session.execute(text("SET LOCAL hnsw.iterative_scan = off"))
        store = VectorStore(session)
        for query in queries:
            statement = nearest_statement(
                workspace_id,
                query.vector,
                embedding_model=embedding_model,
                limit=limit,
            )
            if arm == "hnsw_iterative":
                # nearest sets relaxed_order in this transaction, including for the EXPLAIN below.
                found = store.nearest(
                    workspace_id,
                    query.vector,
                    embedding_model=embedding_model,
                    limit=limit,
                )
            else:
                found = [
                    VectorCandidate(row.id, row.document_id, row.distance)
                    for row in session.execute(statement)
                ]
            plan: Mapping[str, object] = session.execute(_ExplainAnalyze(statement)).scalar_one()[
                0
            ]["Plan"]
            if _uses_hnsw(plan) != (arm != "exact"):
                verified = False
            if arm != "exact":
                expected_scan = ITERATIVE_SCAN_MODE if arm == "hnsw_iterative" else "off"
                actual_scan = session.scalar(text("SELECT current_setting('hnsw.iterative_scan')"))
                if actual_scan != expected_scan:
                    verified = False
            candidates.append(found)
    return _ArmResults(verified=bool(queries) and verified, candidates=candidates)


def _mean_rate(samples: Sequence[float]) -> MetricValue:
    return MetricValue(value=fmean(samples) if samples else None, sample_count=len(samples))


def _score_arm(
    exact: _ArmResults,
    arm: _ArmResults,
    queries: Sequence[_SearchQuery],
    corpus: _Corpus,
    top_k: int,
) -> HnswArmMetrics:
    overlaps = []
    recalls = []
    doc_hits = []
    missing_rows = 0
    for query, reference, candidates in zip(queries, exact.candidates, arm.candidates, strict=True):
        overlap, missing = compute_tie_aware_overlap(
            [(c.chunk_id, c.distance) for c in reference],
            [(c.chunk_id, c.distance) for c in candidates],
            k=top_k,
        )
        rank = rank_passages(
            query.case.document_id,
            query.case.relevant_ids,
            corpus.passages(candidates[:top_k]),
            top_k=top_k,
        )
        overlaps.append(overlap)
        missing_rows += missing
        recalls.append(rank.hits / rank.relevant_count)
        doc_hits.append(rank.document_rank is not None)
    return HnswArmMetrics(
        plan_verified=arm.verified,
        exact_topk_overlap=_mean_rate(overlaps),
        missing_rows=missing_rows,
        passage_recall=_mean_rate(recalls),
        doc_hit_rate=_mean_rate(doc_hits),
    )


def _manifold_vector(rng: random.Random, corpus_vectors: Sequence[Sequence[float]]) -> list[float]:
    """Mix corpus embeddings with norm-bounded noise so controls stay near the embedding cone."""
    sample_size = min(_MANIFOLD_PARENTS, len(corpus_vectors))
    parents = rng.sample(corpus_vectors, sample_size)
    weights = [rng.uniform(0.2, 1.0) for _ in range(sample_size)]
    mixture = [
        math.fsum(weight * parent[dim] for weight, parent in zip(weights, parents, strict=True))
        for dim in range(EMBEDDING_DIMENSIONS)
    ]
    mix_norm = math.hypot(*mixture)
    if mix_norm > 0.0:
        mixture = [value / mix_norm for value in mixture]
    values = [value + rng.gauss(0.0, _MANIFOLD_COORD_SIGMA) for value in mixture]
    norm = math.hypot(*values)
    if norm == 0.0:
        return [1.0 if dim == 0 else 0.0 for dim in range(EMBEDDING_DIMENSIONS)]
    return [value / norm for value in values]


def _clone_documents(
    session: Session, workspace_id: UUID, documents: Sequence[Document]
) -> dict[UUID, UUID]:
    ids = {doc.id: uuid5(workspace_id, doc.original_filename) for doc in documents}
    session.execute(
        insert(Document),
        [
            {
                "id": ids[doc.id],
                "workspace_id": workspace_id,
                "original_filename": doc.original_filename,
                "storage_key": FileStorage.key_for(
                    workspace_id, ids[doc.id], Path(doc.original_filename).suffix
                ),
                "sha256": doc.sha256,
                "size_bytes": doc.size_bytes,
                "content_type": doc.content_type,
                "status": doc.status,
                "attempts": doc.attempts,
                "title": doc.title,
                "summary": doc.summary,
                "topics": doc.topics,
                "difficulty": doc.difficulty,
                "page_count": doc.page_count,
                "word_count": doc.word_count,
                "chunk_count": doc.chunk_count,
                "estimated_study_minutes": doc.estimated_study_minutes,
                "processing_ms": doc.processing_ms,
                "analysis_model": doc.analysis_model,
                "embedding_model": doc.embedding_model,
                "processing_started_at": doc.processing_started_at,
                "processed_at": doc.processed_at,
            }
            for doc in documents
        ],
    )
    return ids


def _add_decoys(
    session: Session,
    owner_id: UUID,
    corpus_id: UUID,
    decoy_ids: Sequence[UUID],
    rng: random.Random | None,
) -> None:
    docs = session.scalars(
        select(Document)
        .where(Document.workspace_id == corpus_id, Document.status == "ready")
        .order_by(Document.original_filename)
    ).all()
    chunks = session.scalars(
        select(DocumentChunk)
        .join(Document)
        .where(DocumentChunk.workspace_id == corpus_id, Document.status == "ready")
        .order_by(Document.original_filename, DocumentChunk.chunk_index)
    ).all()
    corpus_vectors: list[list[float]] = [
        [float(v) for v in chunk.embedding] for chunk in chunks if chunk.embedding is not None
    ]
    for decoy_id in decoy_ids:
        session.execute(
            insert(Workspace).values(id=decoy_id, owner_id=owner_id, name="Evaluation decoy")
        )
        ids = _clone_documents(session, decoy_id, docs)
        session.execute(
            insert(DocumentChunk),
            [
                {
                    "id": uuid5(ids[chunk.document_id], str(chunk.chunk_index)),
                    "workspace_id": decoy_id,
                    "document_id": ids[chunk.document_id],
                    "chunk_index": chunk.chunk_index,
                    "heading": chunk.heading,
                    "content": chunk.content,
                    "page_start": chunk.page_start,
                    "page_end": chunk.page_end,
                    "char_count": chunk.char_count,
                    "embedding": (
                        chunk.embedding if rng is None else _manifold_vector(rng, corpus_vectors)
                    ),
                }
                for chunk in chunks
            ],
        )


def run_hnsw_duplicate_probe(  # noqa: PLR0913 -- the ladder and control are independently sized
    factory: sessionmaker[Session],
    corpus: _Corpus,
    cases: Sequence[_Question],
    *,
    owner_id: UUID,
    query_embedder: EmbeddingProvider,
    top_k: int = CHAT_TOP_K,
    decoy_levels: Sequence[int] = DUPLICATE_DECOY_LEVELS,
    distinct_control_decoys: int = DISTINCT_CONTROL_DECOYS,
    vector_cache: _VectorCache | None = None,
) -> HnswDuplicateReport:
    """Compare exact and approximate searches at each cross-workspace vector population."""
    answerable = _search_queries(
        (case for case in cases if case.relevant_ids), query_embedder, vector_cache
    )

    probe_limit = max(CANDIDATES_PER_LIST, top_k)

    def read(arm: _Arm) -> _ArmResults:
        return _read_arm(
            factory,
            corpus.workspace_id,
            answerable,
            query_embedder.model_name,
            arm,
            limit=probe_limit,
        )

    def measure(levels: Sequence[int], rng: random.Random | None) -> list[HnswLevelReport]:
        kind = "duplicate" if rng is None else "distinct"
        decoys: list[UUID] = []
        reports = []
        body_failed = False
        try:
            for level in levels:
                if level <= len(decoys):
                    raise ValueError("Decoy levels must be positive and strictly increasing.")
                new_ids = [
                    uuid5(corpus.workspace_id, f"{kind}-{i}") for i in range(len(decoys), level)
                ]
                with factory.begin() as session:
                    _add_decoys(session, owner_id, corpus.workspace_id, new_ids, rng)
                    _rebuild_index(session)
                decoys.extend(new_ids)
                exact = read("exact")
                reports.append(
                    HnswLevelReport(
                        decoy_workspaces=level,
                        exact=_score_arm(exact, exact, answerable, corpus, top_k),
                        hnsw_no_iterative=_score_arm(
                            exact, read("hnsw_no_iterative"), answerable, corpus, top_k
                        ),
                        hnsw_iterative=_score_arm(
                            exact, read("hnsw_iterative"), answerable, corpus, top_k
                        ),
                    )
                )
        except BaseException:
            body_failed = True
            raise
        finally:
            if decoys:
                try:
                    with factory.begin() as session:
                        session.execute(
                            delete(Workspace).where(
                                Workspace.owner_id == owner_id, Workspace.id.in_(decoys)
                            )
                        )
                except SQLAlchemyError:
                    if not body_failed:
                        raise
                    _logger.warning("evaluation_decoy_cleanup_failed")
        return reports

    levels = measure(decoy_levels, None)
    rng = random.Random(_CONTROL_SEED)  # noqa: S311 -- reproducible control vectors
    [control] = measure((distinct_control_decoys,), rng)
    return HnswDuplicateReport(levels=levels, distinct_vector_control=control)


def run_evaluation(  # noqa: PLR0913 -- independent providers, diagnostics and test database
    settings: Settings,
    *,
    llm: LLMProvider,
    embedder: EmbeddingProvider,
    chat_llm: LLMProvider,
    query_embedder: EmbeddingProvider,
    live: bool = False,
    dataset_dir: Path = DEFAULT_DATASET_DIR,
    modes: Sequence[SearchMode] = DEFAULT_MODES,
    top_k: int = CHAT_TOP_K,
    thresholds: Sequence[float] = DEFAULT_THRESHOLDS,
    decoy_levels: Sequence[int] = DUPLICATE_DECOY_LEVELS,
    distinct_control_decoys: int = DISTINCT_CONTROL_DECOYS,
    skip_sweep: bool = False,
    skip_duplicate_probe: bool = False,
    database_url: str | None = None,
    session_factory: sessionmaker[Session] | None = None,
) -> EvaluationReport:
    """Ingest, score and remove one run's corpus. An injected factory owns its database setup."""
    modes = tuple(dict.fromkeys(modes))
    if not modes or top_k < 1:
        raise ValueError("Evaluation needs at least one mode and a positive top_k.")
    if embedder.model_name != query_embedder.model_name:
        raise ValueError("Ingestion embedder and query embedder must use the same model_name.")
    dataset, paths, fingerprint = load_dataset(dataset_dir)
    if not paths:
        raise EvaluationError("The evaluation corpus directory contains no files.")
    sessions = (
        _managed_sessions(resolve_eval_database_url(settings.database_url, database_url))
        if session_factory is None
        else nullcontext(session_factory)
    )
    with sessions as factory, _run_user(factory) as owner_id:
        corpus = _ingest(factory, owner_id, paths, settings=settings, llm=llm, embedder=embedder)
        cases = _references(dataset.questions, corpus)
        records = []
        metrics = {}
        with factory() as session:
            _rebuild_index(session)
            session.commit()
            store = VectorStore(session)
            service = RAGService(
                store=store,
                embedder=query_embedder,
                llm=chat_llm,
                embedding_model=query_embedder.model_name,
                min_similarity=settings.search_min_similarity,
                turn_timeout_seconds=settings.chat_embedding_timeout_seconds
                + settings.chat_llm_timeout_seconds,
            )
            warmup = cases[0]
            if live:
                store.scope(corpus.workspace_id, embedding_model=query_embedder.model_name)
                session.rollback()
            else:
                service.answer(
                    corpus.workspace_id,
                    warmup.reference.question,
                    history=warmup.history,
                    mode=modes[0],
                    top_k=top_k,
                    end_read_tx=session.rollback,
                )
            for mode in modes:
                turns = [
                    _score_turn(service, session, corpus, case, mode=mode, top_k=top_k)
                    for case in cases
                ]
                metrics[mode] = aggregate_mode_metrics(turns, top_k=top_k)
                records.extend(turns)
        vector_cache: _VectorCache = {}
        sweep = None
        if not skip_sweep:
            sweep = run_threshold_sweep(
                factory,
                corpus,
                cases,
                query_embedder=query_embedder,
                top_k=top_k,
                thresholds=thresholds,
                vector_cache=vector_cache,
            )
        probe = None
        if not skip_duplicate_probe:
            probe = run_hnsw_duplicate_probe(
                factory,
                corpus,
                cases,
                owner_id=owner_id,
                query_embedder=query_embedder,
                top_k=top_k,
                decoy_levels=decoy_levels,
                distinct_control_decoys=distinct_control_decoys,
                vector_cache=vector_cache,
            )
        return EvaluationReport(
            provenance=EvalProvenance(
                dataset_version=dataset.version,
                dataset_sha256=fingerprint,
                metric_version=METRIC_VERSION,
                live=live,
                llm_model=chat_llm.model_name,
                embedding_model=query_embedder.model_name,
                question_count=len(cases),
                document_count=len(corpus.filenames),
                chunk_count=len(corpus.chunks),
                chunk_size_chars=settings.chunk_size_chars,
                chunk_overlap_chars=settings.chunk_overlap_chars,
                candidates_per_list=CANDIDATES_PER_LIST,
                rrf_k=RRF_K,
                top_k=top_k,
                min_similarity=settings.search_min_similarity,
            ),
            modes=metrics,
            records=records,
            threshold_sweep=sweep,
            hnsw_duplicate_probe=probe,
        )
