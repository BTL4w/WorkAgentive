"""Localized planning clarification for a missing start date."""

from typing import Literal


def start_date_question(locale: Literal["en", "vi"]) -> str:
    if locale == "vi":
        return "Bạn muốn dự án bắt đầu vào ngày nào để mình xếp lịch?"
    return "What date should the project start so I can schedule the plan?"
