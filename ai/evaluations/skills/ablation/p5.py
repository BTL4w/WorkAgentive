"""Require one explicit choice for each observed link, including shared successors."""

from typing import Any

from pydantic import BaseModel, ConfigDict, Field, StrictBool, create_model

from work_management_ai.model_gateway.tool_contracts import ToolModelRequest
from work_management_ai.runtime.contracts import AgentResult

from .orchid import OrchidReads
from .p4 import InvestigationAnswer, Selection, Sources, synthesis_request


class LinkReview(InvestigationAnswer):
    links: BaseModel

    def selection(self) -> Selection:
        return Selection(
            **self.model_dump(exclude={"links"}),
            links=tuple(k for k, selected in self.links.model_dump().items() if selected is True),
        )


def review_request(
    question: str, result: AgentResult, reads: OrchidReads
) -> tuple[ToolModelRequest[LinkReview], Sources]:
    request, sources = synthesis_request(question, result, reads, group_links=True)
    # Keys are local labels from the scoped join. No titles, source text or answer key.
    fields: dict[str, Any] = {label: (StrictBool, ...) for label in sources.links}
    decisions = create_model(
        "LinkDecisions",
        __config__=ConfigDict(extra="forbid", frozen=True),
        **fields,
    )
    schema = create_model(
        "ReviewedSelection",
        __base__=LinkReview,
        links=(
            decisions,
            Field(
                description=(
                    "For each S label, true if the edge supports an affected path, false otherwise."
                )
            ),
        ),
    )
    return ToolModelRequest[LinkReview](
        invocation_key="p5.vi.review",
        items=request.items,
        tools=(),
        response_schema=schema,
        max_output_tokens=request.max_output_tokens,
        timeout_seconds=request.timeout_seconds,
    ), sources
