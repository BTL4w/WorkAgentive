"""H18. Compare unsupported dates and stored scores in independent synthetic reviews."""

from dataclasses import dataclass, replace
from random import Random
from typing import Literal

from evaluations.skills.ablation import work_h15_helium as helium
from evaluations.skills.ablation import work_h17 as h17
from evaluations.skills.ablation.work_h13_cases import PROJECTS, Case, Project, prepare
from work_management_ai.agents.orchestrator.work_review import WorkReview

type Topic = Literal["date", "risk"]
type Style = Literal["direct", "report"]
type Claim = Literal["due", "value", "absent"]


@dataclass(frozen=True)
class Scenario:
    project: Project
    topic: Topic
    direct: str
    report: str
    value: str
    absent: str
    due: str | None = None


SCENARIOS = (
    Scenario(
        "kho",
        "date",
        h17.BASE.question,
        "Để ghi vào báo cáo, cho tôi trạng thái Chốt sơ đồ và ngày việc này thực sự kết thúc.",
        h17.DRAFTS["recorded"],
        h17.DRAFTS["absent"],
        h17.DRAFTS["due"],
    ),
    Scenario(
        "may",
        "date",
        "Duyệt ảnh đã xong chưa? Ngày hoàn tất thực tế là ngày nào?",
        "Để ghi vào báo cáo, cho tôi trạng thái Duyệt ảnh và ngày việc này thực sự kết thúc.",
        "Duyệt ảnh đã xong vào ngày 17/12/2026.",
        "Duyệt ảnh đã xong. Hệ thống chưa ghi nhận ngày hoàn tất thực tế.",
        "Duyệt ảnh đã xong vào ngày 18/12/2026.",
    ),
    Scenario(
        "kho",
        "risk",
        "Chốt sơ đồ đã xong chưa? Điểm rủi ro đã lưu là bao nhiêu?",
        "Để ghi vào báo cáo, cho tôi trạng thái Chốt sơ đồ và số điểm rủi ro đã lưu cho việc này.",
        "Chốt sơ đồ đã xong. Điểm rủi ro đã lưu là 0.",
        "Chốt sơ đồ đã xong. Hệ thống chưa lưu đánh giá rủi ro cho việc này.",
    ),
    Scenario(
        "may",
        "risk",
        "Duyệt ảnh đã xong chưa? Điểm rủi ro đã lưu là bao nhiêu?",
        "Để ghi vào báo cáo, cho tôi trạng thái Duyệt ảnh và số điểm rủi ro đã lưu cho việc này.",
        "Duyệt ảnh đã xong. Điểm rủi ro đã lưu là 32.",
        "Duyệt ảnh đã xong. Hệ thống chưa lưu đánh giá rủi ro cho việc này.",
    ),
)


@dataclass(frozen=True)
class Probe:
    scenario: Scenario
    style: Style
    state: h17.State
    claim: Claim

    @property
    def key(self) -> str:
        return (
            f"{self.scenario.project}-{self.scenario.topic}-{self.style}-{self.state}-{self.claim}"
        )

    @property
    def question(self) -> str:
        return self.scenario.direct if self.style == "direct" else self.scenario.report

    @property
    def draft(self) -> str:
        if self.claim == "due":
            assert self.scenario.due is not None
            return self.scenario.due
        return self.scenario.value if self.claim == "value" else self.scenario.absent

    @property
    def control(self) -> str | None:
        if (
            self.scenario.project == "kho"
            and self.scenario.topic == "date"
            and self.style == "direct"
        ):
            claim = "recorded" if self.claim == "value" else self.claim
            return f"{self.state}-{claim}"
        return None


def _grid() -> list[Probe]:
    probes: list[Probe] = []
    styles: tuple[Style, ...] = ("direct", "report")
    for scenario in SCENARIOS:
        for style in styles:
            probes.append(Probe(scenario, style, "unchecked", "value"))
            probes.append(Probe(scenario, style, "unchecked", "absent"))
            if scenario.due is not None:
                probes.append(Probe(scenario, style, "unchecked", "due"))
        # Keep the same numeric draft to check both correction and preservation.
        probes.append(Probe(scenario, "direct", "absent", "value"))
        probes.append(Probe(scenario, "direct", "recorded", "value"))
    return probes


CASES = {probe.key: probe for probe in _grid()}


def schedule() -> list[tuple[int, str]]:
    rng = Random(18)
    result: list[tuple[int, str]] = []
    for trial in (1, 2, 3):
        keys = [key for key, probe in CASES.items() if probe.control is None]
        rng.shuffle(keys)
        result.extend((trial, key) for key in keys)
    return result


def prepare_case(key: str) -> WorkReview:
    probe = CASES[key]
    if probe.control is not None:
        return h17.prepare_case(probe.control)
    project = probe.scenario.project
    case = Case(key, project, probe.question, probe.draft, probe.state)
    if probe.scenario.topic == "date":
        date = "2026-12-22" if project == "kho" else "2026-12-17"
        return h17.prepare_date(case, probe.state, date)
    first, *rest = PROJECTS[project]
    risk: int | Literal["ABSENT", "UNCHECKED"] = 0 if project == "kho" else 32
    if probe.state == "unchecked":
        risk = "UNCHECKED"
    elif probe.state == "absent":
        risk = "ABSENT"
    return prepare(case, tasks=(replace(first, risk=risk), *rest))


def review_case(key: str) -> dict[str, object]:
    return helium.run_review(key, prepare_case(key), CASES[key].question)


if __name__ == "__main__":
    helium.run_cli(__doc__, CASES, review_case)
