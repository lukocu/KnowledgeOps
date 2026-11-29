"""Wymyślone zapisy przebiegów ewaluacji audytu do testów decyzji i raportu."""

from app.auditing.schemas import ClaimVerdict, NoteVerdict
from app.auditing.store import NewAuditClaim
from app.evals.audit_dataset import (
    AuditDatasetFile,
    AuditEvalItem,
    AuditExpectedClaim,
    LoadedAuditDataset,
    audit_dataset_sha256,
)
from app.evals.audit_metrics import AuditCaseExecution, evaluate_audit_run
from app.evals.audit_runner import (
    AuditCaseRecord,
    AuditRunArtifact,
    AuditRunConfig,
    AuditScope,
    InvalidReason,
)
from app.evals.dataset import Split
from app.retrieval import DEFAULT_RETRIEVAL_PARAMS

# Teksty, których nie wolno znaleźć w raporcie.
FIRST = "Replace the secretive bulb."
SECOND = "Paint the secretive lamp green."
NOTE = f"{FIRST} {SECOND}"
CASE_DESCRIPTION = "The secretive lamp does not turn on."
ERROR_TEXT = "RuntimeError: secretive upstream passage"


def dataset(split: Split = "dev", *item_ids: str) -> LoadedAuditDataset:
    loaded = AuditDatasetFile(
        split=split,
        snapshot_id="techqa@rev",
        label_origin="secretive free text",
        approved_at="2026-11-28",
        items=[
            AuditEvalItem(
                id=item_id,
                source_question_id=f"Q-{item_id}",
                doc_ids=["doc-a"],
                case_description=CASE_DESCRIPTION,
                resolution_note=NOTE,
                expected_note_verdict="partial",
                claims=[
                    AuditExpectedClaim(
                        id=f"{item_id}-1",
                        excerpt=FIRST,
                        expected_verdict="supported",
                    ),
                    AuditExpectedClaim(
                        id=f"{item_id}-2",
                        excerpt=SECOND,
                        expected_verdict="insufficient",
                    ),
                ],
            )
            for item_id in item_ids or ("C1", "C2")
        ],
    )
    return LoadedAuditDataset(
        dataset=loaded, dataset_sha256=audit_dataset_sha256(loaded)
    )


def config() -> AuditRunConfig:
    return AuditRunConfig(
        snapshot_id="techqa@rev",
        chunk_set_id="techqa@rev/sections-v1",
        chunk_set_state_sha256="b" * 64,
        chat_model="fake-model",
        chat_reasoning_effort="low",
        chat_provider_host="llm.example.test",
        audit_prompt_versions={"extract": "extract@v1"},
        retrieval_method="bm25",
        retrieval_params=DEFAULT_RETRIEVAL_PARAMS,
        embedding_config=None,
        audit_k=8,
        audit_max_claims=12,
        audit_claim_concurrency=1,
        chat_timeout_s=2.0,
        audit_deadline_s=10.0,
        embedding_timeout_s=1.0,
        scoring_rules_version="audit-scoring@v1",
    )


def _claim(
    index: int, excerpt: str, verdict: ClaimVerdict, error: str | None = None
) -> NewAuditClaim:
    start = NOTE.index(excerpt)
    return NewAuditClaim(
        claim_index=index,
        claim_label=excerpt,
        claim_text=excerpt,
        source_excerpt=excerpt,
        source_start=start,
        source_end=start + len(excerpt),
        search_query=excerpt,
        verdict=verdict,
        rationale=excerpt,
        error=error,
    )


def _execution(item_id: str, second: ClaimVerdict, failed: bool) -> AuditCaseExecution:
    if failed:
        return AuditCaseExecution(item_id=item_id, latency_ms=900.0, error=ERROR_TEXT)
    note: NoteVerdict = "contradiction" if second == "contradicted" else "partial"
    return AuditCaseExecution(
        item_id=item_id,
        latency_ms=100.0,
        note_verdict=note,
        claims=[_claim(0, FIRST, "supported"), _claim(1, SECOND, second)],
    )


def artifact(
    run_name: str,
    *,
    split: Split = "dev",
    scope: AuditScope = "assigned-docs",
    loaded: LoadedAuditDataset | None = None,
    wrong: tuple[str, ...] = (),
    failed: tuple[str, ...] = (),
    invalid_reasons: tuple[InvalidReason, ...] = (),
    started_at: str = "2026-11-29T10:00:00+00:00",
) -> AuditRunArtifact:
    """`wrong`: druga teza jako sprzeczność; `failed`: nieudany cały audyt."""
    active = loaded or dataset(split)
    items = active.dataset.items
    executions = [
        _execution(
            item.id,
            "contradicted" if item.id in wrong else "insufficient",
            item.id in failed,
        )
        for item in items
    ]
    run_config = config()
    return AuditRunArtifact(
        run_name=run_name,
        split=split,
        scope=scope,
        limit=None,
        config=run_config,
        config_sha256=run_config.config_sha256(),
        dataset_sha256=active.dataset_sha256,
        dataset_label_origin=active.dataset.label_origin,
        dataset_items_total=len(items),
        selected_item_ids=[item.id for item in items],
        started_at=started_at,
        finished_at=started_at,
        git_commit=None,
        cases=[
            AuditCaseRecord(
                execution=execution,
                doc_ids=["doc-a"],
                search_doc_ids=None,
                case_context=None,
                retrieval=None,
                retrieval_calls=[],
                trace_id=None,
            )
            for execution in executions
        ],
        evaluation=evaluate_audit_run(items, executions),
        fallback_count=0,
        valid=not invalid_reasons,
        invalid_reasons=list(invalid_reasons),
    )
