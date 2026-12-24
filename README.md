# WorkAgentive

AI-native work management with a coordinated crew of agents.

A domain-neutral enterprise work-management platform with a conversation-first
Assistant and usable Manager/Employee screens. PostgreSQL stores business facts;
a bounded Orchestrator delegates to Specialist Agents through typed handoffs.
AI prepares drafts and proposals, while application authorization and human gates
control business writes.

## Product name and assistant instructions

The product is **WorkAgentive** in both Vietnamese and English. The OpenAPI
documentation uses **WorkAgentive API**. The source repository is
[BTL4w/WorkAgentive](https://github.com/BTL4w/WorkAgentive).

The Orchestrator and work Specialists start their prompts with the shared
[Global Instructions](ai/src/work_management_ai/agents/shared/global_instructions.md),
followed by role and task instructions. Retrieve uses a short web research
prompt and bounded source highlights across model steps. In conversation, the
assistant introduces itself as WorkAgentive and describes the capabilities
available to the user in the current session.

The Orchestrator fits the current run and prior turns into a shared limit of
48 history items, 64 references, and a UTF-8 byte budget that reserves room for
the prompt and tool schemas. The byte budget uses the manifest's input limit,
or the remaining input tokens when the run enforces an aggregate token allowance.
When any limit is reached, it compacts the oldest completed context reads.
The compact view keeps call IDs, core facts, and up to four context references
per read. It marks omitted source text and additional references. The full
observations and workflow receipts remain in the canonical journal.

The current run takes priority. The worker sends the newest prior turns that
fit as complete user/verified-answer pairs, after rechecking access and
retention. The prompt indicates when earlier turns fall outside the window.
The worker returns `HISTORY_LIMIT` when required current context still cannot fit.

The conversation tool loop asks the model for Markdown replies and streams text
when answer previews are enabled. Tool calls use their typed argument schemas.
The runtime publishes replies and verified tool results using the existing chat
response blocks.

The [Orchestrator v2 manifest](ai/src/work_management_ai/agents/orchestrator/agent.v2.yaml)
allows `get_agent_capabilities@1`, `delegate_agent@2`, `explore_projects@1`,
`read_project_context@1`, and `read_actor_context@1` from the first model step.
The runtime filters this set by permissions and backend readiness, and only
offers delegation when a Specialist is eligible. Skill loading and schedule
preview are disabled in this manifest.

The native tool loop can run up to four independent context and capability
reads from one model response. Each call is charged individually against the
run budget and has its own authorization checks and durable receipt. The next
model request includes the results in call order. Delegation and operations
that change run state are requested individually.

An unknown tool name or invalid arguments reject the full batch before execution.
The next model request includes a `tool_result` for each call ID. Argument
errors include declared field paths and validation codes. The model can retry
with fresh call IDs within the turn's repair and model request limits.

When a Specialist needs clarification without a pending workflow, its question
is returned in the tool result. The Orchestrator can check available context
in the same turn and ask the user a focused question if information is still
missing.

The worker enables Retrieve when `APP_RETRIEVAL_ENABLED` and
`APP_RETRIEVAL_CORE_EXIT_VERIFIED` are true and the configured retrieval provider
is ready. New agent manifests can omit `activation_phase`. Existing manifests
retain it as metadata so persisted version fingerprints stay valid.

New Orchestrator tool-loop turns for organizations in
`orchestrator_investigation_organizations` use Work Intelligence `1.5.0` when
its release verifies. A failed package check falls back to `1.3.1`. Other
organizations retain `1.2.0`. Saved turns retain their original pins. The
optional investigation skill requires an approved `work-investigation-v2`
policy for the organization.

Work chooses reads and their order from the delegated goal and observations.
It can recall earlier evidence, follow individual paths or inspect visible
dependencies and blockers across a project. Both endpoints of each dependency
must be visible to the actor. The model declares the sources needed for its
answer and whether coverage must be exhaustive. The runtime checks those reads,
scope and pagination before returning verified records to the Orchestrator.
These checks cannot detect every omission in the model's interpretation.
A completed read-only Work 1.5 result can carry up to 32 KiB.

Each Work 1.5 investigation shares 512,000 tokens across all model inputs and
outputs. Before dispatch the runtime reserves a conservative input estimate
based on serialized bytes and limits output to the remaining balance or 8,000
tokens per request, whichever is smaller. Reported usage replaces the
reservation. Missing usage consumes the reservation unless the provider
rejected the request for rate limiting. Each investigation still has five
model attempts, eight tool calls including verification, and 90 seconds.
Provider context limits and parent turn limits still apply.

To exercise the specialist with synthetic project records and a configured
provider, run `python -m pytest -m live_provider tests/test_work_live_provider.py`
from `backend` in its environment. This opt-in test makes paid model calls.

Risk has two execution paths. The worker calls
[RiskAssessmentAgent](ai/src/work_management_ai/agents/risk/assessment.py)
once per claimed assessment job. The model proposes a task review priority
from 0 to 100 or abstains, ranks source IDs and suggests next steps. The
application renders observations from the selected facts, validates the
judgment, assigns the band and checks the snapshot again before storage.
The score measures review priority. No probability of delay is estimated.
The assessment request still has a 12,000-byte input limit, 1,500 output
tokens and a 20-second timeout. Stored judgments keep their v1 public shape.
Deploy readers accepting both prompt versions before enabling the v2 worker.
Existing assessments stay in place until refreshed or invalidated.

Chat delegates only read-only explanations. Asking for an explanation
cannot enqueue an assessment. Managers can use Refresh on the task panel.
New Orchestrator tool-loop turns pin Risk `1.2.0`. Risk can follow up to
three links from a Task to its predecessors in the same delegation. It
rechecks the root assessment and every cited predecessor before returning the
dependency path and open blockers. The root assessment remains the source of
its score and planning review. The delegation allows up to five model attempts
and eight reads, including verification. Saved Risk `1.1.0` pins can resume.

With Adaptive Planning skills and Retrieve enabled, new Orchestrator tool-loop
turns can pin Planning `2.3.0`. When the user requests public guidance, Planning
can call `retrieve_evidence` within the same delegation and use the verified
excerpts in a follow-up decision. The lookup uses a topic quoted from the
original user message and permits one public search with up to three excerpts.
Any published guidance appears in a cited conversation card. Source evidence
stays in the conversation, outside the durable planning draft.

New tool-loop delegations pin Retrieve `1.2.0`. The specialist reads the
original user message and can refine a search or read selected pages over
five model attempts. The backend checks queries and filters for protected
workspace data. Page reads require a URL from the original message or a
search result saved for the same run. Each provider request has up to eight
seconds within the original 40-second run deadline.

On OpenRouter, a Retrieve step with web tools submits its typed final response
through an internal function. The gateway validates the response and returns
it to Retrieve for verification. If validation fails, the repair step receives
the field names and validation rules without the rejected arguments. When the
read budget is exhausted, Retrieve and Work Intelligence use strict JSON Schema
response formatting without tool declarations. `deepseek/deepseek-v4.1-flash-1017`
on `sail-research/fp4` supports this format with previous tool results in the
request. To check both final-step schemas against your configured endpoint with
synthetic evidence, run the hosted probes from `ai/`.

```bash
RUN_SPECIALIST_FINAL_HOSTED_PILOT=1 uv run --locked python -m pytest -q -m live_provider \
  tests/test_orchestrator_tool_loop_hosted.py -k final_without_tools
```

The Orchestrator tool loop publishes a source card from the verified Retrieve
result. The conversation stores source references and resolves them against
current permissions when it displays the card. When several cards share a
message, source displays fit within the conversation's payload limit.

Retrieve keeps each Exa search snippet intact when it fits the remaining model
budget. For a page, it ranks passages locally with BM25 using the search query
that surfaced the URL and the original request. It sends up to three passages
of up to 1,000 characters each with their offsets into the original snapshot.
It also caps each passage by its encoded size so three passages from a
multibyte page can fit the evidence budget. If a search snippet cannot fit
whole, Retrieve can send a shorter relevant excerpt and mark the omission.
The source URL can still be used for a page read.

Runtime checks the retained snapshots before publishing grounded claims or
returning verified evidence alone. The Orchestrator receives source metadata
with a grounded summary and bounded source excerpts for an evidence-only result.
On worker reclaim, the specialist restores settled calls from receipts and
retains charges for uncertain provider work.
Retrieve `1.0.0` and `1.1.0` continue to replay through their pinned workflow.
Apply the Retrieve budget and interval recovery migrations before starting
updated workers.

Approved Skill resources are verified against their declared UTF-8 byte size
and SHA-256 digest. Skill results use the same 64 KiB persisted session payload
envelope as other session data.

Orchestrator v2 records provider-reported input and output tokens without
using them to admit model calls. The provider's context and generation limits
still apply. The runtime continues to enforce model, tool and handoff counts,
segment deadlines and time budgets. Apply the token-usage migration before
starting updated workers.

## Current implementation

Status as of **2026-10-06**, after Phase 5 Task 9 (`6487ca1`):

| Area | Available capabilities |
| --- | --- |
| Manual work management | Session login, organization roles, tenant-scoped Projects/Tasks, assignment, status transitions and My Tasks. |
| Planning and Assistant | Vietnamese/English conversation UI, structured planning proposals, goals, milestones, weekly plans, dependencies, acceptance criteria and exact-version approval. |
| People and assignment | Skills, capacity, leave, Project Team, deterministic candidate ranking and explicit assignment. |
| Progress and risk | Owner-confirmed Daily Updates, original evidence, evidence-support assessments, blockers, stored AI risk assessments and replan proposals. |
| Reports and feedback | Daily/weekly immutable metric snapshots, verified AI narratives, edit/reject/publish, publication history and feedback tied to exact versions. |
| Chat and automation | Report/status cards; daily-summary schedules with optional Manager-review narrative drafts from the exact committed summary. |

Phase 5 **Tasks 1–9 are implemented and pushed**. Phase 5 and the Core MVP Exit
Gate remain open. The next task is **Task 10**.

| Remaining Phase 5 task | Deliverable |
| --- | --- |
| 10 — Actual outcomes and review rates | Verified business outcomes linked to feedback; ACCEPT/EDIT/REJECT rates using distinct terminal generations. |
| 11 — Evaluation dataset curation | Permission-safe, deduplicated, reviewed and immutable versioned datasets with separate GOLDEN/HELD_OUT splits. |
| 12 — Bilingual measured evaluation | Reporting golden cases and measured safety/correctness gates integrated into `make eval`. |
| 13 — Admin evaluation runs | Tenant-scoped evaluation API/jobs and minimal Admin status UI. |
| 14 — AI payload retention | Inventory and purge of raw context/redacted traces, expired-checkpoint guards and preserved business history. |
| 15 — Core MVP closure | Vietnamese/English end-to-end flows, provider-disabled fallback and Definition of Done evidence. |

The current `make eval` runs Phase 2–4 suites. Reporting evaluation datasets,
Admin evaluation runs and the complete retention purge are remaining work;
configured retention limits alone do not mean the purge pipeline is implemented.
Calendar, Qdrant, GraphRAG, Kubernetes/Jenkins/GKE, model training and self-hosted
inference belong to later activated tracks.

## Repository structure

```text
frontend/          Next.js, React, TypeScript and bilingual product UI
backend/app/       FastAPI, domain/application services and database adapters
backend/alembic/   PostgreSQL migrations, tenant constraints and RLS
backend/tests/     Unit, API, database and integration tests
ai/                Model Gateway, Agent Runtime, agents, skills and evaluators
frontend/e2e/      Playwright browser flows
compose.yaml       Local PostgreSQL, API, frontend and worker containers
PLAN.md            Phase order, scope, activation gates and Definition of Done
```

The backend is a modular monolith with one worker importing the same backend/AI
packages. The AI package is a code boundary within that runtime. Current agents
include Orchestrator, Work Intelligence, Planning, Assignment, Daily Update,
Risk and Reporting. Agent manifests, budgets, tool allowlists, verification and
current tenant/role checks constrain their execution.

## Project documentation

- [Execution rules](AGENTS.md)
- [Implementation sequence and exit gates](PLAN.md)
- [Product intent and long-term architecture](AI_Native_Work_Management_System_Description.md)

`PLAN.md`, the system description and planning/runbook artifacts under `docs/`
are currently local documents excluded from Git and may not be present in a
fresh clone. The links above refer to the canonical working checkout. In the canonical working checkout, Phase 5 details are
in `docs/superpowers/plans/2026-10-04-phase-5-management-report-feedback-evaluation.md`
and `docs/runbooks/phase5-reports.md`.

## Accepted local environment

Run Codex and all repository commands inside Ubuntu WSL2 from the Linux-native
checkout:

```bash
cd ~/code/ai-native-work-management
```

Windows PowerShell is reserved for host-level backup or WSL management. Keeping
the repository on the WSL filesystem avoids the `/mnt/c` filesystem overhead for
Git, uv, pnpm, Next.js and test tooling.

Prerequisites in Ubuntu are GNU Make, Linux `uv`, Node.js 24 managed by `nvm`,
Python 3.13 (managed by uv), Corepack from that Node installation, and Docker
Desktop with WSL integration enabled for the Ubuntu distro. The verified Node runtime is `v24.18.1`.

In a fresh Ubuntu shell, activate the Linux Node runtime and Corepack before
running repository commands:

```bash
source ~/.nvm/nvm.sh
nvm install 24
nvm alias default 24
nvm use 24
corepack enable
command -v node
command -v corepack
node --version
node -p process.platform
```

The two executable paths must resolve to the active `nvm` Node 24 installation,
and `process.platform` must report `linux`.

Do not copy or reuse `backend/.venv`, `ai/.venv` or `frontend/node_modules` from
a Windows checkout. Recreate these directories inside Ubuntu from the committed
lockfiles.

The stable repository commands are:

```bash
make dev
make bootstrap
make lint
make typecheck
make ai-typecheck
make test
make ai-test
make migration-check
make eval
```

## One-command local development

From the repository root, create local configuration files if they do not
already exist, then prepare the database:

```bash
test -f .env || cp .env.example .env
test -f backend/.env || cp backend/.env.example backend/.env
make bootstrap
```

`make bootstrap` installs locked backend/frontend dependencies, starts PostgreSQL,
applies migrations and idempotently seeds demo accounts. The seed output includes
`organization=<uuid>`. For the local mock-AI demo, set these values in
`backend/.env`, replacing the organization placeholder with that real UUID:

```dotenv
APP_AI_PROVIDER=mock
APP_REPORTING_TIMEZONE=Asia/Ho_Chi_Minh
APP_WORKER_ORGANIZATION_IDS='["<organization-uuid-from-seed>"]'
```

Then start development:

```bash
make dev
```

`make` is an alias through the default `dev` target. It prepares the environment
and runs FastAPI, Next.js and the worker in parallel. An empty worker organization
list leaves the worker idle; queued AI jobs and summary deliveries need a
configured tenant scope. Host API/worker processes read `backend/.env`; root
`.env` configures Compose. Use the same provider and reporting timezone for API
and worker. Stop the foreground dev servers with `Ctrl+C`; stop PostgreSQL with:

```bash
make down
```

Demo accounts all use the local-only password `WorkDemo123!`:

| Persona | Email |
| --- | --- |
| Admin | `admin@example.test` |
| Manager | `manager@example.test` |
| Employee | `employee@example.test` |

## AI providers and manual fallback

| Provider | Purpose |
| --- | --- |
| `disabled` | Default configuration; exercise manual flows and explicit AI-unavailable behavior. |
| `mock` | Deterministic local demos and automated tests, with no provider credentials. |
| `openai` | Hosted calls through the Model Gateway; requires `APP_AI_MODEL` and `APP_OPENAI_API_KEY` in the ignored environment configuration. |
| `openrouter` | Hosted calls through OpenRouter; requires `APP_AI_MODEL` and `OPENROUTER_API_KEY`. Leave `APP_OPENROUTER_ENDPOINT` empty for automatic routing among available endpoints that support the configured model and request constraints. Set a slug only for explicit endpoint pinning. |

`APP_AI_SMALLER_LLM_MODEL` selects the model for lightweight tasks such as
conversation titles. It uses `APP_AI_PROVIDER` and its credentials. OpenAI
defaults to `gpt-4o-mini`. On OpenRouter, set a catalog model ID to enable the
smaller LLM. OpenRouter routes it independently of the main model's endpoint
pin. When the smaller LLM is unavailable, titles use a local fallback.
`APP_AI_TITLE_MODEL` remains an environment alias for existing deployments.

Set `APP_OPENROUTER_REASONING_BY_POLICY` to a JSON object to opt into reasoning
for selected model requests. Adaptive Planning intake, draft generation,
revision and assessment use `structured_proposal_only`. Legacy Orchestrator
planning and synthesis use `structured_reasoning`. Work Intelligence uses
`native_tool_calling`, as does Orchestrator V2 when tools are available or it
has collected tool results. Retrieve uses `grounded_web_synthesis`.

```dotenv
APP_OPENROUTER_REASONING_BY_POLICY='{"structured_proposal_only":"low","structured_reasoning":"low","native_tool_calling":"low","grounded_web_synthesis":"low"}'
```

Use `on` for the endpoint default, `off` to disable reasoning, or an effort the
endpoint supports from `minimal`, `low`, `medium`, `high`, `xhigh` and `max`.
Unlisted policies and lightweight requests such as titles run with reasoning
off. The pinned `deepseek/deepseek-v4.1-flash-1017` model on `sail-research/fp4`
can keep reasoning enabled when replaying tool calls and results, including
during final synthesis. Requests use `exclude: true` to keep provider reasoning
text out of the tool history. Other routes disable reasoning when replaying
native tool calls. Reasoning can consume part of the existing output-token budget.

Set `APP_AI_MODEL_CONTEXT_WINDOWS` to a JSON object mapping `provider:model` to the
context limit published for that model and endpoint. The chat ring divides the
latest measured input plus output tokens by that limit. An unconfigured model
still shows its measured counts in the tooltip.

The v16 investigation worker can also measure native text requests locally.
The calibrated route uses OpenRouter, `deepseek/deepseek-v4.1-flash-1017`,
`sail-research/fp4`, low reasoning for `native_tool_calling`, and a window of
1,048,576 tokens under the exact key `openrouter:deepseek/deepseek-v4.1-flash-1017`.
Put the [pinned tokenizer and chat template](ai/evaluations/t17/T10.md)
in the directory named by `APP_AI_DEEPSEEK_ASSETS`. Compose mounts this
directory read-only and defaults to `~/.cache/workagentive/deepseek-v4.1-flash-1017`.
A worker outside Compose needs the explicit directory. The worker checks both
file digests locally. Missing assets or an unmatched route keep the byte bound.
See the [offline checkout comparison](ai/evaluations/skills/work-1.5-sao-mai-history-baseline.md).

Manual Project/Task, assignment, Daily Update and metrics-only report flows remain
available with AI disabled. The worker is still needed for background in-app
summary delivery. Mock results verify workflow behavior; they do not measure
hosted-model quality.

Before creating a dated proposal, Planning checks the goal and asks for a
calendar start date when the brief does not establish one. The answer in chat
resumes the same request. The workflow checks the start date against the user's
text and verifies that it matches the Project and its first Week.
Planning also asks about material gaps in the schedule or prerequisites before
submitting a new proposal for approval. Task effort remains an estimate.
The Assistant can start a new proposal from a brief before a Project exists.
When Adaptive Planning and public web retrieval are enabled, Planning can call
Retrieve 1.2 on a public topic authorized in the current turn. Retrieve can refine
the query using terms from that topic and read pages returned by its own searches.
The adaptive draft worker receives the verified findings and revalidates their
source bindings before using them. Drafts can cite those bindings in their work
breakdown and review checkpoints.
When asked for a prompt to paste, it returns the wording for the requested task.
When live preview is enabled, the assistant keeps the streamed introduction in
the conversation when Planning accepts a workflow. The question or proposal
appears separately when Planning returns it.

### Work Skill trial policy

Work 1.4 trials are off by default. Only the test environment accepts
`APP_ORCHESTRATOR_SKILL_DEMO_RELEASE` (`work-forced-v1` or `work-auto-v1`).
The server setting, existing v16 organization and role checks, and tenant
policy must all allow the same release. Missing or inconsistent policy keeps
new turns on the existing driver. This setting controls release pinning.
It does not enable automatic Skill selection.

After migrating to `0062_skill_decisions`, use the internal
`PostgreSQLSkillPolicy.configure` operation with an active organization
administrator. Set `expected_revision=0` to create a row or use the current
revision of that exact organization and ref for changes. Each successful
change records the operator, reason code and new state in the audit table.
On conflict, inspect the latest state before deciding whether to change it.

* Set `admit_new=False` to pause admission. Existing turns keep their pins.
* Set `blocked=True` to revoke a ref or supply `blocked_digests` to replace
  the set of revoked SHA-256 fingerprints. Omitted blocks stay in force.
  Restore permission explicitly after review.
* The worker rechecks permission when it resumes and before it publishes.
  Work checks access to newly read records before the next model request,
  tool call or answer. If access cannot be verified, the worker withholds
  the answer. Trial turns have no streaming preview. Revocation cannot
  undo an action that already committed.

### Adaptive Work trial

Apply migration `0063_work_adaptive_recovery` before admitting
`work-investigation-v3` through the tenant Skill policy. Keep the demo setting
unset for this release. Work 1.6 can use more of the remaining run budget
after a productive read group. The run limit and per-item Risk charges stay
in force. The migration extends the existing Work recovery guard to 1.6
and retains 1.4 support. To roll back, stop new v3 admissions and let pinned
v3 jobs finish before removing the worker package or downgrading the guard.
See the [trial results](ai/evaluations/skills/work-t5x-results.md).

### Goal progress trial

Work 1.7 is opt-in through the tenant release `work-investigation-v4`.
Apply `0064_work_goal_recovery` before granting admission. The run pool
is 24 tool calls for v4 and remains 12 for earlier releases. Work checks
goal progress against the last successful reads before crossing 20,
including reserved Risk verification. A handoff consumes one run slot.
See the [trial checks and rollback](ai/evaluations/skills/work-t5y-results.md).

New Work 1.7 turns use Orchestrator v16 by default. Keep
`APP_ORCHESTRATOR_GROUNDED_ORGANIZATIONS='[]'` on both the API and worker
while the [T9 evaluation](ai/evaluations/skills/work-t9-release.md) blocks
wider rollout. For a v17 demo, configure the same JSON array of approved
organization UUIDs on both services and reload them. Existing admission
and permission checks still apply. To roll back new turns, remove the UUID
from both services and reload. Keep support for pinned v17 runs until they finish.

### Work Skill recovery and diagnostics

For Work 1.4, 1.6 and 1.7, the worker records one decision per organization, child run,
operation and catalog fingerprint in `skill_decisions`. The forced release
selects the pinned investigation Skill. The auto release records an empty
selection with `SELECTION_DISABLED` until the selector is enabled. Neither
release makes a model call for selection.

* A new worker can reclaim a selection before a model attempt or reuse a
  settled decision. It rechecks permissions and reloads verified package
  bytes under the original child budget. A load has one `skill_invocations`
  receipt across retries.
* Inspect `skill_decisions.requests` to see which Skill digests fit in each
  model request. An empty map means the request omitted guidance. Match
  `operation_id` with the run's `orchestration_usage` entry. A
  `DISPATCHING` entry alone cannot establish provider delivery. Token and
  cost fields reflect reported usage when available. The trace excludes
  the prompt, Skill text and model output.
* Work keeps intermediate observations in memory. If a worker loses them
  after reserving a model or tool call and there is no committed child
  result, recovery stops with `SKILL_ATTEMPT_UNCERTAIN`. The reservation
  stays charged. A committed child result still requires current access.

## Local authentication API

After `make` has started the application, log in and store the HttpOnly session
cookie in a temporary cookie jar:

```bash
curl -i -c /tmp/work-management.cookies \
  -H 'Content-Type: application/json' \
  -d '{"email":"manager@example.test","password":"WorkDemo123!"}' \
  http://localhost:8000/api/v1/auth/login
```

Resolve the current authenticated actor, then revoke the session:

```bash
curl -b /tmp/work-management.cookies http://localhost:8000/api/v1/me
curl -i -X POST -b /tmp/work-management.cookies \
  http://localhost:8000/api/v1/auth/logout
```

The cookie contains an opaque random credential and an organization locator.
PostgreSQL stores only the token's SHA-256 hash. The organization value is not
trusted as authorization: the token must resolve to an active membership inside
the same RLS tenant context.

The browser-facing login page is `http://localhost:3000/login`. Browser API calls
use the same-origin `/api/v1` path, which Next.js proxies to FastAPI. Configure a
different backend origin with `API_ORIGIN` when necessary.

## Organization settings

Administrators can open **Organization Settings** from the Workspace account area
at any time. Workspace access starts at sign-in. The profile supports an optional
organization type, multiple business domains and main activities, and optional
description, size, website, and HTTPS logo URL. Business domains and activities
accept both suggested and custom labels.

The first confirmation saves the suggested or edited region and work calendar
together. Profile edits can be saved independently. Administrators can read the
full configuration at `GET /api/v1/organization/current/setup` and update selected
groups at `PATCH /api/v1/organization/current/setup` with the current
`expected_revision`. Migration `0057c_organization_profile` copies legacy
`industry` values into `industries` and synchronizes writes from legacy API
processes during an upgrade. The legacy `PUT` contract remains available.

The backend's `OrganizationCalendarService` reads a confirmed calendar at a single
configuration revision. It can list up to 31 local dates, calculate working
duration across up to 366 local dates, and shift a date by up to 366 working days
with a 1,095-day scan limit. A dated override takes precedence over a holiday and
the weekly schedule. The service uses the organization's time zone and returns
explicit errors for pending setup and missing holiday coverage.

## Project API

With a Manager or Admin session in the cookie jar, create and inspect a Project:

```bash
curl -i -b /tmp/work-management.cookies \
  -H 'Content-Type: application/json' \
  -H 'Idempotency-Key: project-create-demo-001' \
  -d '{"name":"Customer onboarding","description":"Standardize onboarding"}' \
  http://localhost:8000/api/v1/projects

curl -b /tmp/work-management.cookies \
  http://localhost:8000/api/v1/projects
```

`POST /api/v1/projects` and `PATCH /api/v1/projects/{project_id}` require an
`Idempotency-Key` of 16–128 characters. Updates also require the current version
as `If-Match: "<version>"`; Project responses expose the matching `ETag`.
Manager/Admin can read all Projects in their tenant. Employees see only Projects
that contain a Task assigned to them.

## Task and member APIs

Manager/Admin can list assignable members, create an assigned Task and manage it
through the fixed Phase 1 workflow:

```bash
curl -b /tmp/work-management.cookies http://localhost:8000/api/v1/members

curl -i -b /tmp/work-management.cookies \
  -H 'Content-Type: application/json' \
  -H 'Idempotency-Key: task-create-demo-001' \
  -d '{"project_id":"<project-uuid>","title":"Collect documents","assignee_membership_id":"<membership-uuid>","due_date":"2026-10-15"}' \
  http://localhost:8000/api/v1/tasks
```

Task updates and status transitions require `If-Match` plus an idempotency key.
Employees use `/api/v1/my-tasks`, see only their assigned Tasks, and may perform
only the documented `TO_DO ↔ IN_PROGRESS ↔ DONE` edges on those Tasks.

## Local PostgreSQL

Prerequisite: Docker Desktop with WSL integration enabled for this distro.

Start only PostgreSQL and wait for its health check:

```bash
make db-up
docker compose ps postgres
```

Verify the database and Alembic connection:

```bash
docker compose exec -T postgres \
  psql -U work_management -d work_management -c "select current_database(), current_user;"

cd backend
uv run alembic upgrade head
uv run alembic current --check-heads
RUN_POSTGRES_INTEGRATION=1 uv run pytest -m integration
```

Stop the container without deleting local database data:

```bash
docker compose down
```

The default credentials are local demonstration values only. Override them in
the ignored root `.env` file when needed, and update `APP_DATABASE_URL` in
`backend/.env` to match when running API/worker processes on the host. Do not use
`docker compose down -v` unless deleting the local database volume is intentional.

## Frontend development

Prerequisites:

- Node.js 24 LTS
- Corepack

Run the frontend:

```bash
cd frontend
corepack pnpm@10 install --frozen-lockfile
corepack pnpm@10 dev
```

Development uses Next.js with Webpack because Turbopack's first route compilation
can exceed the memory available to this WSL setup. On `/mnt/c`, the first compile
can still take tens of seconds due to Windows/WSL filesystem I/O; later requests
are cached. Keeping the repository on the WSL Linux filesystem gives a faster dev
loop.

Frontend quality checks:

```bash
cd frontend
corepack pnpm@10 lint
corepack pnpm@10 typecheck
corepack pnpm@10 test
corepack pnpm@10 build
```

Root commands include `make lint`, `make typecheck`, `make test` and
`make migration-check`.

For the browser acceptance test, install Playwright Chromium and its Ubuntu
runtime dependencies once:

```bash
cd frontend
corepack pnpm@10 exec playwright install chromium
sudo corepack pnpm@10 exec playwright install-deps chromium
```

Then run the production-build E2E flow from the repository root with mock AI and
the reporting timezone expected by the fixtures:

```bash
APP_AI_PROVIDER=mock APP_REPORTING_TIMEZONE=Asia/Ho_Chi_Minh make test-e2e
```

The command recreates a dedicated `work_management_e2e` database, then uses
isolated ports `3100` and `8100` plus `.next-e2e`. It neither mutates the normal
local database nor stops/reuses a development server on ports `3000`/`8000`.

The default Playwright worker starts through `tests.e2e_worker`. With mock AI,
`frontend/e2e/fixtures/report-chat.ts` supplies the browser and worker with the
same per-run project names, messages and typed report intents. The tests check
the previous calendar week, read-only status and access controls against the
real services. Evaluating language understanding requires a separate live run.

## Backend development

The backend owns authentication, authorization, business invariants, transaction
boundaries, tenant-scoped APIs, audit/outbox records, reporting and feedback.
SQLAlchemy and Alembic manage PostgreSQL persistence and row-level security.
Migration `0061_specialist_skill_policy` adds tenant policy and audit history.
`0062_skill_decisions` adds trial decisions and worker recovery.
`0063_work_adaptive_recovery` extends recovery to Work 1.6.
`0064_work_goal_recovery` adds Work 1.7 to the same guard. Run
`uv run alembic heads` from `backend/` to see the current head.

Prerequisite: install [uv](https://docs.astral.sh/uv/).

Run the backend:

```bash
cd backend
make up
```

Database commands from `backend/`:

```bash
make migrate
make seed
make migration-check
```

FastAPI runs at `http://localhost:8000`; its development API documentation is at
`http://localhost:8000/docs`.

Backend quality checks:

```bash
cd backend
make lint
make format-check
make typecheck
make test
make test-integration
uv run alembic heads
```

## Reports and daily-summary narrative

Managers/Admins can open a Project → Reports/Báo cáo to generate a daily or weekly
report. Deterministic metrics persist immediately in an immutable snapshot;
optional AI generation runs asynchronously through the Orchestrator and Reporting
Agent. The UI exposes queued/running/review/unavailable states. Edit, reject or
review and publish the exact narrative version. Metrics-only publication remains
available independently of AI generation.

Assistant requests can prepare a report or return verified read-only Project
status. Cards expose captured metrics, sources and limitations, with links to the
full report. Ambiguous Project references require clarification.

In Project → Daily summaries/Tổng hợp hằng ngày, configure timezone, weekdays,
cutoff and recipients. Enable **Create an AI narrative draft/Tạo bản nháp diễn giải
AI**, preview and confirm. The default mode is `NONE`; omission preserves the
current mode. Changes apply to the next window and do not backfill old windows.

The primary digest is delivered once per window, including when AI fails. Its
optional `DAILY_SUMMARY` report uses that exact committed snapshot, with a
separate review/publication link for authorized Managers. `included_*` metrics
are partial subtotals of included digest items, not full Project totals. Create a
fresh ordinary report for full-scope metrics. Employees receive only `OWN_WORK`
summary projections, without the Project report link or raw narrative.

## Local containers

The existing Compose stack can run the API, frontend and worker alongside
PostgreSQL:

```bash
make containers-build
make containers-config-check
make containers-up
```

For this mode, set `APP_AI_PROVIDER`, `APP_REPORTING_TIMEZONE` and
`APP_WORKER_ORGANIZATION_IDS` in the root `.env`. `make containers-up` applies
migrations and seeds the demo through the API startup command. Obtain the tenant
UUID from its seed log and configure the worker scope; recreate the services
with `make containers-up` after changing configuration. Evidence originals use
the private `evidence_data` volume shared by API and worker.

Stop the containers while retaining volumes:

```bash
make containers-down
```

Host development and the container stack use the same default ports. Run one
mode at a time. Local Compose is a development environment, separate from the
Post-MVP deployment track.

## Verification

Run the repository checks from the root:

```bash
make lint
make -C backend format-check
make -C ai format-check
make typecheck
make ai-typecheck
make test
make ai-test
make migration-check
make eval
```

`make migration-check` applies migrations, checks the Alembic head/schema drift
and runs the PostgreSQL integration suite. `make test` runs backend/default and
frontend tests; `make ai-test` also proves the AI package in its isolated locked
environment.

For focused reporting browser checks, prepare the disposable database and build:

```bash
make e2e-db-reset
API_ORIGIN=http://127.0.0.1:8100 NEXT_DIST_DIR=.next-e2e corepack pnpm@10 --dir frontend build:e2e
APP_AI_PROVIDER=mock APP_REPORTING_TIMEZONE=Asia/Ho_Chi_Minh corepack pnpm@10 --dir frontend test:e2e e2e/report-schedule-flow.spec.ts --workers=1
APP_AI_PROVIDER=disabled APP_REPORTING_TIMEZONE=Asia/Ho_Chi_Minh corepack pnpm@10 --dir frontend test:e2e e2e/report-schedule-flow.spec.ts --workers=1
```

Task 9 verification recorded on 2026-10-06: 1,030 backend/default tests, 333
PostgreSQL integration tests, 256 frontend tests and 350 isolated AI tests passed.
Lint, formatting, type checks, migration head `0037` and schema-drift checks
passed. Scheduled-report browser flows passed in Vietnamese and English with
both mock and disabled providers. These are Task 9 results; full Core MVP closure,
Phase 5 evaluation gates and hosted-provider quality remain pending.
