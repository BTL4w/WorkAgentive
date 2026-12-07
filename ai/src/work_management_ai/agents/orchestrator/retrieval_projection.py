"""Project a verified Retrieve result into the public source card."""

from uuid import UUID

from work_management_ai.agents.retrieve.contracts import RetrieveOutput
from work_management_ai.runtime.contracts import (
    ResponseBlock,
    RetrievalAnswerResponseBlock,
    TextResponseBlock,
)


def project_retrieve_result(
    result: RetrieveOutput, *, context_run_id: UUID
) -> tuple[ResponseBlock, ...]:
    if result.question:
        return (TextResponseBlock(text=result.question),)
    return (project_retrieval_answer(result, context_run_id=context_run_id),)


def project_retrieval_answer(
    result: RetrieveOutput, *, context_run_id: UUID
) -> RetrievalAnswerResponseBlock:
    return RetrievalAnswerResponseBlock.model_validate(
        dict(
            context_run_id=context_run_id,
            outcome=result.outcome.value,
            claims=[
                dict(text=claim.text, evidence_ids=claim.evidence_ids)
                for claim in result.summary.claims
            ]
            if result.summary
            else [],
            sources=[
                {
                    key: getattr(source, key)
                    for key in (
                        "evidence_id",
                        "title",
                        "canonical_url",
                        "method",
                        "excerpt",
                        "published_at",
                        "source_fetched_at",
                    )
                }
                for source in result.evidence
            ],
            limitations=tuple(
                item
                for item in dict.fromkeys(
                    (*result.limitations, *(result.summary.limitations if result.summary else ()))
                )
                if item != "MODEL_USAGE_UNAVAILABLE"
            )[:16],
            observed_at=result.observed_at,
        )
    )
