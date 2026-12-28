"""Render the visible, version-matched task scores for a single Work result."""

import re
from typing import Literal

from work_management_ai.runtime.contracts import ContextReference, JsonValue

_LABELS = {
    "vi": {
        "header": "| Công việc | Điểm rủi ro đã lưu |",
        "UNCHECKED": "Chưa kiểm tra",
        "STALE": "Đánh giá đã cũ",
        "PENDING": "Đang chờ đánh giá",
        "UNAVAILABLE": "Không có điểm khả dụng",
        "RESTRICTED": "Không có quyền xem điểm",
        "ABSENT": "Chưa có đánh giá được lưu",
    },
    "en": {
        "header": "| Task | Stored risk score |",
        "UNCHECKED": "Not checked",
        "STALE": "Outdated assessment",
        "PENDING": "Assessment pending",
        "UNAVAILABLE": "Score unavailable",
        "RESTRICTED": "Score restricted",
        "ABSENT": "No stored assessment",
    },
}


def _cell(fields: dict[str, JsonValue], labels: dict[str, str]) -> str:
    if fields.get("scope") == "OWN_WORK":
        return labels["RESTRICTED"]
    if fields.get("scope") != "MANAGER":
        return labels["UNAVAILABLE"]
    state, score = fields.get("state"), fields.get("score")
    if (
        state == "READY"
        and isinstance(score, str)
        and re.fullmatch(r"(?:100(?:\.0+)?|[0-9]{1,2}(?:\.[0-9]+)?)", score)
    ):
        return score
    if isinstance(state, str) and state in ("STALE", "PENDING"):
        return labels[state]
    if state == "UNAVAILABLE" and score is None and fields.get("no_stored_assessment") is True:
        return labels["ABSENT"]
    return labels["UNAVAILABLE"]


def _title(text: str) -> str:
    # A task name is display data, never another row, link or HTML element.
    return re.sub(r"[\\|\[\]<>*&_`~!]", lambda m: f"&#{ord(m[0])};", " ".join(text.split()))


def score_table(
    observations: dict[str, JsonValue],
    evidence: tuple[ContextReference, ...],
    locale: Literal["vi", "en"],
) -> str | None:
    """Decline ambiguous joins. Never fill omissions from the journal or a previous turn."""
    work = [
        o
        for o in observations.values()
        if isinstance(o, dict) and o.get("agent_id") == "work_intelligence"
    ]
    if len(work) != 1 or len({ref.organization_id for ref in evidence}) != 1:
        return None
    data = work[0].get("typed_output")
    if not isinstance(data, dict):
        return None
    rows = data.get("evidence")
    if not isinstance(rows, list):
        return None
    table = data.get("task_table")
    if isinstance(table, dict):
        columns, tasks = table.get("columns"), table.get("rows")
        if not isinstance(columns, list) or not isinstance(tasks, list):
            return None
        expanded: list[JsonValue] = []
        for task in tasks:
            if not isinstance(task, list) or len(task) != len(columns):
                return None
            expanded.append(
                {
                    "resource_type": "TASK",
                    **{k: v for k, v in zip(columns, task, strict=True) if isinstance(k, str)},
                }
            )
        rows = [*rows, *expanded]

    refs = {str(r.reference_id): r for r in evidence}
    labels = _LABELS[locale]
    names: dict[str, str] = {}
    values: dict[str, tuple[str, str]] = {}
    versions: dict[str, int] = {}
    projects: set[str] = set()
    coverage = work[0].get("work_coverage")
    if not isinstance(coverage, dict):
        return None
    shared_project = coverage.get("visible_tasks_project_id")
    for row in rows:
        if not isinstance(row, dict) or row.get("resource_type") not in ("TASK", "RISK_CONTEXT"):
            continue
        ref = refs.get(str(row.get("reference_id")))
        fields = row.get("fields")
        if (
            not ref
            or ref.resource_type != row["resource_type"]
            or ref.version is None
            or ref.version != row.get("resource_version")
            or str(ref.resource_id) != row.get("resource_id")
            or not isinstance(fields, dict)
        ):
            return None
        key = str(ref.resource_id)
        if versions.setdefault(key, ref.version) != ref.version:
            return None
        if ref.resource_type == "TASK":
            title = fields.get("title")
            project = fields.get("project_id", shared_project)
            if (
                key in names
                or not isinstance(title, str)
                or not title.strip()
                or not isinstance(project, str)
            ):
                return None
            projects.add(project)
            names[key] = _title(title)
        else:
            if (
                key in values
                or not ref.fingerprint
                or row.get("evidence_id") != f"RISK_CONTEXT:{key}:{ref.fingerprint}"
            ):
                return None
            values[key] = (ref.fingerprint, _cell(fields, labels))
    if len(names) < 2 or len(projects) != 1 or len(set(names.values())) != len(names):
        return None

    # A Risk follow-up can resolve one previously unchecked task. Only the
    # root card carries its score, even when upstream references are present.
    for obs in observations.values():
        if not isinstance(obs, dict) or obs.get("agent_id") != "risk":
            continue
        card = obs.get("typed_output")
        if not isinstance(card, dict):
            return None
        key = str(card.get("task_id"))
        if key not in names:
            continue
        fp = card.get("fingerprint")
        sources = obs.get("evidence")
        if (
            not isinstance(sources, list)
            or not isinstance(fp, str)
            or not fp
            or card.get("task_version") != versions[key]
            or not any(
                r.resource_type == "RISK_CONTEXT"
                and str(r.resource_id) == key
                and r.version == versions[key]
                and r.fingerprint == fp
                and r.model_dump(mode="json") in sources
                for r in evidence
            )
        ):
            return None
        value = (
            fp,
            _cell(
                {**card, "no_stored_assessment": card.get("risk_assessment_id", False) is None},
                labels,
            ),
        )
        if values.setdefault(key, value) != value:
            return None
    lines = [labels["header"], "|---|---|"]
    for key, name in names.items():
        cell = values[key][1] if key in values else labels["UNCHECKED"]
        lines.append(f"| {name} | {cell} |")
    return "\n".join(lines)
