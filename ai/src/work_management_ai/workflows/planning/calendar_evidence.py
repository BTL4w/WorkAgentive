"""Recognize explicit calendar dates in the user text for dated proposals."""

import re
from calendar import month_abbr, month_name
from datetime import date, timedelta
from typing import Literal

_MONTHS = {
    label.casefold(): number
    for number in range(1, 13)
    for label in (month_name[number], month_abbr[number])
}
_MONTH_WORD = rf"(?P<month>{'|'.join(_MONTHS)})\.?"
_PATTERNS = tuple(
    re.compile(rf"\b{pattern}\b", re.IGNORECASE)
    for pattern in (
        r"(?P<year>\d{4})[-/](?P<month>\d{1,2})[-/](?P<day>\d{1,2})(?![\d/-])",
        r"(?P<first>\d{1,2})(?P<sep>[-/.])(?P<second>\d{1,2})(?P=sep)(?P<year>\d{4})",
        r"(?P<day>\d{1,2})\s+tháng\s+(?P<month>\d{1,2})\s+năm\s+(?P<year>\d{4})",
        rf"{_MONTH_WORD}\s+(?P<day>\d{{1,2}})(?:st|nd|rd|th)?,?\s+(?P<year>\d{{4}})",
        rf"(?P<day>\d{{1,2}})(?:st|nd|rd|th)?\s+{_MONTH_WORD},?\s+(?P<year>\d{{4}})",
    )
)
_VI_NEXT_WEEK = re.compile(
    r"\b(?P<day>\d{1,2})\s+tháng\s+(?P<month>\d{1,2})\s+tuần\s+sau\b", re.IGNORECASE
)


def mentioned_calendar_dates(
    text: str, locale: Literal["en", "vi"], *, reference_date: date | None = None
) -> set[date]:
    dates: set[date] = set()
    for pattern in _PATTERNS:
        for match in pattern.finditer(text):
            fields = match.groupdict()
            year = int(fields["year"])
            if "first" in fields:
                first, second = int(fields["first"]), int(fields["second"])
                parts = [(second, first)]
                if locale == "en":
                    parts.append((first, second))
            else:
                label = fields["month"]
                month = int(label) if label.isdecimal() else _MONTHS[label.casefold()]
                parts = [(month, int(fields["day"]))]
            for month, day in parts:
                try:
                    dates.add(date(year, month, day))
                except ValueError:
                    continue
    if locale == "vi" and reference_date is not None:
        next_monday = reference_date + timedelta(days=7 - reference_date.weekday())
        named_days = {
            (int(part["day"]), int(part["month"])) for part in _VI_NEXT_WEEK.finditer(text)
        }
        for offset in range(7):
            day = next_monday + timedelta(days=offset)
            if (day.day, day.month) in named_days:
                dates.add(day)
    return dates


def start_date_question(locale: Literal["en", "vi"]) -> str:
    if locale == "vi":
        return "Bạn muốn dự án bắt đầu vào ngày nào để mình xếp lịch?"
    return "What date should the project start so I can schedule the plan?"
