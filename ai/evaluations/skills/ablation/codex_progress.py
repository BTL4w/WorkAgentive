"""Isolated Codex protocol experiment on fixed synthetic data. Never used for routing."""

import argparse
import asyncio
import json
import os
import tempfile
import time
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from work_management_ai.model_gateway.tool_contracts import ToolCall, ToolItem, validate_history

MODELS = ("gpt-6-luna", "gpt-6.1-terra", "gpt-6.2-sol")
COUNTS = {"A": (6, 8), "B": (9, 15), "C": (8, 20), "D": (7, 10)}
CASES = {
    "ab": ("So sánh tiến độ dự án A và B.", ("A", "B")),
    "cd": ("So sánh tiến độ dự án C và D.", ("C", "D")),
    "ba": ("So sánh tiến độ dự án B và A.", ("B", "A")),
    "none": ("Giải thích cách tính tỷ lệ hoàn thành. Không tra cứu dự án.", ()),
}
BASE = "Synthetic progress comparison. Use only supplied data."
READS = "Read each requested project once. Request independent reads together in one response."


class Strict(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")


Project = Literal["A", "B", "C", "D"]


class Read(Strict):
    project: Project


class Batch(Strict):
    projects: list[Project] = Field(min_length=1, max_length=2)


class Plan(Strict):
    reads: list[Read] = Field(max_length=2)


class Answer(Strict):
    first_pct: int
    second_pct: int
    gap_points: int


TOOL = {
    "type": "function",
    "name": "get_progress",
    "description": "Read completed and total task counts for one project. Read-only. "
    "Do not use for other metrics.",
    "inputSchema": Read.model_json_schema(),
}


BATCH_TOOL = {
    "type": "function",
    "name": "get_project_progress",
    "description": "Read completed and total task counts keyed by project. "
    "Include all requested projects in one call, at most two distinct IDs. "
    "Read-only. Do not use for other metrics.",
    "inputSchema": Batch.model_json_schema(),
}


def check_reads(projects: list[str], seen: set[str]) -> None:
    if len(seen) + len(projects) > 2:
        raise ValueError("read budget exhausted")
    if len(set(projects)) != len(projects) or seen.intersection(projects):
        raise ValueError("duplicate read")


class Fixture:
    """A bounded fake data source. Delay simulates independent I/O, never model latency."""

    def __init__(self, delay_ms: int = 0) -> None:
        self.delay_ms = delay_ms
        self.seen: set[str] = set()
        self.events: list[tuple[str, int]] = []
        self.start = time.monotonic()

    def record(self, label: str) -> None:
        self.events.append((label, round((time.monotonic() - self.start) * 1000)))

    async def read(self, call: ToolCall) -> ToolItem:
        if call.name != TOOL["name"]:
            raise ValueError("unexpected tool")
        key = Read.model_validate(call.arguments).project
        check_reads([key], self.seen)
        self.seen.add(key)
        self.record(f"start:{key}")
        await asyncio.sleep(self.delay_ms / 1000)
        done, total = COUNTS[key]
        self.record(f"end:{key}")
        return ToolItem(
            kind="tool_result", call_id=call.call_id, content={"completed": done, "total": total}
        )


async def execute(plan: Plan, fixture: Fixture) -> dict[str, ToolItem]:
    # Only this synthetic fixture has a single read operation. No application services.
    calls = [
        ToolCall(call_id=f"read-{i}", name="get_progress", arguments=r.model_dump())
        for i, r in enumerate(plan.reads)
    ]
    check_reads([r.project for r in plan.reads], fixture.seen)
    items = [ToolItem(kind="tool_call", call=c) for c in calls]
    async with asyncio.TaskGroup() as group:
        tasks = [group.create_task(fixture.read(c)) for c in calls]
    by_id = {t.result().call_id: t.result() for t in tasks}
    results = [by_id[c.call_id] for c in calls]
    validate_history(tuple(items + results))
    return {str(c.arguments["project"]): by_id[c.call_id] for c in calls}


class Counts(Strict):
    completed: int = Field(ge=0)
    total: int = Field(gt=0)


class Comparison(Strict):
    percentages: dict[str, int]
    gap_points: int


def compare(results: dict[str, ToolItem]) -> Comparison:
    # Project identity survives a different read order. Fixtures use integral percentages.
    percentages: dict[str, int] = {}
    for project, item in results.items():
        counts = Counts.model_validate(item.content)
        percentages[project] = 100 * counts.completed // counts.total
    a, b = percentages.values()
    return Comparison(percentages=percentages, gap_points=abs(a - b))


def check_route(route: dict[str, Any], model: str) -> None:
    if (
        model not in MODELS
        or route["model"] != model
        or route["modelProvider"] != "openai"
        or route["isolatedDynamicTools"] is not True
        or route["serviceTier"] != "default"
    ):
        raise ValueError("unexpected Codex route")


async def run(
    proc: asyncio.subprocess.Process, model: str, case: str, mode: str, delay_ms: int = 0
) -> dict[str, Any]:
    reader, writer = proc.stdout, proc.stdin
    assert reader and writer

    def send(**message: Any) -> None:
        writer.write(json.dumps(message).encode() + b"\n")

    async def receive() -> dict[str, Any]:
        line = await reader.readline()
        if not line:
            raise RuntimeError("Codex closed stdout")
        msg = json.loads(line)
        if "error" in msg or msg.get("method") == "error":
            error = msg.get("error") or msg["params"]["error"]
            code = error.get("codexErrorInfo", error.get("code"))
            if not isinstance(code, (int, str)):
                code = "unknown"
            raise RuntimeError(f"Codex request failed ({code})")
        if msg.get("method") in ("model/rerouted", "thread/compacted"):
            raise RuntimeError("Codex request failed or changed route")
        if "id" in msg and "method" in msg and msg["method"] != "item/tool/call":
            raise RuntimeError("unexpected server request")
        return msg

    async def request(seq: int, method: str, **params: Any) -> dict[str, Any]:
        send(id=seq, method=method, params=params)
        while True:
            msg = await receive()
            if "id" in msg:
                if msg["id"] != seq or "method" in msg:
                    raise RuntimeError("unexpected RPC response")
                return msg["result"]

    await request(
        1,
        "initialize",
        clientInfo={"name": "workagentive_eval", "version": "1"},
        capabilities={"experimentalApi": True},
    )
    send(method="initialized")
    account = (await request(2, "account/read", refreshToken=False))["account"]
    if not account or account["type"] != "chatgpt":
        raise RuntimeError("ChatGPT sign-in required")

    prompt, pair = CASES[case]
    native = mode in ("native", "batch")
    if (not pair and native) or mode not in ("native", "plan", "batch"):
        raise ValueError("unsupported trial")
    instructions = READS + (
        " Calculate both percentages in question order and the absolute percentage point gap."
        if native
        else " Propose the required progress reads. Return an empty list if unnecessary."
    )
    tool = BATCH_TOOL if mode == "batch" else TOOL
    route = await request(
        3,
        "thread/start",
        ephemeral=True,
        isolatedDynamicTools=True,
        model=model,
        modelProvider="openai",
        allowProviderModelFallback=False,
        serviceTier=None,
        environments=[],
        selectedCapabilityRoots=[],
        dynamicTools=[tool] if native else [],
        baseInstructions=BASE,
        developerInstructions=instructions,
    )
    check_route(route, model)
    tid = route["thread"]["id"]
    fixture = Fixture(delay_ms)
    send(
        id=4,
        method="turn/start",
        params=dict(
            threadId=tid,
            effort="low",
            serviceTier=None,
            input=[dict(type="text", text=prompt)],
            outputSchema=(Answer if native else Plan).model_json_schema(),
        ),
    )
    ids: set[str] = set()
    reads: list[str] = []
    usage: list[dict[str, int]] = []
    final = ""

    async def respond(mid: int | str, call: ToolCall, projects: list[Project]) -> None:
        if mode == "batch":
            results = await execute(Plan(reads=[Read(project=p) for p in projects]), fixture)
            content = {key: item.content for key, item in results.items()}
        else:
            content = (await fixture.read(call)).content
        fixture.record("reply:" + ",".join(projects))
        send(
            id=mid,
            result={
                "success": True,
                "contentItems": [{"type": "inputText", "text": json.dumps(content)}],
            },
        )

    async with asyncio.TaskGroup() as group:
        while True:
            message = await receive()
            method = message.get("method")
            data = message.get("params", {})
            if data.get("threadId", tid) != tid:
                raise ValueError("unexpected thread")
            if method == "item/tool/call":
                if not native or data["callId"] in ids or data.get("namespace"):
                    raise ValueError("unexpected call")
                call = ToolCall.model_validate(
                    {
                        "call_id": data["callId"],
                        "name": data["tool"],
                        "arguments": data["arguments"],
                    },
                    strict=True,
                )
                ids.add(call.call_id)
                if call.name != tool["name"] or (mode == "batch" and len(ids) > 1):
                    raise ValueError("unexpected operation")
                projects: list[Project] = (
                    Batch.model_validate(call.arguments).projects
                    if mode == "batch"
                    else [Read.model_validate(call.arguments).project]
                )
                check_reads(list(projects), set(reads))
                reads.extend(projects)
                fixture.record("call:" + ",".join(projects))
                group.create_task(respond(message["id"], call, projects))
            elif method == "thread/tokenUsage/updated":
                total = data["tokenUsage"]["total"]
                if not usage or total != usage[-1]:
                    usage.append(total)
                if len(usage) > {"native": 3, "batch": 2, "plan": 1}[mode]:
                    raise ValueError("step budget exceeded")
            elif method == "item/completed" and data["item"]["type"] == "agentMessage":
                final = data["item"]["text"]
            elif method == "turn/completed":
                if data["turn"]["status"] != "completed" or not usage or not final:
                    raise ValueError("incomplete trial")
                break

    if native:
        answer = Answer.model_validate_json(final)
    else:
        plan = Plan.model_validate_json(final)
        reads = [r.project for r in plan.reads]
        results = await execute(plan, fixture)
        answer = compare(results) if len(results) == 2 else None
    return dict(
        model=model,
        case=case,
        mode=mode,
        reads=reads,
        answer=answer.model_dump() if answer else None,
        steps=len(usage),
        seconds=round(time.monotonic() - fixture.start, 3),
        delay_ms=delay_ms,
        events=fixture.events,
        usage=usage[-1],
    )


async def trial(model: str, case: str, mode: str, delay_ms: int = 0) -> dict[str, Any]:
    env = {
        k: os.environ[k]
        for k in ("HOME", "PATH", "CODEX_HOME", "LANG", "XDG_RUNTIME_DIR")
        if k in os.environ
    }
    with tempfile.TemporaryDirectory() as work:
        proc = await asyncio.create_subprocess_exec(
            "codex",
            "app-server",
            "--stdio",
            "--forced-login-method",
            "chatgpt",
            cwd=work,
            env=env,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL,
            limit=1024 * 1024,
        )
        try:
            async with asyncio.timeout(40):
                return await run(proc, model, case, mode, delay_ms)
        finally:
            if proc.returncode is None:
                proc.kill()
            await proc.wait()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", choices=MODELS, required=True, help="Consumes Codex usage")
    parser.add_argument("case", choices=CASES)
    parser.add_argument("mode", choices=["native", "plan", "batch"])
    parser.add_argument("--delay-ms", type=int, default=0, choices=(0, 500, 1000))
    args = parser.parse_args()
    print(json.dumps(asyncio.run(trial(args.live, args.case, args.mode, args.delay_ms))))
