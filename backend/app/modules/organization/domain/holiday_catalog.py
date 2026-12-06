"""Validated input for publishing a shared holiday calendar version."""

from datetime import date
from typing import Annotated, Self

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, field_validator, model_validator


def _validate_text(value: str) -> str:
    if "\x00" in value:
        raise ValueError("Text fields cannot contain NUL characters")
    return value


_CatalogText = Annotated[str, Field(min_length=1), AfterValidator(_validate_text)]
_HolidayLabel = Annotated[_CatalogText, Field(max_length=160)]


class HolidayCalendarDateImport(BaseModel):
    model_config = ConfigDict(
        extra="forbid",
        strict=True,
        frozen=True,
        str_strip_whitespace=True,
        hide_input_in_errors=True,
    )

    local_date: date
    label: _HolidayLabel


class HolidayCalendarImport(BaseModel):
    model_config = ConfigDict(
        extra="forbid",
        strict=True,
        frozen=True,
        str_strip_whitespace=True,
        hide_input_in_errors=True,
    )

    calendar_key: Annotated[_CatalogText, Field(max_length=32)]
    version: Annotated[int, Field(gt=0, le=2_147_483_647)]
    name: _HolidayLabel
    coverage_start: date
    coverage_end: date
    source_reference: _CatalogText
    dates: tuple[HolidayCalendarDateImport, ...]

    @field_validator("dates")
    @classmethod
    def sort_unique_dates(
        cls, dates: tuple[HolidayCalendarDateImport, ...]
    ) -> tuple[HolidayCalendarDateImport, ...]:
        if len({day.local_date for day in dates}) != len(dates):
            raise ValueError("Holiday dates must be unique within a version")
        return tuple(sorted(dates, key=lambda day: day.local_date))

    @model_validator(mode="after")
    def check_coverage(self) -> Self:
        if self.coverage_start > self.coverage_end:
            raise ValueError("Coverage start must be on or before coverage end")
        if any(
            not self.coverage_start <= day.local_date <= self.coverage_end for day in self.dates
        ):
            raise ValueError("Every holiday date must be within the coverage period")
        return self


class HolidayCalendarVersionConflict(ValueError):
    """A published key and version cannot be reused with different content."""

    def __init__(self) -> None:
        super().__init__("This calendar version already has different content. Use a new version.")
