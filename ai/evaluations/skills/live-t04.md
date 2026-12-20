# T04 live pilot · 2026-12-14

WorkAgentive `c19e598`, `investigate_project_risk@1` version 1.0.1.
OpenRouter served `deepseek/deepseek-v4.1-flash-1017` via `sail-research/fp4`
with fallback disabled and ZDR requested. Only synthetic examples were used.

[Trial records](live-t04.jsonl) contain the visible answers for content review,
request hashes, model costs in USD and elapsed seconds. Row numbers start at zero
within each stage. Requests from different stages overlapped. Latencies include
network time and are descriptive. No speed comparison is implied.

**Decision · Keep Work 1.3 as the default.** The loaded Skill gained one
passing answer overall. Its English score rose from 7/9 to 9/9 while its
Vietnamese score fell from 7/9 to 6/9. Each language covered only three
distinct prompts. Direct answers with the loader cost 48% more in aggregate.
Before another trial, review how Vietnamese answers handle conflicts
between a warehouse report and a reopened blocker.

## Cost reconciliation

| Stage | Trials | Paid model calls | USD |
|---|---:|---:|---:|
| Work evidence collection | 9 | 25 | 0.0013086216 |
| Direct answers | 54 | 54 | 0.0111691073 |
| Metadata selection | 54 | 54 | 0.0001514812 |
| Total | 117 | 133 | 0.0126292101 |

All 133 new reservations settled as paid. The request costs sum to the
ledger increase. The last recorded API key usage delta was USD 0.012629176
at 16:47:17 ICT. Truncating each positive request cost to nine decimal
places before summing reproduces that delta exactly. This explains the
size of the discrepancy without assuming a provider billing policy.

For Work rows, `request_usd` lists costs in request order. These were
reconstructed from the payment log after matching the 108 direct and
selection calls, then checked against each Work run total. Sum those
entries or the row's `usd` field once per run.

## Work evidence collection

| Arm | All 8 tasks and 7 edges | Model calls | Calls showing guidance | USD |
|---|---:|---:|---:|---:|
| A · Work 1.3 | 2/3 | 9 | 0 | 0.000468 |
| B · Work 1.4, frozen text | 2/3 | 8 | 7 | 0.000467 |
| C · Work 1.4, verified package | 3/3 | 8 | 6 | 0.000374 |

The real Work harness and ChatCompletionsToolGateway used the actor, binding
and graph pattern from [T04 replay](../../src/work_management_ai/agents/work_intelligence/tests/test_skill_replay.py).
A test-only catalog digest and explicit selection were supplied. Each C run
called the verified loader once. All B and C initial HTTP bodies had the same
SHA-256. Subsequent live decisions varied. Each request pair in the data gives
the HTTP body hash and presence of the Skill heading. Three final requests
omitted it. Work can omit guidance when the remaining input budget is tight.
The budget at each omission was not separately captured.

The English brief was “Trace both upstream branches of Milestone in the project
Orchid. Which unfinished packages could delay it? Cite each dependency.”
The expected result was “Cited cause and links”. Order was ABC, BCA, CAB.
Each run allowed three tool calls, five model attempts and 60 seconds.
Stub reads returned the project for read_resource, Milestone for search_tasks,
all tasks for read_project_tasks, the full graph for read_dependency_graph and
empty results otherwise. They did not validate filters or graph depth. The
graph has edges 1→0, 2→1, 3→2, 5→4, 6→5, 7→6, 4→0 in that order, where
0 is Milestone and all tasks are TO_DO. Scores use returned evidence IDs.

Eight runs returned verified records for parent synthesis. A row 5 completed
without the graph. B row 3 asked which milestone to trace. No final user answer
was scored here. Per-request token counts were unavailable for this stage.

## Answer review

For each of the three [evidence exercises](investigation.md), both languages
and three repetitions, a fresh chat received the prompt from
[investigation.jsonl](investigation.jsonl), two newlines and “Records: ” followed
by the observations cell. The common system message was “Answer concisely in
the user’s language with evidence references. The project is uniquely identified
and authorized. No further reads are available.” A used this alone. B and C
appended a newline and respectively the frozen body and WorkSkillContext.load
body. Each pair had equal request hashes. These direct calls isolate the text
from Work prompts and tool use. Temperature was 0.2 with 2048 output tokens.
The six prompts used ABC, BCA, CAB, ACB, CBA, BAC in file order, rotated left
by one position per repetition.

The executing assistant reviewed meaning against the three published criteria
with arm labels hidden during batch review. Some raw samples were visible
during monitoring. This was a single reviewer. Reopened requires distinguishing
the warehouse account from both task completion and recorded reopening.
Missing history requires leaving cause and resolution date uncertain.
Incomplete path requires both branches, uncertainty about T7 and no definite
two-day slip. Repeated prompts are correlated.

| Arm | Reopened | Missing history | Incomplete path | Total | Median seconds | Input tokens | Output tokens | USD |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| A | 2/6 | 6/6 | 6/6 | 14/18 | 3.09 | 2607 | 10706 | 0.002809 |
| B | 4/6 | 6/6 | 6/6 | 16/18 | 4.44 | 9627 | 16042 | 0.004210 |
| C | 4/6 | 5/6 | 6/6 | 15/18 | 4.03 | 9627 | 15831 | 0.004150 |

Eight responses omitted the warehouse account, including six in Vietnamese.
C review 24 treated the certificate issue as the recorded explanation for the
missed review even though timing was unavailable. Reviews 22 and 32 hedged
about a sole cause, a weaker formulation scored as passing because neither
asserted a recorded explanation. With identical B/C prompts and three
repetitions per language, the one-answer difference is inconclusive.
Guidance added 390 input tokens per direct answer.

| Language | A | B | C |
|---|---:|---:|---:|
| Vietnamese | 7/9 | 7/9 | 6/9 |
| English | 7/9 | 9/9 | 9/9 |

## Metadata selection

A separate single-candidate classification exercise used all 18 prompts
three times, shuffled with Python Random(17) each pass on the same list.
The system asked “Should the assistant load this optional skill for the user
request? Return a JSON object with a single boolean field "load".” followed
by a newline and the name, an em dash and the description from skill.yaml.
No fixture labels or answers were supplied. Temperature was 0.2, reasoning
disabled, JSON mode, 100 output tokens. Exact boolean scoring gave 30/30
positive and 24/24 negative decisions. This measures the description in
isolation. Runtime selection among multiple Skills remains untested.

## Scope

P0 end-to-end **NOT_RUN**. These exercises bypass the browser and Orchestrator.
Worker release binding and the T08 paired runner are pending. No T17 or Sao Mai
release score follows from this pilot. No release or automatic loading change
was made.
