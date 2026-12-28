"""Per-task risk evidence and section selection in the opt-in Work review."""

import json
from typing import Any
from uuid import uuid4

import pytest
from fixtures.checkout_history import NOW
from fixtures.checkout_t9 import run_checkout

from work_management_ai.agents.orchestrator.prompts.conversation_v1 import SCORE_PROMPT_VERSION
from work_management_ai.agents.orchestrator.tool_loop_contracts import ModelFinalResponse
from work_management_ai.agents.orchestrator.work_review import WorkReview, WorkScoreReview
from work_management_ai.agents.orchestrator.work_scores import score_table
from work_management_ai.runtime.contracts import ContextReference, TextResponseBlock


@pytest.mark.asyncio
@pytest.mark.parametrize("replace", [True, False])
async def test_review_can_replace_nine_repeated_errors_or_leave_other_answers_alone(
    replace: bool,
) -> None:
    draft = "Phân công\n\n" + ("Chưa có đánh giá\n" * 9 if replace else "") + "\nKế hoạch"
    section = {"first_line": 3, "last_line": 11} if replace else None
    _, gateway, _, result, usage = await run_checkout(
        1,
        SCORE_PROMPT_VERSION,
        finals=({"final": draft}, {"final": {"score_section": section, "corrections": []}}),
    )
    check = gateway.step_requests[-1]
    assert check.response_schema is WorkScoreReview and not check.tools
    assert isinstance(check.items[-1].content, str)
    payload = json.loads(check.items[-1].content)
    table = payload["verified_table"]
    assert table.count("Chưa kiểm tra") == 10
    assert usage.root_model_requests == 4
    expected = f"Phân công\n\n{table}\n\nKế hoạch" if replace else draft
    assert result.output.blocks == (TextResponseBlock(text=expected),)


def _sample() -> tuple[dict[str, Any], tuple[ContextReference, ...]]:
    org = uuid4()
    project = str(uuid4())
    rows: list[dict[str, Any]] = []
    evidence: list[ContextReference] = []
    for i in range(3):
        task_id = uuid4()
        for kind in ["TASK", "RISK_CONTEXT"] if i == 0 else ["TASK"]:
            ref = ContextReference(
                reference_id=uuid4(),
                organization_id=org,
                resource_type=kind,
                resource_id=task_id,
                version=2,
                observed_at=NOW,
                fingerprint="e" * 64,
            )
            evidence.append(ref)
            rows.append(
                dict(
                    resource_id=str(task_id),
                    reference_id=str(ref.reference_id),
                    resource_type=kind,
                    resource_version=2,
                    evidence_id=f"{kind}:{task_id}:{ref.fingerprint}",
                    fields={"title": f"Task {i}", "project_id": project}
                    if kind == "TASK"
                    else {"state": "STALE", "score": None, "scope": "MANAGER"},
                )
            )
    work = dict(agent_id="work_intelligence", typed_output={"evidence": rows}, work_coverage={})
    return {"work": work}, tuple(evidence)


@pytest.mark.asyncio
async def test_review_binds_score_and_forecast_without_another_call() -> None:
    draft = "Đã giao đủ.\n\nĐiểm\n\nTrễ chắc chắn.\nDự án không có dữ liệu dự báo."
    decision: dict[str, object] = {
        "score_section": {"first_line": 3, "last_line": 3},
        "forecast_section": {
            "first_line": 5,
            "last_line": 6,
            "scope": "RECORDS_ONLY",
            "topic": "BOTH",
        },
        "corrections": [],
    }
    _, gateway, _, result, usage = await run_checkout(
        1, SCORE_PROMPT_VERSION, finals=({"final": draft}, {"final": decision})
    )
    check = gateway.step_requests[-1]
    assert check.response_schema is WorkScoreReview and not check.tools
    assert isinstance(check.items[-1].content, str)
    payload = json.loads(check.items[-1].content)
    limits = payload["forecast_limits"]
    assert "đã đọc" in limits["DELAY_CAUSE"] and "lịch phân bổ" in limits["FINISH_DATE"]
    assert limits["BOTH"] == limits["DELAY_CAUSE"] + "\n\n" + limits["FINISH_DATE"]
    expected = f"Đã giao đủ.\n\n{payload['verified_table']}\n\n{limits['BOTH']}"
    assert result.output.blocks == (TextResponseBlock(text=expected),)
    assert usage.root_model_requests == 4


