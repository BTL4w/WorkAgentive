"""Load synthetic model responses only in the Playwright worker."""

import os

from pydantic import TypeAdapter

from app.modules.planning_runs.adapters.mock_requests import REPORT_REPLAYS
from app.worker import main
from work_management_ai.agents.orchestrator.contracts import ReportIntent

if __name__ == "__main__":
    if os.environ.get("APP_AI_PROVIDER") == "mock":
        REPORT_REPLAYS.update(
            TypeAdapter(dict[str, ReportIntent]).validate_json(os.environ["E2E_REPORT_REPLAYS"])
        )
    main()
