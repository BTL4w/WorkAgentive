# T55 · Single-task decomposition

At 04af0e9 tasks have estimates, assignees, milestones, dependencies and
acceptance criteria. Confirmed observations can include remaining hours.
There is no parent link. T54 moves a whole task. Its baseline leaves 8 hours
of overload when the 14-hour task cannot fit either 6-hour opening. With
room for the whole task the baseline already clears the overload.

Run from backend with `uv run pytest -q tests/test_decomposition.py`.
Compare against that baseline using a 6/4/4 split. Preserve total effort,
week, milestone and due date. Verify skills, load and dependency order.
For started work check confirmed remaining hours and keep prior work on
the original record. Check incomplete descriptions, past dates, cycles,
unknown capacity, unrelated tenants, permission revocation, stale evidence,
duplicate decisions and failure after a partial insert. Advice must have no
approval action. Review must show the complete proposal before any mutation.