@pytest.mark.asyncio
async def test_checkout_review_sees_complete_bypass_even_without_a_score_request() -> None:
    draft = "Có một đường không qua sandbox."
    _, gateway, _, result, _ = await run_checkout(
        7,
        SCORE_PROMPT_VERSION,
        finals=({"final": draft}, {"final": {"score_section": None, "corrections": []}}),
    )
    item = gateway.step_requests[-1].items[-1]
    assert isinstance(item.content, str)
    (work,) = json.loads(item.content)["observations"].values()
    paths = work["work_coverage"]["visible_project_paths"]
    assert {
        "avoids": "Kích hoạt sandbox ngân hàng",
        "path": [
            "Chốt quy tắc ghi nhận giao dịch",
            "Viết bộ kiểm thử với máy chủ giả lập",
            "Kiểm thử giao dịch QR đầu cuối",
            "Nghiệm thu thanh toán QR",
        ],
    } in paths["bypass_examples"]
    assert result.output.blocks == (TextResponseBlock(text=draft),)


@pytest.mark.parametrize("scope", ["USER_SCENARIO", "MIXED", "standalone"])
def test_review_preserves_assumptions_and_mixed_answers(scope: str) -> None:
    obs, refs = _sample()
    obs["work"]["work_coverage"]["completion_dates"] = "NOT_CHECKED_DUE_DATES_ONLY"
    draft = ModelFinalResponse.from_markdown("Scores\nAssuming A → B, delivery is Friday.")
    table = score_table(obs, refs, "en")
    review = WorkReview(draft, obs, table)
    standalone = scope == "standalone"
    decision = WorkScoreReview.model_validate(
        dict(
            score_section=None if standalone else dict(first_line=1, last_line=1),
            forecast_section=dict(
                first_line=2,
                last_line=2,
                scope="RECORDS_ONLY" if standalone else scope,
                topic="BOTH",
            ),
            corrections=[],
        )
    )
    assert review.apply(decision).blocks[0].text == (
        f"{'Scores' if standalone else table}\nAssuming A → B, delivery is Friday."
    )


def test_mixed_forecast_still_allows_a_bound_path_correction() -> None:
    obs, refs = _sample()
    obs["work"]["work_coverage"]["completion_dates"] = "NOT_CHECKED_DUE_DATES_ONLY"
    draft = ModelFinalResponse.from_markdown("Scores\nNo confirmed date. Route A → C.")
    review = WorkReview(draft, obs, score_table(obs, refs, "en"))
    decision = WorkScoreReview.model_validate(
        dict(
            score_section=dict(first_line=1, last_line=1),
            forecast_section=dict(first_line=2, last_line=2, scope="MIXED", topic="FINISH_DATE"),
            corrections=[
                dict(issue="PATH", call_id="work", quote="A → C", replacement="A → B → C")
            ],
        )
    )
    assert review.apply(decision).blocks[0].text == (
        f"{review.table}\nNo confirmed date. Route A → B → C."
    )


@pytest.mark.parametrize("topic", ["DELAY_CAUSE", "FINISH_DATE", "BOTH"])
def test_forecast_only_replaces_its_bound_lines(topic: str) -> None:
    obs, refs = _sample()
    obs["work"]["work_coverage"]["completion_dates"] = "NOT_CHECKED_DUE_DATES_ONLY"
    draft = ModelFinalResponse.from_markdown("Start\nBad\nBad\nEnd")
    review = WorkReview(draft, obs, score_table(obs, refs, "en"))
    decision = WorkScoreReview.model_validate(
        dict(
            score_section=dict(first_line=1, last_line=1),
            forecast_section=dict(first_line=2, last_line=3, scope="RECORDS_ONLY", topic=topic),
            corrections=[dict(issue="STATUS", call_id="work", quote="Bad", replacement="New")],
        )
    )
    text = review.apply(decision).blocks[0].text
    assert (
        text
        and text.startswith("| Task | Stored risk score |")
        and text.endswith("\nEnd")
        and "Bad" not in text
    )
    assert ("resource schedule" in text) == (topic != "DELAY_CAUSE")
    assert ("certainly delay" in text) == (topic != "FINISH_DATE")


@pytest.mark.parametrize(
    "case", ["no_coverage", "no_table", "outside", "table", "missing_source", "overlap", "cross"]
)
def test_forecast_rejects_unbound_edits(case: str) -> None:
    obs, refs = _sample()
    if case != "no_coverage":
        obs["work"]["work_coverage"]["completion_dates"] = "NOT_CHECKED_DUE_DATES_ONLY"
    draft = ModelFinalResponse.from_markdown("Assigned\nBad\n| Task | Score |")
    table = None if case == "no_table" else score_table(obs, refs, "en")
    review = WorkReview(draft, obs, table)
    decision = WorkScoreReview.model_validate(
        dict(
            score_section=dict(first_line=2, last_line=2)
            if case == "overlap"
            else dict(first_line=1, last_line=1),
            forecast_section=dict(
                first_line=2,
                last_line={"table": 3, "outside": 4}.get(case, 2),
                scope="RECORDS_ONLY",
                topic="BOTH",
            ),
            corrections=[
                dict(
                    issue="STATUS",
                    call_id="other" if case == "missing_source" else "work",
                    quote="Assigned\nBad" if case == "cross" else "Bad",
                    replacement="New",
                )
            ],
        )
    )
    with pytest.raises(
        ValueError, match="OVERLAPPING" if case in ("cross", "overlap") else "UNBOUND"
    ):
        review.apply(decision)


