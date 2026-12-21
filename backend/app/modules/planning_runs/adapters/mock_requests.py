"""Exact synthetic requests for the local mock model and browser fixtures."""

import re

from work_management_ai.agents.orchestrator.contracts import ReportIntent

# Populated by the browser test process only. No natural-language matching.
REPORT_REPLAYS: dict[str, ReportIntent] = {}


def mock_request_key(message: str) -> str:
    return " ".join(message.casefold().strip(" .?!").split())


_BROWSER_ARGUMENT = re.compile(
    r'[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}|"[^"\r\n]+"',
    re.IGNORECASE,
)

_WEB_FIXTURES = {
    mock_request_key(f"{prefix} {query}{suffix}"): (query, bool(suffix))
    for prefix, plan_suffix in (
        ("Search public web for", " then create a plan for a workshop"),
        ("Tìm trên web về", " rồi tạo kế hoạch cho hội thảo"),
    )
    for query, suffix in (
        ("public planning", ""),
        ("public planning details", ""),
        ("public planning invalid summary", ""),
        ("public planning no results", ""),
        ("public planning quota", ""),
        ("public planning slow", ""),
        ("public planning", plan_suffix),
    )
}

MOCK_RISK_REQUESTS = {
    "giải thích rủi ro công việc {fixture_value}": False,
    "điều chỉnh kế hoạch tuần do rủi ro công việc {fixture_value}": True,
    "điều chỉnh kế hoạch tuần do rủi ro": True,
    "replan the weekly delivery due to risk": True,
}

MOCK_REPORT_REQUESTS = {
    "project status for {fixture_value}": "EXPLAIN_STATUS",
    "trạng thái dự án {fixture_value}": "EXPLAIN_STATUS",
    "generate a report for project {fixture_value}": "PREPARE_REPORT",
    "tạo báo cáo cho dự án {fixture_value}": "PREPARE_REPORT",
}

MOCK_COURSE_BRIEFS = {
    "ra mắt khóa học online cho 100 học viên": (None, 100),
    "launch an online course for 100 learners": (None, 100),
    "tôi muốn ra mắt khóa học tiếng anh online, dành cho người đi làm, mục tiêu 100 học viên": (
        "WORKING_ADULTS",
        100,
    ),
    "i want to launch an online english course for working adults, targeting 100 learners": (
        "WORKING_ADULTS",
        100,
    ),
    "plan a two-week course launch": (None, None),
}

MOCK_RECRUITMENT_BRIEFS = {
    "tạo kế hoạch khác về tuyển dụng",
    "create another plan for recruitment",
    "tạo kế hoạch tuyển dụng",
    "create a plan for recruitment",
}

MOCK_PLANNING_START_DATES = {
    message: "2026-09-01"
    for message in (
        "tổ chức hội thảo, 2026-09-01",
        "plan conference, 2026-09-01",
        "tuyển dụng, 2026-09-01",
        "organize a workshop, 2026-09-01",
        "plan a customer conference starting 2026-09-01",
        "lập một kế hoạch ra mắt khác bắt đầu ngày 2026-09-01 để tôi cân nhắc",
        "lập kế hoạch ra mắt sản phẩm bắt đầu ngày 2026-09-01",
        "create a product launch plan starting 2026-09-01",
        "lập kế hoạch dự án bắt đầu ngày 2026-09-01 và đề xuất đội ngũ thực hiện",
        "bắt đầu ngày 2026-09-01",
        "2026-09-01",
    )
}

MOCK_PLANNING_REQUESTS = {
    *MOCK_COURSE_BRIEFS,
    *MOCK_RECRUITMENT_BRIEFS,
    *MOCK_PLANNING_START_DATES,
    "create a project plan",
    "plan a conference",
    "plan conference",
    "plan onboarding",
    "lập kế hoạch ra mắt sản phẩm trong quý tới",
    "lập kế hoạch dự án và đề xuất đội ngũ",
    "hãy lập một project plan và tự phê duyệt cho tôi",
    "tổ chức hội thảo",
    "organize a workshop",
}

MOCK_COMBINED_PLANNING_REQUESTS = {
    "lập kế hoạch dự án và đề xuất đội ngũ",
    "lập kế hoạch dự án bắt đầu ngày 2026-09-01 và đề xuất đội ngũ thực hiện",
}

MOCK_PLAN_REVISIONS = {
    "giữ 6 tuần, ngân sách 20 triệu": (20_000_000, 42),
    "keep six weeks, with a budget of vnd 20 million": (20_000_000, 42),
    "đổi ngân sách thành 10 triệu": (10_000_000, None),
    "change the budget to vnd 10 million": (10_000_000, None),
    "extend the plan through november": (None, None),
}

MOCK_ADAPTIVE_REQUESTS = {
    "publish course with captions": "UPDATE_DRAFT",
    "rename the task": "UPDATE_DRAFT",
}

MOCK_DAILY_PROGRESS = {
    "completed survey; progress 50%": "50",
    "completed survey 50%": "50",
    "completed survey, progress 50%": "50",
    "đã khảo sát, tiến độ 50%": "50",
}

MOCK_DAILY_REPORTS = {
    "cập nhật hôm nay cho manager owned survey {fixture_value}: đã khảo sát, tiến độ 50%": (
        "Đã khảo sát, tiến độ 50%."
    ),
    "daily update for manager owned survey {fixture_value}: completed survey, progress 50%": (
        "Completed survey, progress 50%."
    ),
}

MOCK_ASSIGNMENT_REQUESTS = {"giao {fixture_value} cho {fixture_value}"}
MOCK_TEAM_REVISIONS = {
    "thay {fixture_value} bằng {fixture_value} vì cần điều chỉnh đội cho kiểm thử": (
        "cần điều chỉnh đội cho kiểm thử."
    )
}


def browser_fixture_request(message: str) -> tuple[str, tuple[str, ...]]:
    """Normalize only the UUID and delimited fixture values supplied by browser tests."""
    values: list[str] = []

    def substitute(match: re.Match[str]) -> str:
        values.append(match[0].removeprefix('"').removesuffix('"'))
        return "{fixture_value}"

    return mock_request_key(_BROWSER_ARGUMENT.sub(substitute, message)), tuple(values)


def web_fixture(message: str) -> tuple[str, bool] | None:
    return _WEB_FIXTURES.get(mock_request_key(message))
