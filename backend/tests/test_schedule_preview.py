from uuid import uuid4

from app.modules.assistant.domain.schedule_preview import schedule_preview


def test_exploration_keeps_trials_independent_and_excludes_private_fields() -> None:
    payload = {
        "observed_at": "2027-01-02T01:00:00Z",
        "baseline_fingerprint": "a" * 64,
        "source_week": 4,
        "target_week": 5,
        "incomplete": False,
        "loads": [
            dict(
                member=1,
                display_name="Quân",
                source=64,
                target=28,
                source_capacity=40,
                target_capacity=40,
            )
        ],
        "candidates": [
            dict(index=1, title="A", member=1, hours=8),
            dict(index=2, title="B", member=1, hours=6),
        ],
    }
    check = dict(
        start="2027-01-25",
        end="2027-01-31",
        due="2027-01-31",
        deadline="CLEAR",
        blocked_by=0,
        blocks=0,
        uncertain_links=0,
        checked_links=0,
    )
    trial = dict(
        indices=[1],
        checks=[check],
        overload_before=24,
        overload_after=16,
        moved_hours=8,
        new_target_overload=0,
    )
    data: dict[str, object] = {
        "exploration": {
            **payload,
            "trials": [
                trial,
                {
                    **trial,
                    "indices": [2],
                    "checks": [{**check, "due": "2027-01-27", "deadline": "WITHIN_WEEK"}],
                    "moved_hours": 6,
                    "overload_after": 18,
                },
            ],
        }
    }
    view = schedule_preview(data)
    assert view and "fingerprint" not in view.model_dump_json()
    first, second = view.trials
    assert first.review_week == 5 and second.review_week is None
    assert [r.after for r in first.loads] == [56, 36]
    assert [r.after for r in second.loads] == [58, 34]
    for invalid in ({"indices": [3]}, {"checks": []}):
        assert (
            schedule_preview({"exploration": {**payload, "trials": [{**trial, **invalid}]}}) is None
        )


def test_single_simulation_omits_identifiers_and_withholds_incomplete_loads() -> None:
    member = uuid4()
    row = dict(
        membership_id=member,
        week_id=uuid4(),
        week_number=4,
        move_indices=[0],
        capacity=40,
        before=64,
        after=56,
        unknown_before=0,
        unknown_after=0,
        overload_before=24,
        overload_after=16,
    )
    dest = {
        **row,
        "week_number": 5,
        "week_id": uuid4(),
        "before": 28,
        "after": 36,
        "overload_before": 0,
        "overload_after": 0,
    }
    check = dict(
        start="2027-01-25",
        end="2027-01-31",
        due="2027-01-31",
        deadline="CLEAR",
        blocked_by=0,
        blocks=1,
        uncertain_links=0,
        checked_links=1,
    )
    data: dict[str, object] = {
        "request": dict(
            project_ref=uuid4(), baseline_version=1, moves=[dict(task_title="Sync", target_week=5)]
        ),
        "simulation": dict(
            observed_at="2027-01-02T01:00:00Z",
            baseline_fingerprint="a" * 64,
            changes=[row, dest],
            checks=[check],
        ),
    }
    view = schedule_preview(data)
    assert view and str(member) not in view.model_dump_json()
    assert view.trials[0].review_week is None
    dest["unknown_after"] = 1
    assert schedule_preview(data) is None