@pytest.mark.parametrize(
    ("state", "scope", "score", "absent", "expected"),
    [
        ("READY", "MANAGER", "0", False, "0"),
        ("READY", "MANAGER", "100.00", False, "100.00"),
        ("READY", "MANAGER", "101", False, "Score unavailable"),
        ("READY", "MANAGER", "3|4", False, "Score unavailable"),
        ("READY", "OWN_WORK", "77", False, "Score restricted"),
        ("UNAVAILABLE", "OWN_WORK", None, True, "Score restricted"),
        ("UNAVAILABLE", "MANAGER", None, True, "No stored assessment"),
        ("UNAVAILABLE", "MANAGER", None, False, "Score unavailable"),
        ("PENDING", "MANAGER", None, True, "Assessment pending"),
        ("STALE", "MANAGER", "77", True, "Outdated assessment"),
    ],
)
def test_checked_task_states(
    state: str, scope: str, score: str | None, absent: bool, expected: str
) -> None:
    obs, refs = _sample()
    rows = obs["work"]["typed_output"]["evidence"]
    rows[1]["fields"].update(state=state, scope=scope, score=score, no_stored_assessment=absent)
    table = score_table(obs, refs, "en")
    assert table and table.splitlines()[2:] == [
        f"| Task 0 | {expected} |",
        "| Task 1 | Not checked |",
        "| Task 2 | Not checked |",
    ]


@pytest.mark.parametrize("state", ["STALE", "READY", "UNAVAILABLE"])
def test_followup_only_resolves_its_own_visible_task(state: str) -> None:
    obs, refs = _sample()
    work = obs["work"]
    rows = work["typed_output"]["evidence"]
    work["work_coverage"]["visible_tasks_project_id"] = rows[0]["fields"]["project_id"]
    columns = ["resource_id", "resource_version", "reference_id", "fields"]
    tasks = [row for row in rows if row["resource_type"] == "TASK"]
    for task in tasks:
        del task["fields"]["project_id"]
    tasks[-1]["fields"]["title"] = "X|\n[click](url)<img>"
    work["typed_output"] = {
        "task_table": {"columns": columns, "rows": [[t[k] for k in columns] for t in tasks]},
        "evidence": [],
    }
    ref = refs[1]
    card = dict(
        task_id=str(ref.resource_id),
        task_version=ref.version,
        fingerprint=ref.fingerprint,
        state=state,
        scope="MANAGER",
        score="0" if state == "READY" else None,
        risk_assessment_id=None if state == "UNAVAILABLE" else str(uuid4()),
    )
    obs["risk"] = dict(agent_id="risk", evidence=[ref.model_dump(mode="json")], typed_output=card)
    table = score_table(obs, refs, "vi")
    value = {"READY": "0", "STALE": "Đánh giá đã cũ", "UNAVAILABLE": "Chưa có đánh giá được lưu"}
    assert table and f"| Task 0 | {value[state]} |" in table
    assert table.count("Chưa kiểm tra") == 2 and len(table.splitlines()) == 5
    assert "X&#124; &#91;click&#93;(url)&#60;img&#62;" in table
    obs["risk"]["evidence"] = []
    assert score_table(obs, refs, "vi") is None


def test_ambiguous_or_unbound_visible_evidence_disables_table() -> None:
    obs, refs = _sample()
    rows = obs["work"]["typed_output"]["evidence"]
    assert score_table(obs, refs[:-1], "vi") is None
    assert score_table({**obs, "other": obs["work"]}, refs, "vi") is None
    for change in ({"organization_id": uuid4()}, {"version": 1}, {"fingerprint": "bad"}):
        changed = (refs[0], refs[1].model_copy(update=change), *refs[2:])
        assert score_table(obs, changed, "vi") is None
    rows[2]["fields"]["title"] = "Task 0"
    assert score_table(obs, refs, "vi") is None
    rows[2]["fields"].update(title="Other", project_id=str(uuid4()))
    assert score_table(obs, refs, "vi") is None


