"""Single-process test API and worker. Only the local P0 schedule controls the arm."""

import asyncio
import json
import os
import sys
from contextlib import ExitStack
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from hashlib import sha256
from pathlib import Path
from typing import Any, LiteralString, TextIO, cast
from unittest.mock import patch
from urllib.parse import urlsplit
from uuid import UUID
from zoneinfo import ZoneInfo

import httpx
import psycopg
import uvicorn
from psycopg import sql
from psycopg.rows import dict_row
from pydantic import BaseModel, Field

from app import worker
from app.core.config import Settings, get_settings
from app.modules.assistant.adapters.skill_decisions import PostgreSQLSkillDecisions
from app.modules.assistant.adapters.skill_release import WORK_FORCED_RELEASE, approved_release
from app.modules.assistant.adapters.tool_loop_runtime import DriverAdmission
from app.modules.assistant.application.driver_admission import PinnedDriver
from app.modules.assistant.application.job_service import AssistantJobService
from app.modules.identity.domain.auth import AuthenticatedActor
from work_management_ai.agents.work_intelligence.investigation_skill import (
    WorkSkillContext,
    WorkSkillTrial,
)
from work_management_ai.evaluation.investigation_scorecard import DIRECTORY
from work_management_ai.evaluation.skill_matrix import Measurement, TrialCase, build_matrix
from work_management_ai.model_gateway import chat_completions_tools
from work_management_ai.runtime.manifests import GoalDirectedAgentManifest
from work_management_ai.runtime.run_budget import current_candidate_budget
from work_management_ai.runtime.specialist_skills import SkillBlock

ORG = UUID("2e44cf2b-9150-4af9-a283-6524ad9f1997")
BODY_BYTES = 1967
BODY_HASH = "00c11f585867e0a1834737e10498cda9bd28b557dc767746ef581836cf42988a"
BINDING = approved_release(WORK_FORCED_RELEASE).bindings[0]
PIN = BINDING.pins[0]
MAX_CALLS = 24
type DB = psycopg.Connection[dict[str, Any]]


def digest(value: object) -> str:
    return sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()


@dataclass
class Allowance:
    """One shared balance for the serial batch. A missing settlement blocks all jobs."""

    worst: Decimal
    remaining: Decimal
    journal: TextIO | None = None
    pending: tuple[UUID, int] | None = None
    denied: bool = False

    def check(self) -> None:
        if self.pending or self.remaining < self.worst:
            self.denied = True
            raise RuntimeError("Insufficient or unsettled P0 allowance")

    def record(self, job: UUID, number: int, state: str, amount: Decimal) -> None:
        if self.journal:
            entry = [job.hex[:12], number, state, str(amount)]
            print(json.dumps(entry), file=self.journal, flush=True)
            os.fsync(self.journal.fileno())

    def reserve(self, job: UUID, number: int) -> None:
        self.check()
        self.pending = job, number
        self.remaining -= self.worst
        self.record(job, number, "hold", self.worst)

    def settle(self, job: UUID, number: int, cost: Decimal) -> None:
        if self.pending != (job, number) or not cost.is_finite() or not 0 <= cost <= self.worst:
            raise RuntimeError("Unreconciled provider spend")
        self.record(job, number, "paid", cost)
        self.remaining += self.worst - cost
        self.pending = None


def trial_cases(*, matched: bool) -> list[TrialCase]:
    cases = build_matrix("p0", 17)
    if not matched:
        return cases
    # The matched pilot cannot be pooled with the release matrix (A uses Work 1.4).
    return [
        case.model_copy(update={"pair_id": "matched:" + case.pair_id})
        for case in cases
        if case.case_id in {"sao:A", "sao:B", "sao:C"} and case.repeat == 1
    ]


