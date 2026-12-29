"""Allow the combined pytest suite to resolve shared AI test fixtures."""

from pathlib import Path

# backend/pyproject.toml collects both suites. The regular backend package
# otherwise shadows the AI tests namespace when importing tests.fixtures.
__path__.append(str(Path(__file__).resolve().parents[2] / "ai" / "tests"))
