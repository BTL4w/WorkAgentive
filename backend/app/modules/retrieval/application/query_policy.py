"""Validate typed public egress requests against application data and URL policy."""

import re
import unicodedata
from typing import Any

from app.modules.retrieval.domain.models import (
    PublicSearchRequest,
    RetrievalPolicyError,
    ValidatedSourceFilters,
)
from work_management_ai.agents.orchestrator.contracts import PublicSearchIntent
from work_management_ai.agents.retrieve.contracts import SourceFilters


def _normalized(value: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", value).casefold().split())


def ensure_public_values(values: tuple[str, ...], protected_terms: tuple[str, ...]) -> None:
    protected = tuple(value for term in protected_terms if (value := _normalized(term)))
    normalized = tuple(_normalized(value) for value in values)
    if any(
        re.search(rf"(?<!\w){re.escape(term)}(?!\w)", value)
        for value in normalized
        for term in protected
    ):
        raise RetrievalPolicyError("PUBLIC_QUERY_PROTECTED_VALUE")


def validate_search_requests(
    queries: tuple[str, ...], filters: SourceFilters, protected_terms: tuple[str, ...]
) -> tuple[PublicSearchRequest, ...]:
    if not 1 <= len(queries) <= 2:
        raise RetrievalPolicyError("PUBLIC_QUERY_PROVENANCE_REQUIRED")
    domains = filters.include_domains + filters.exclude_domains
    ensure_public_values(queries + domains, protected_terms)
    try:
        validated = ValidatedSourceFilters(
            filters.include_domains,
            filters.exclude_domains,
            filters.published_after,
            filters.published_before,
        )
        ensure_public_values(validated.include_domains + validated.exclude_domains, protected_terms)
        return tuple(PublicSearchRequest(query, validated) for query in queries)
    except ValueError:
        raise RetrievalPolicyError("PUBLIC_QUERY_PROTECTED_VALUE") from None


def validate_public_query(
    intent: dict[str, Any], current_message: str, protected_terms: tuple[str, ...]
) -> tuple[PublicSearchRequest, ...]:
    try:
        value = PublicSearchIntent.model_validate(intent)
    except ValueError:
        raise RetrievalPolicyError("PUBLIC_QUERY_PROVENANCE_REQUIRED") from None
    if not current_message.strip() or value.source_mode not in {"WEB", "AUTO"}:
        raise RetrievalPolicyError("PUBLIC_QUERY_PROVENANCE_REQUIRED")
    return validate_search_requests(value.search_queries, value.filters, protected_terms)