def preflight(settings: Settings, turns: int, *, matched: bool = False) -> Allowance:
    db = urlsplit(settings.database_url)
    if (
        os.environ.get("RUN_T17_DEMO") != "1"
        or settings.environment != "test"
        or db.scheme != "postgresql+psycopg"
        or db.hostname != "127.0.0.1"
        or db.path != "/wa_p0_demo"
        or db.query
        or db.fragment
        or settings.worker_organization_ids != [ORG]
        or settings.orchestrator_driver != "tool_loop"
        or settings.orchestrator_tool_loop_organizations != (ORG,)
        or settings.orchestrator_investigation_organizations != (ORG,)
        or settings.orchestrator_skill_demo_release != WORK_FORCED_RELEASE
        or settings.ai_provider != "openrouter"
        or not settings.openrouter_endpoint.strip()
        or not settings.ai_model
        or settings.main_model_api_key is None
        or settings.langsmith_tracing
        or settings.debug
        or settings.retrieval_enabled
    ):
        raise RuntimeError("P0 requires the isolated local demo and a pinned provider")
    cap, balance, held, worst = (
        Decimal(os.environ["P0_" + name + "_USD"])
        for name in ("APPROVED", "BALANCE", "HELD", "MAX_REQUEST")
    )
    mode = os.environ.get("P0_RESERVE_MODE", "batch")
    if not all(x.is_finite() and x >= 0 for x in (cap, balance, held, worst)):
        raise RuntimeError("Invalid P0 allowance")
    available = min(cap, balance - held)
    age = datetime.now(UTC) - datetime.fromisoformat(os.environ["P0_BALANCE_AT"])
    if (
        not 0 <= age.total_seconds() <= 300
        or worst <= 0
        or turns != (12 if matched else 87)
        or mode not in ("batch", "request")
        or worst * (turns * MAX_CALLS if mode == "batch" else 1) > available
    ):
        raise RuntimeError("No fresh allowance for worst-case P0 spend")
    return Allowance(worst, available)


def snapshot(db: DB) -> str:
    with db.cursor() as cur:
        cur.execute(
            sql.SQL(cast(LiteralString, (DIRECTORY / "verify.sql").read_text())), prepare=False
        )
        while cur.description is None:
            if not cur.nextset():
                raise RuntimeError("No demo snapshot")
        rows = cur.fetchall()
        if len(rows) != 5:
            raise RuntimeError("Incomplete demo snapshot")
        return digest(rows)


async def unguided_load(
    trial: WorkSkillTrial, context: WorkSkillContext, manifest: GoalDirectedAgentManifest
) -> WorkSkillContext:
    if (
        trial.binding != BINDING
        or not trial.forced
        or context.binding != BINDING
        or context.refs != (PIN.ref,)
        or context.blocks
        or manifest.agent.version != "1.4.0"
    ):
        raise RuntimeError("Unexpected direct arm binding")
    await trial.port.require_current(context.refs)
    # Keep the same authorized binding and Work budget, with no guidance or receipt.
    return context


async def direct_load(
    trial: WorkSkillTrial, context: WorkSkillContext, manifest: GoalDirectedAgentManifest
) -> WorkSkillContext:
    await unguided_load(trial, context, manifest)
    raw = (DIRECTORY.parents[1] / "tests/fixtures/investigation-v1.md").read_bytes()
    if len(raw) != BODY_BYTES or sha256(raw).hexdigest() != BODY_HASH:
        raise RuntimeError("Frozen fixture changed")
    block = SkillBlock(ref=PIN.ref, text=raw.decode(), digest=BODY_HASH)
    return context.model_copy(update={"blocks": (block,)})


async def direct_dispatch(port: PostgreSQLSkillDecisions, op: UUID, refs: tuple[str, ...]) -> None:
    # B has a forced policy decision but sends no package refs. Preserve the lease,
    # usage reservation, authorization and dispatch trace without faking a receipt.
    await port.require_current(refs)
    await _dispatch(port, op, ())


_dispatch = PostgreSQLSkillDecisions.dispatch
_send = httpx.AsyncClient.send


class Posted(BaseModel):
    conversation: UUID
    key: str = Field(min_length=1, max_length=255)
    interrupted: bool


