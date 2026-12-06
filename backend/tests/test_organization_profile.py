"""Deterministic tests for the progressive organization setup contract."""

import pytest
from pydantic import ValidationError

from app.modules.organization.domain.configuration import PatchOrganizationSetup


def test_progressive_profile_normalizes_labels_without_limiting_selection_count() -> None:
    other = [f"Industry {index}" for index in range(128)]
    fullwidth_label = "\uff33\uff54\uff52\uff41ße"
    command = PatchOrganizationSetup.model_validate(
        {
            "expected_revision": 1,
            "profile": {
                "industries": [" Cà  phê ", "CA\u0300 PHÊ", fullwidth_label, "STRASSE", *other],
                "business_activities": [],
                "organization_type": None,
            },
        }
    )
    assert command.model_dump(mode="json", exclude_unset=True) == {
        "expected_revision": 1,
        "profile": {
            "industries": ["Cà phê", fullwidth_label, *other],
            "business_activities": [],
            "organization_type": None,
        },
    }


@pytest.mark.parametrize(
    "patch",
    [
        {"profile": None},
        {"workspace_name": None},
        {"localization": None},
        {"calendar": None},
        {"calendar_exceptions": None},
        {"profile": {"industries": None}},
        {"profile": {"business_activities": [" \t "]}},
        {"profile": {"industries": ["Industry\x00Label"]}},
        {"profile": {"organization_type": "corporation"}},
        {"profile": {"size_range": "unknown"}},
        {"profile": {"industry": "Use the legacy PUT endpoint"}},
    ],
)
def test_progressive_profile_rejects_invalid_patch_values(patch: dict[str, object]) -> None:
    with pytest.raises(ValidationError):
        PatchOrganizationSetup.model_validate({"expected_revision": 1, **patch})


@pytest.mark.parametrize(
    ("patch", "location"),
    [
        ({"profile": {"industries": [" "]}}, ("profile", "industries", 0)),
        ({"organization_name": 12}, ("organization_name",)),
        ({"workspace_name": 12}, ("workspace_name",)),
    ],
)
def test_progressive_profile_validation_points_to_the_editable_field(
    patch: dict[str, object], location: tuple[str | int, ...]
) -> None:
    with pytest.raises(ValidationError) as error:
        PatchOrganizationSetup.model_validate({"expected_revision": 1, **patch})

    assert [issue["loc"] for issue in error.value.errors()] == [location]
