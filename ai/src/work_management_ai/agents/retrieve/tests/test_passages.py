"""Passage selection keeps source coordinates for citation verification."""

import json
from itertools import pairwise

import pytest

from work_management_ai.agents.retrieve.passages import select_page_passages


def test_relevant_passage_can_be_beyond_navigation() -> None:
    intro = "Home | Documentation | Products | Contact\n" * 25
    correct = "Existing credentials remain valid until the API retirement in June 2027."
    text = intro + "\n" + correct + "\n"

    (passage,) = select_page_passages(text, "API retirement credentials", max_passages=1)

    assert correct in passage.text
    assert passage.start > 200
    assert text[passage.start : passage.end] == passage.text


def test_search_normalizes_unicode_without_changing_quote_offsets() -> None:
    intro = "🧭 Bảng điều hướng\n" * 60
    # The source uses decomposed diacritics and full-width digits.
    correct = "Thời hạn chuyển đổi là tháng \uff16 năm \uff12\uff10\uff12\uff17."
    text = intro + "\n" + correct

    (passage,) = select_page_passages(text, "THỜI HẠN CHUYỂN ĐỔI 2027", max_passages=1)

    assert correct in passage.text
    assert text[passage.start : passage.end] == passage.text


def test_no_match_starts_at_first_substantive_line() -> None:
    intro = "Home\nProducts\nContact\nSkip to content\n"
    article = (
        "The migration will keep both service endpoints available for six months. "
        "Applications can migrate individually."
    )
    text = intro + "\n" + article + "\n"

    (passage,) = select_page_passages(text, "hạn chuyển đổi")

    assert passage.start == len(intro) + 1
    assert passage.text == article


def test_rank_distinguishes_relevance_from_source_order() -> None:
    filler = "More information about the catalog and the regional offices. " * 30
    text = (
        "Retirement applies to both account tiers.\n"
        + filler
        + "\nExisting credentials remain valid until the API retirement on 30 June 2027."
    )

    early, late = select_page_passages(text, "retirement API credentials", max_passages=2)

    assert "both account tiers" in early.text
    assert "30 June 2027" in late.text
    assert (early.rank, late.rank) == (2, 1)


def test_ranked_passages_have_stable_order_and_nonoverlapping_offsets() -> None:
    filler = "More information about the catalog and the regional offices. " * 30
    relevant = (
        "Retirement applies to both account tiers.",
        "Retirement begins in July.",
        "Retirement requires customers to renew keys.",
    )
    text = filler.join(relevant)

    passages = select_page_passages(text, "retirement", max_passages=3, max_chars=400)

    assert passages == select_page_passages(text, "retirement", max_passages=3, max_chars=400)
    assert len(passages) == 3
    for passage, expected in zip(passages, relevant, strict=True):
        assert expected in passage.text
        assert text[passage.start : passage.end] == passage.text
        assert passage.end - passage.start <= 400
    assert all(left.end <= right.start for left, right in pairwise(passages))


@pytest.mark.parametrize(("text", "limit"), [("", 3), ("\t \n", 3), ("Article", 0)])
def test_empty_passage_selection(text: str, limit: int) -> None:
    assert select_page_passages(text, "article", max_passages=limit) == ()


def test_passage_byte_bound_accounts_for_unicode_and_json_escaping() -> None:
    text = ('Triển khai "giai đoạn mới" 📅.\n' * 100).strip()
    passages = select_page_passages(text, "triển khai", max_chars=1000, max_text_bytes=1250)
    assert passages
    for passage in passages:
        assert text[passage.start : passage.end] == passage.text
        assert len(json.dumps(passage.text, ensure_ascii=False).encode()) <= 1250