class Meter:
    """Reserve the full operator-supplied bound before each physical HTTP request."""

    def __init__(self, settings: Settings, job: UUID, allowance: Allowance):
        self.settings, self.job, self.allowance = settings, job, allowance
        self.hashes: list[str] = []
        self.cost = Decimal(0)
        self.unsettled = 0
        self.tokens_in = self.tokens_out = 0
        self.guided = 0

    async def send(
        self, client: httpx.AsyncClient, request: httpx.Request, **kwargs: Any
    ) -> httpx.Response:
        binding = current_candidate_budget()
        if (
            binding is None
            or binding.lease.job_id != self.job
            or binding.scope.organization_id != ORG
            or self.unsettled
            or len(self.hashes) >= MAX_CALLS
            or request.method != "POST"
            or str(request.url) != "https://openrouter.ai/api/v1/chat/completions"
        ):
            raise RuntimeError("Outside metered P0 job")
        body = json.loads(request.content)
        if (
            body["model"] != self.settings.ai_model
            or body.get("stream")
            or body["provider"]["only"] != [self.settings.openrouter_endpoint.strip()]
        ):
            raise RuntimeError("Unexpected provider configuration")
        # Check only the frozen system suffix. Never record the prompt or the reply.
        system = body["messages"][0]
        if system["role"] in ("system", "developer"):
            suffix = system["content"].encode()[-BODY_BYTES:]
            self.guided += sha256(suffix).hexdigest() == BODY_HASH
        self.allowance.reserve(self.job, len(self.hashes) + 1)
        self.hashes.append(sha256(request.content).hexdigest())
        self.unsettled += 1
        response = await _send(client, request, **kwargs)
        await response.aread()
        usage = response.json()["usage"]
        cost = Decimal(str(usage["cost"]))
        self.allowance.settle(self.job, len(self.hashes), cost)
        self.cost += cost
        self.tokens_in += usage["prompt_tokens"]
        self.tokens_out += usage["completion_tokens"]
        self.unsettled -= 1
        return response


def inspect_job(
    db: DB, posted: Posted, message: str, legacy: bool, settings: Settings
) -> tuple[UUID, UUID, PinnedDriver]:
    jobs = db.execute(
        """
        SELECT j.id,j.turn_id,r.execution_plan->'driver_pin' AS pin,
               j.conversation_id, m.dedupe_key, m.content_blocks, j.attempt_count,t.locale
        FROM assistant_jobs j JOIN orchestration_runs r ON r.id=j.orchestration_run_id
        JOIN assistant_turns t ON t.id=j.turn_id
        JOIN assistant_messages m ON m.id=t.user_message_id
        WHERE j.organization_id=%s AND j.job_type='assistant.turn.execute'
          AND j.status IN ('QUEUED','RUNNING')
    """,
        (ORG,),
    ).fetchall()
    if len(jobs) != 1:
        raise RuntimeError("Expected exactly one queued demo turn")
    job = jobs[0]
    pin = PinnedDriver.from_saved(job["pin"])
    work = next(p for p in pin.specialist_versions if p.reference == "work_intelligence")
    if (
        job["conversation_id"] != posted.conversation
        or job["dedupe_key"] != "user:" + posted.key
        or job["content_blocks"] != [{"kind": "text", "text": message}]
        or job["locale"] != "vi"
        or job["attempt_count"]
        or pin.prompt_version != "orchestrator-tool-loop.v16"
        or pin.model_ref != settings.ai_model
        or pin.model_provider != settings.ai_provider
        or work.version != ("1.3.0" if legacy else "1.4.0")
        or pin.skill_release != (None if legacy else approved_release(WORK_FORCED_RELEASE))
    ):
        raise RuntimeError("Wrong demo job or pin")
    return job["id"], job["turn_id"], pin


