from typing import Any

import pytest


def intent(query: str = "public planning") -> dict[str, Any]:
    return {
        "search_queries": [query],
        "message_spans": [{"start": 22, "end": 22 + len(query), "text": query}],
        "requirements": [{"requirement_id": "topic", "description": query}],
        "source_mode": "WEB",
        "answer_mode": "SUMMARY",
    }


def test_structured_public_query_accepts_normalized_search_and_filters():
    from app.modules.retrieval.application.query_policy import validate_public_query

    value = intent()
    value.pop("message_spans")
    value["filters"] = {"published_after": "2026-01-01T00:00:00Z"}
    requests = validate_public_query(
        value, "Could you find public-planning guidance published this year?", ()
    )
    assert requests[0].query == "public planning"
    assert requests[0].validated_filters.published_after is not None


@pytest.mark.parametrize(
    "query,protected",
    [
        ("Project Orion", ("Project Orion",)),
        ("sk-proj-verysecret12345678", ()),
        ("boss@example.com", ()),
    ],
)
def test_technical_secret_pii_or_protected_work_value_is_refused(
    query: str, protected: tuple[str, ...]
):
    from app.modules.retrieval.application.query_policy import validate_public_query

    with pytest.raises(ValueError):
        validate_public_query(intent(query), "Could you look up " + query, protected)


def test_documents_intent_never_authorizes_web_egress():
    from app.modules.retrieval.application.query_policy import validate_public_query

    with pytest.raises(ValueError, match="PUBLIC_QUERY_PROVENANCE_REQUIRED"):
        validate_public_query(
            {**intent(), "source_mode": "DOCUMENTS"}, "Check our own documents", ()
        )
