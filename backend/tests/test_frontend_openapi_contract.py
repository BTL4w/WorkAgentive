"""Check the frontend runtime contract against FastAPI's public OpenAPI schema."""

import json
from pathlib import Path
from typing import cast

import pytest

from app.main import app

_MANIFEST = json.loads(
    (
        Path(__file__).resolve().parents[2] / "frontend/src/features/work/openapi-contract.json"
    ).read_text(encoding="utf-8")
)


def _describe(schema: dict[str, object], schemas: dict[str, object]) -> str:
    reference = schema.get("$ref")
    if isinstance(reference, str):
        name = reference.rsplit("/", 1)[-1]
        target = schemas[name]
        assert isinstance(target, dict)
        return f"enum:{name}" if "enum" in target else f"ref:{name}"

    any_of = schema.get("anyOf")
    if isinstance(any_of, list):
        fragments = cast(list[dict[str, object]], any_of)
        return "|".join(sorted(_describe(item, schemas) for item in fragments))

    enum = schema.get("enum")
    if isinstance(enum, list):
        values = cast(list[object], enum)
        return "literal:" + "|".join(str(value) for value in values)
    if "const" in schema:
        return f"literal:{schema['const']}"

    schema_type = schema.get("type")
    if schema_type == "array":
        if schema.get("maxItems") == 0:
            return "array:never"
        return f"array:{_describe(schema['items'], schemas)}"  # type: ignore[arg-type]
    if schema_type == "string":
        result = "string"
        if schema.get("format"):
            result += f":{schema['format']}"
        if "minLength" in schema or "maxLength" in schema:
            result += f"[{schema.get('minLength', '')},{schema.get('maxLength', '')}]"
        return result
    if schema_type in {"object", "integer", "number", "boolean", "null"}:
        return str(schema_type)
    raise AssertionError(f"Unsupported OpenAPI schema fragment: {schema}")


def _assert_schemas(expected_schemas: dict[str, object]) -> None:
    schemas = cast(dict[str, object], app.openapi()["components"]["schemas"])
    for schema_name, expected in expected_schemas.items():
        schema = cast(dict[str, object], schemas[schema_name])
        properties = cast(dict[str, dict[str, object]], schema["properties"])
        actual = {
            "required": cast(list[str], schema.get("required", [])),
            "properties": {name: _describe(value, schemas) for name, value in properties.items()},
        }
        assert actual == expected, schema_name


def _assert_feature_contract(feature: str) -> None:
    manifest = _MANIFEST[feature]
    paths = app.openapi()["paths"]
    for path, methods in manifest["paths"].items():
        assert set(paths[path]) == set(methods), path
    _assert_schemas(manifest["schemas"])


def test_frontend_work_contract_manifest_matches_openapi() -> None:
    manifest = _MANIFEST
    schemas = cast(
        dict[str, object],
        app.openapi()["components"]["schemas"],
    )

    assert {
        "GoalCreateRequest",
        "GoalUpdateRequest",
        "GoalResponse",
        "MilestoneCreateRequest",
        "MilestoneUpdateRequest",
        "MilestoneResponse",
        "DependencyCreateRequest",
        "DependencyUpdateRequest",
        "DependencyResponse",
        "AcceptanceCriterionCreateRequest",
        "AcceptanceCriterionUpdateRequest",
        "AcceptanceCriterionResponse",
        "PlanningPageResponse",
        "DeleteResponse",
    }.issubset(manifest["schemas"])

    for enum_name, expected in manifest["enums"].items():
        schema = schemas[enum_name]
        assert isinstance(schema, dict)
        assert schema["enum"] == expected

    _assert_schemas(manifest["schemas"])


def test_assistant_openapi_exposes_typed_transcript_contract() -> None:
    _assert_feature_contract("assistant")
    schema = app.openapi()
    manifest = _MANIFEST["assistant"]
    message = schema["components"]["schemas"]["MessageResponse"]
    block_items = message["properties"]["content_blocks"]["items"]

    assert block_items["discriminator"]["propertyName"] == "kind"
    assert block_items["discriminator"]["mapping"] == manifest["content_block_mapping"]

    message_post = schema["paths"]["/api/v1/ai/conversations/{conversation_id}/messages"]["post"]
    assert message_post["responses"]["202"]["content"]["application/json"]["schema"] == {
        "$ref": "#/components/schemas/AssistantTurnAcceptedResponse"
    }


def test_people_capacity_openapi_paths_match_frontend_manifest() -> None:
    paths = app.openapi()["paths"]
    for path, methods in _MANIFEST["people_capacity"]["paths"].items():
        assert set(paths[path]) == set(methods), path


@pytest.mark.parametrize(
    "feature",
    [
        "team_requirements",
        "team_recommendations",
        "explicit_assignment",
        "weekly_progress",
        "daily_updates",
        "blockers",
        "feedback",
    ],
)
def test_feature_openapi_matches_frontend_manifest(feature: str) -> None:
    _assert_feature_contract(feature)


def test_risk_openapi_matches_frontend_manifest() -> None:
    _assert_feature_contract("risk")
    paths = app.openapi()["paths"]
    for route, methods in _MANIFEST["risk"]["paths"].items():
        if "post" in methods:
            assert any(p["name"] == "Idempotency-Key" for p in paths[route]["post"]["parameters"])


def test_reporting_openapi_matches_frontend_manifest() -> None:
    _assert_feature_contract("reporting")
    schema = app.openapi()
    manifest = _MANIFEST["reporting"]
    assert set(manifest["paths"]) == {
        "/api/v1/reports",
        "/api/v1/reports/defaults",
        "/api/v1/reports/{report_id}",
        "/api/v1/reports/{report_id}/sources",
        "/api/v1/reports/{report_id}/publish",
        "/api/v1/reports/{report_id}/generate",
        "/api/v1/reports/{report_id}/versions",
        "/api/v1/reports/{report_id}/review-decisions",
    }
    post = schema["paths"]["/api/v1/reports"]["post"]
    assert any(p["name"] == "Idempotency-Key" and p["required"] for p in post["parameters"])
    assert post["responses"]["201"]["content"]["application/json"]["schema"] == {
        "$ref": "#/components/schemas/ReportResponse"
    }


def test_evaluation_openapi_matches_frontend_manifest() -> None:
    _assert_feature_contract("evaluations")
    schema = app.openapi()
    manifest = _MANIFEST["evaluations"]
    assert set(manifest["paths"]) == {
        "/api/v1/evaluations/runs",
        "/api/v1/evaluations/runs/{run_id}",
    }
    post = schema["paths"]["/api/v1/evaluations/runs"]["post"]
    assert any(p["name"] == "Idempotency-Key" and p["required"] for p in post["parameters"])
    assert post["responses"]["202"]["content"]["application/json"]["schema"] == {
        "$ref": "#/components/schemas/EvaluationRun"
    }


@pytest.mark.parametrize(("action", "status"), [("publish", "201"), ("generate", "202")])
def test_report_action_requires_retry_key_and_version(action: str, status: str) -> None:
    post = app.openapi()["paths"][f"/api/v1/reports/{{report_id}}/{action}"]["post"]
    assert any(p["name"] == "Idempotency-Key" and p["required"] for p in post["parameters"])
    assert any(p["name"] == "If-Match" for p in post["parameters"])
    assert {status, "400", "403", "404", "409", "412", "422", "428"} <= set(post["responses"])