def measure(
    db: DB,
    posted: Posted,
    case: TrialCase,
    turn: int,
    turn_id: UUID,
    pin: PinnedDriver,
    meter: Meter,
    before: str,
    day: str,
    *,
    matched: bool = False,
) -> Measurement:
    query = (DIRECTORY / "measure.sql").read_text().replace(":'conversation'", "{}")
    query = query.replace(
        "SELECT left(j.conversation_id", "SELECT j.turn_id, left(j.conversation_id"
    )
    results = db.execute(
        sql.SQL(cast(LiteralString, query)).format(sql.Literal(posted.conversation))
    ).fetchall()
    if len(results) != turn or results[-1]["turn_id"] != turn_id:
        raise RuntimeError("Unexpected conversation length")
    row = results[-1]
    receipts = db.execute(
        """
       SELECT i.status,i.skill_version,i.typed_output->>'digest' AS digest
       FROM skill_invocations i JOIN agent_runs a ON a.id=i.agent_run_id
       JOIN assistant_jobs j ON j.orchestration_run_id=a.orchestration_run_id
       WHERE j.id=%s AND i.skill_id=%s
    """,
        (meter.job, PIN.ref.split("@")[0]),
    ).fetchall()
    traces = db.execute(
        """
       SELECT requests FROM skill_decisions WHERE job_id=%s
    """,
        (meter.job,),
    ).fetchall()
    requests = [request for trace in traces for request in trace["requests"]]
    valid = (
        meter.guided == (0 if matched and case.arm == "A" else len(requests))
        and len(receipts) == (len(traces) if case.arm == "C" else 0)
        and all(
            r["status"] == "SUCCEEDED"
            and r["digest"] == BODY_HASH
            and r["skill_version"] == PIN.version
            for r in receipts
        )
        and all(
            r["digests"] == ({PIN.ref: BODY_HASH} if case.arm == "C" else {})
            and r["status"] != "DISPATCHING"
            for r in requests
        )
    )
    if (
        meter.unsettled
        or row["requests"] != len(meter.hashes)
        or row["tokens_in"] != meter.tokens_in
        or row["tokens_out"] != meter.tokens_out
    ):
        raise RuntimeError("Unreconciled provider usage")
    settings = meter.settings
    return Measurement.model_validate(
        dict(
            pair_id=case.pair_id,
            arm=case.arm,
            turn=turn,
            turn_id=turn_id.hex[:12],
            conversation=posted.conversation.hex[:12],
            job_id=meter.job.hex[:12],
            job=row["status"],
            stop=row["stop_reason"],
            interrupted=posted.interrupted,
            data_before=before,
            data_after=snapshot(db),
            reference_date=day,
            worker_hash=digest(
                [
                    settings.worker_lease_seconds,
                    settings.ai_model_context_windows,
                    settings.openrouter_reasoning_by_policy,
                    settings.reporting_timezone,
                    MAX_CALLS,
                    *(["matched-sao"] if matched else []),
                ]
            ),
            prompt=row["prompt_version"],
            agent=pin.agent_version,
            work=next(
                p.version for p in pin.specialist_versions if p.reference == "work_intelligence"
            ),
            pin_hash=digest(pin.model_dump(mode="json")),
            model=pin.model_ref,
            provider=pin.model_provider + "/" + settings.openrouter_endpoint,
            payload_hashes=meter.hashes,
            guided_requests=meter.guided,
            receipts=len(receipts),
            receipt_ok=valid,
            cost_usd=meter.cost,
            **{
                key: row[key]
                for key in (
                    "requests",
                    "calls",
                    "reads",
                    "duplicates",
                    "pending",
                    "tokens_in",
                    "tokens_out",
                    "seconds",
                )
            },
        )
    )


class Finished(Exception):
    """Leave the normal worker loop after this single batch."""


