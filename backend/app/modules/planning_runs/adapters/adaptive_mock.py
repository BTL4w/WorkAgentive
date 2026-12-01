"""Deterministic local provider fixtures for the adaptive worker contract."""

from typing import Any


def adaptive_fixture(payload: dict[str, Any]) -> dict[str, Any]:
    facts = payload["verified_facts"]
    locale = payload["locale"]
    if payload.get("draft") is not None:
        scope = payload["authorized_scope"]
        for target, fields in scope["field_masks"].items():
            if "title" in fields and "update_item" in scope["operations"]:
                return {
                    "patch": {
                        "binding": payload["binding"],
                        "operations": [
                            {"op": "update_item", "target_id": target, "title": payload["brief"]}
                        ],
                    },
                    "requested_scope": scope,
                }
        return {
            "question": {
                "id": "adaptive_edit_detail",
                "purpose": "DECISIVE",
                "text": "Bạn muốn đổi tiêu đề công việc nào?"
                if locale == "vi"
                else "Which task title should change?",
                "decision_impact": "Bind the requested task edit.",
                "blocking": True,
            }
        }

    source = facts["initial_goal_source"]
    title = "Kết quả chính" if locale == "vi" else "Primary deliverable"
    done = "Kết quả được xác nhận" if locale == "vi" else "Outcome confirmed"
    work = "Hoàn thành kết quả đầu tiên" if locale == "vi" else "Complete the first deliverable"
    return {
        "draft": {
            "schema_version": "planning-draft-candidate.v1",
            "objective": {
                "value": payload["brief"],
                "status": "USER_STATED",
                "source_refs": [source],
            },
            "deliverables": [
                {
                    "id": "outcome",
                    "title": title,
                    "requiredness": "REQUIRED",
                    "acceptance_criteria": [
                        {"id": "outcome-criterion", "statement": done, "requiredness": "REQUIRED"}
                    ],
                }
            ],
            "work_items": [
                {
                    "plan_item_id": "task",
                    "kind": "TASK",
                    "parent_id": "outcome",
                    "title": work,
                    "maturity": "DETAILED",
                    "acceptance_criteria": [
                        {"id": "task-criterion", "statement": done, "requiredness": "REQUIRED"}
                    ],
                }
            ],
        }
    }