@pytest.mark.parametrize(
    ("first", "last", "quote", "error"),
    [
        (2, 3, "Old", None),
        (2, 3, "End", None),
        (2, 3, "Old\n\nEnd", "OVERLAPPING"),
        (2, 5, "End", "UNBOUND"),
        (3, 3, "End", "UNBOUND"),
        (3, 2, "End", "UNBOUND"),
        (2, 3, "Unknown", "UNBOUND"),
    ],
)
def test_verified_section_boundaries(first: int, last: int, quote: str, error: str | None) -> None:
    review = WorkReview(ModelFinalResponse.from_markdown("Start\nOld\n\nEnd"), {"id": {}}, "Table")
    decision = WorkScoreReview.model_validate(
        dict(
            score_section=dict(first_line=first, last_line=last),
            corrections=[dict(issue="COVERAGE", call_id="id", quote=quote, replacement="Fixed")],
        )
    )
    if error:
        with pytest.raises(ValueError, match=error):
            review.apply(decision)
    else:
        assert review.apply(decision).blocks[0].text == (
            "Start\nTable\nFixed" if quote == "End" else "Start\nTable\nEnd"
        )


@pytest.mark.parametrize("outside", ["before", "after", "none"])
def test_repeated_correction_must_be_entirely_inside_replaced_section(outside: str) -> None:
    before = "Old" if outside == "before" else "Assigned"
    after = "Old" if outside == "after" else "End"
    draft = "\n".join([before, *(["| Old |"] * 9), after])
    review = WorkReview(ModelFinalResponse.from_markdown(draft), {"id": {}}, "Verified")
    decision = WorkScoreReview.model_validate(
        dict(
            score_section=dict(first_line=2, last_line=10),
            corrections=[dict(issue="COVERAGE", call_id="id", quote="Old", replacement="New")],
        )
    )
    if outside == "none":
        assert review.apply(decision).blocks[0].text == "Assigned\nVerified\nEnd"
    else:
        with pytest.raises(ValueError, match="WORK_REVIEW_UNBOUND_EDIT"):
            review.apply(decision)


@pytest.mark.parametrize("scenario", ["bound", "unknown", "ambiguous", "no_section", "overlap"])
def test_redundant_correction_still_requires_binding(scenario: str) -> None:
    review = WorkReview(
        ModelFinalResponse.from_markdown("Assigned\nOld\nEnd End"), {"id": {}}, "Verified"
    )
    quote = {"ambiguous": "End", "overlap": "Assigned\nOld"}.get(scenario, "Assigned")
    decision = WorkScoreReview.model_validate(
        dict(
            score_section=None if scenario == "no_section" else dict(first_line=2, last_line=2),
            corrections=[
                dict(
                    issue="CAUSE",
                    call_id="other" if scenario == "unknown" else "id",
                    quote=quote,
                    replacement=quote,
                )
            ],
        )
    )
    if scenario == "bound":
        assert review.apply(decision).blocks[0].text == "Assigned\nVerified\nEnd End"
    else:
        with pytest.raises(ValueError, match="OVERLAPPING" if scenario == "overlap" else "UNBOUND"):
            review.apply(decision)


@pytest.mark.parametrize("last", [7, 9])
def test_oversized_selection_preserves_separate_answers_around_table(last: int) -> None:
    draft = "Assigned\n\nScore summary\n\n| Task | Score |\n|---|---|\n| A | 12 |\n\nEnd"
    review = WorkReview(ModelFinalResponse.from_markdown(draft), {"id": {}}, "Verified")
    decision = WorkScoreReview.model_validate(
        dict(score_section=dict(first_line=1, last_line=last), corrections=[])
    )
    assert review.apply(decision).blocks[0].text == "Assigned\n\nVerified\n\nEnd"


def test_conflicting_followup_cannot_override_a_verified_work_score() -> None:
    obs, refs = _sample()
    risk = refs[1]
    other = risk.model_copy(update={"reference_id": uuid4(), "fingerprint": "a" * 64})
    obs["risk"] = dict(
        agent_id="risk",
        evidence=[other.model_dump(mode="json")],
        typed_output=dict(
            task_id=str(other.resource_id),
            task_version=other.version,
            fingerprint=other.fingerprint,
            state="READY",
            scope="MANAGER",
            score="99",
        ),
    )
    assert score_table(obs, (*refs, other), "en") is None


def test_review_cannot_discard_multiple_prose_answers_as_one_table() -> None:
    draft = "Assignment\n\nAssessment\n\nForecast"
    review = WorkReview(ModelFinalResponse.from_markdown(draft), {"id": {}}, "Verified")
    decision = WorkScoreReview.model_validate(
        dict(score_section=dict(first_line=1, last_line=5), corrections=[])
    )
    with pytest.raises(ValueError, match="WORK_REVIEW_UNBOUND_EDIT"):
        review.apply(decision)