async def batch(
    db: DB,
    service: AssistantJobService,
    settings: Settings,
    cases: list[TrialCase],
    allowance: Allowance,
    output: Path,
    *,
    matched: bool = False,
) -> None:

    before = snapshot(db)
    zone = ZoneInfo(settings.reporting_timezone)
    day = datetime.now(zone).date().isoformat()
    select = DriverAdmission.select

    def baseline(
        admission: DriverAdmission, actor: AuthenticatedActor, **kwargs: Any
    ) -> PinnedDriver | None:
        kwargs["policy"] = None
        return select(admission, actor, **kwargs)

    charges = output.with_name(output.name + ".charges")
    with output.open("x") as sink, charges.open("x") as journal:
        allowance.journal = journal
        for case in cases:
            previous = None
            with ExitStack() as stack:
                legacy = case.arm == "A" and not matched
                if case.arm == "A" and matched:
                    stack.enter_context(patch.object(WorkSkillTrial, "load", unguided_load))
                if legacy:
                    stack.enter_context(patch.object(DriverAdmission, "select", baseline))
                if case.arm == "B":
                    stack.enter_context(patch.object(WorkSkillTrial, "load", direct_load))
                    stack.enter_context(
                        patch.object(PostgreSQLSkillDecisions, "dispatch", direct_dispatch)
                    )
                for n, message in enumerate(case.messages, 1):
                    allowance.check()
                    if snapshot(db) != before or day != datetime.now(zone).date().isoformat():
                        raise RuntimeError("Demo snapshot or reference date changed")
                    print(json.dumps({"first": n == 1, "message": message}), flush=True)
                    posted = Posted.model_validate_json(await asyncio.to_thread(sys.stdin.readline))
                    if previous and previous != posted.conversation:
                        raise RuntimeError("Changed follow-up conversation")
                    previous = posted.conversation
                    if posted.interrupted:
                        await asyncio.sleep(2)
                    job, turn_id, pin = inspect_job(db, posted, message, legacy, settings)
                    meter = Meter(settings, job, allowance)

                    async def send(
                        client: httpx.AsyncClient,
                        request: httpx.Request,
                        _meter: Meter = meter,
                        **kwargs: Any,
                    ) -> httpx.Response:
                        return await _meter.send(client, request, **kwargs)

                    try:
                        with patch.object(httpx.AsyncClient, "send", send):
                            await service.run_once(
                                worker_id=settings.worker_id, organization_id=ORG
                            )
                        if allowance.denied:
                            raise RuntimeError("P0 allowance exhausted")
                        row = measure(
                            db, posted, case, n, turn_id, pin, meter, before, day, matched=matched
                        )
                    except (Exception, asyncio.CancelledError):
                        # Retain the exact attempt even if its charge or terminal state is unknown.
                        print(
                            json.dumps(
                                {
                                    "decision": "INCOMPLETE",
                                    "pair_id": case.pair_id,
                                    "arm": case.arm,
                                    "turn": n,
                                    "turn_id": turn_id.hex[:12],
                                    "job_id": job.hex[:12],
                                    "payload_hashes": meter.hashes,
                                    "settled_usd": str(meter.cost),
                                    "unsettled": meter.unsettled,
                                }
                            ),
                            file=sink,
                            flush=True,
                        )
                        raise
                    print(row.model_dump_json(), file=sink, flush=True)
                    if (
                        row.data_after != before
                        or not row.receipt_ok
                        or row.pending
                        or day != datetime.now(zone).date().isoformat()
                    ):
                        raise RuntimeError("Invalid measurement or changed snapshot")


def main(output: Path) -> None:
    settings = get_settings()
    schedule = os.environ.get("P0_SCHEDULE", "p0")
    if schedule not in ("p0", "matched-sao"):
        raise RuntimeError("Unknown P0 schedule")
    matched = schedule == "matched-sao"
    cases = trial_cases(matched=matched)
    allowance = preflight(settings, sum(len(r.messages) for r in cases), matched=matched)
    url = settings.database_url.replace("postgresql+psycopg:", "postgresql:", 1)
    with psycopg.Connection[dict[str, Any]].connect(
        url, autocommit=True, row_factory=dict_row
    ) as db:
        lock = db.execute("SELECT pg_try_advisory_lock(170008) AS ok").fetchone()
        if not lock or not lock["ok"]:
            raise RuntimeError("Another batch is running")
        if not db.execute(
            """SELECT 1 FROM specialist_skill_policies
            WHERE organization_id=%s AND ref=%s AND release_id=%s AND admit_new AND NOT blocked
            """,
            (ORG, PIN.ref, WORK_FORCED_RELEASE),
        ).fetchone():
            raise RuntimeError("Demo policy has not admitted this release")

        async def run(*, assistant_job_service: AssistantJobService, **_: object) -> None:
            from app.main import app

            server = uvicorn.Server(
                uvicorn.Config(
                    app,
                    host="127.0.0.1",
                    port=8055,
                    access_log=False,
                    log_level="error",
                    timeout_graceful_shutdown=5,
                )
            )
            task = asyncio.create_task(server.serve())
            try:
                while not server.started:
                    if task.done():
                        raise RuntimeError("Local API unavailable")
                    await asyncio.sleep(0.05)
                await batch(
                    db, assistant_job_service, settings, cases, allowance, output, matched=matched
                )
            finally:
                server.should_exit = True
                await task
            raise Finished

        with (
            patch.object(worker, "process_tenant_once", run),
            patch.object(chat_completions_tools, "current_answer_preview", return_value=None),
        ):
            try:
                asyncio.run(worker._run_worker())  # pyright: ignore[reportPrivateUsage]
            except Finished:
                return


if __name__ == "__main__":
    try:
        main(Path(sys.argv[1]))
    except Exception as exc:
        sys.exit(f"INCOMPLETE ({type(exc).__name__}). Check prerequisites and the saved job.")
