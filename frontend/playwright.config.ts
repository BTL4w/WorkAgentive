import { defineConfig, devices } from "@playwright/test";

import { reportChatCases } from "./e2e/fixtures/report-chat";

// API, worker and seed scripts must compute the same Risk snapshot across restarts.
process.env.APP_REPORTING_TIMEZONE ??= "Asia/Ho_Chi_Minh";

const run = (process.env.REPORT_CHAT_RUN ??= crypto.randomUUID());
const responses = Object.fromEntries(reportChatCases(run).flatMap((item) => Object.entries(item.responses)));

export default defineConfig({
  testDir: "./e2e",
  // Optional test lanes have separate flag-enabled configurations.
  testIgnore: [
    "**/redis-*.spec.ts",
    "**/progressive-planning-flow.spec.ts",
    "**/retrieval-answer-flow.spec.ts",
    "**/retrieve-web-flow.spec.ts",
    "**/retrieve-disabled-flow.spec.ts",
    "**/orchestrator-tool-loop-flow.spec.ts",
  ],
  fullyParallel: false,
  // Browser fixtures share one demo organization, capacity and reconciliation worker.
  workers: 1,
  timeout: 120_000,
  expect: { timeout: 20_000 },
  retries: 0,
  reporter: "list",
  use: {
    baseURL: "http://127.0.0.1:3100",
    trace: "retain-on-failure",
  },
  projects: [
    {
      name: "chromium",
      use: { ...devices["Desktop Chrome"] },
    },
  ],
  webServer: [
    {
      command: "cd ../backend && APP_DATABASE_URL=postgresql+psycopg://work_management:work_management@localhost:5432/work_management_e2e uv run python -m fastapi run app/main.py --host 127.0.0.1 --port 8100 --no-proxy-headers",
      url: "http://127.0.0.1:8100/openapi.json",
      reuseExistingServer: false,
      timeout: 120_000,
    },
    {
      command:
        "bash -lc 'cd ../backend; " +
        "org_id=$(docker compose -f ../compose.yaml exec -T postgres " +
        "psql -At -U work_management -d work_management_e2e " +
        "-c \"SELECT id FROM organizations ORDER BY created_at, id LIMIT 1\"); " +
        "test -n \"$org_id\"; " +
        "export APP_DATABASE_URL=postgresql+psycopg://work_management:work_management@localhost:5432/work_management_e2e; " +
        "export APP_AI_PROVIDER=${APP_AI_PROVIDER:-mock}; " +
        "export APP_WORKER_ORGANIZATION_IDS=\"[\\\"$org_id\\\"]\"; " +
        "exec uv run python -m tests.e2e_worker'",
      env: { E2E_REPORT_REPLAYS: JSON.stringify(responses) },
      reuseExistingServer: false,
      timeout: 120_000,
      wait: { stderr: /Worker .* started/ },
    },
    {
      command: "API_ORIGIN=http://127.0.0.1:8100 NEXT_DIST_DIR=.next-e2e corepack pnpm@10 start --hostname 127.0.0.1 --port 3100",
      url: "http://127.0.0.1:3100/login",
      reuseExistingServer: false,
      timeout: 120_000,
    },
  ],
});
