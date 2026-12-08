import pytest

from work_management_ai.runtime.specialist_retrieval import (
    specialist_evidence_budget,
    specialist_evidence_input,
    specialist_loop_limits,
    validate_specialist_evidence_input,
)


def test_specialist_retrieval_uses_one_verbatim_topic_and_an_evidence_only_budget() -> None:
    text = "Lập kế hoạch triển khai. Hãy tra cứu hướng dẫn công khai ISO 9001."
    value = specialist_evidence_input("hướng dẫn công khai ISO 9001", "vi")
    validate_specialist_evidence_input(value, text)

    assert value.search_queries == ("hướng dẫn công khai ISO 9001",)
    assert value.answer_mode == "EVIDENCE_ONLY"
    assert value.limits.max_provider_requests == 1
    assert specialist_evidence_budget().max_model_attempts == 0
    assert specialist_evidence_budget().max_tool_calls == 2

    with pytest.raises(ValueError, match="PUBLIC_QUERY_PROVENANCE_REQUIRED"):
        validate_specialist_evidence_input(value, "Lập kế hoạch triển khai.")
    with pytest.raises(ValueError, match="PUBLIC_QUERY_PROVENANCE_REQUIRED"):
        validate_specialist_evidence_input(
            value.model_copy(update={"read_source_pages": True}), text
        )


def test_specialist_tool_loop_leaves_room_for_refinement_and_a_page_read() -> None:
    limits = specialist_loop_limits()
    assert limits.max_queries == 2
    assert limits.max_page_reads == 1
    assert limits.max_model_attempts == 3
    assert limits.max_tool_calls == 4  # Two searches, one page and source revalidation.
