"""One level of task parts, scoped to the same organization and project."""

import sqlalchemy as sa
from alembic import op

revision = "0068_task_parts"
down_revision = "0067_reassignment_receipts"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("tasks", sa.Column("parent_task_id", sa.Uuid()))
    op.add_column("tasks", sa.Column("split_total_hours", sa.Integer()))
    op.add_column("tasks", sa.Column("split_completed_hours", sa.Integer()))
    op.create_unique_constraint(
        "uq_tasks_split_project", "tasks", ["organization_id", "project_id", "id"]
    )
    op.create_foreign_key(
        "fk_tasks_parent",
        "tasks",
        "tasks",
        ["organization_id", "project_id", "parent_task_id"],
        ["organization_id", "project_id", "id"],
    )
    op.create_index("ix_tasks_parent", "tasks", ["organization_id", "parent_task_id"])
    op.create_check_constraint(
        "task_parts",
        "tasks",
        "(parent_task_id IS NULL OR parent_task_id <> id) AND "
        "((split_total_hours IS NULL AND split_completed_hours IS NULL) OR "
        "(split_total_hours IS NOT NULL AND split_completed_hours IS NOT NULL AND "
        "split_completed_hours >= 0 AND split_total_hours > split_completed_hours "
        "AND parent_task_id IS NULL AND estimated_effort_hours IS NULL "
        "AND assignee_membership_id IS NULL))",
    )


def downgrade() -> None:
    if op.get_bind().scalar(
        sa.text(
            "SELECT EXISTS(SELECT FROM tasks WHERE "
            "split_total_hours IS NOT NULL OR parent_task_id IS NOT NULL)"
        )
    ):
        raise RuntimeError("Cannot discard existing task hierarchies")
    op.drop_constraint("task_parts", "tasks", type_="check")
    op.drop_index("ix_tasks_parent", table_name="tasks")
    op.drop_constraint("fk_tasks_parent", "tasks", type_="foreignkey")
    op.drop_constraint("uq_tasks_split_project", "tasks", type_="unique")
    for name in ("split_completed_hours", "split_total_hours", "parent_task_id"):
        op.drop_column("tasks", name)
