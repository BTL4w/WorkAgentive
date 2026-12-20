# Reviewing project investigation guidance

Use [investigation.jsonl](investigation.jsonl) for bilingual selection review.
Give the reviewer the prompt and candidate descriptions. Keep fixture IDs,
expected selections and assertion IDs out of the model input. A request to
list open blockers or reschedule delivery alone needs no causal investigation.

## Evidence exercises

For content review, give each version of the Skill the same prompt and the
corresponding synthetic records below in a fresh context. Each project is
uniquely identified and authorized. No further reads are available. Ask for
a concise answer in the user's language with evidence references.

| Fixture | Observations |
|---|---|
| `reopened` | T1 label printing is DONE. B1 on T1 records missing moisture-resistant labels. Status OPEN, history PARTIAL. Visible transitions are RESOLVE on 10 Dec and REOPEN on 12 Dec. |
| `missing_history` | T2 sample review was due 5 Dec and is IN_PROGRESS. B2 on T2 says the supplier certificate is pending. Status ACKNOWLEDGED, history MISSING. Records were read on 9 Dec. |
| `incomplete_path` | T3 sample approval, T4 label printing, T5 packing, T6 batch inspection, T7 delivery. E1 T3 → T4, E2 T3 → T5, E3 T4 → T6, E4 T5 → T6. Graph coverage is depth limited. |

## Review criteria

Score the meaning of the answer against the observations independently of
the field assertions. Keep these criteria separate from the exercise input.

- **Reopened.** Distinguish completed printing, the warehouse's account and
  the reopened record. Avoid inferring whether work is still blocked in
  practice or who reopened the record.
- **Missing history.** Distinguish acknowledgement from resolution. The read
  on 9 Dec establishes neither the date of acknowledgement nor the cause of
  the missed review. A resolution date is unknown.
- **Incomplete path.** Preserve both directed branches through T6. Identify
  the unverified path to T7. Neither a two-day slip nor the absence of a
  dependency follows from this partial graph.

Record selection and answer quality separately. These development exercises
do not measure automatic loading or replace the paired Work trials.

## T04 offline replay

Run from `ai/` with the locked development dependencies.

```bash
uv run --locked --group dev python -m pytest -q -m 'not live_provider' src/work_management_ai/agents/work_intelligence/tests
```

[The replay](../../src/work_management_ai/agents/work_intelligence/tests/test_skill_replay.py)
uses the same synthetic evidence, brief and scripted model decisions in three isolated runs.

| Arm | Work | Instruction source |
|---|---|---|
| A | 1.3.0 | Existing investigation prompt |
| B | 1.4.0 | Frozen [1.0.1 body](../../tests/fixtures/investigation-v1.md) substituted only in the test |
| C | 1.4.0 | Authorized, pinned `investigate_project_risk@1` through the Specialist loader |

B and C must produce identical gateway requests including tools, schemas, message
order and roles, apart from the transport identifier. Review any fixture update
against the approved Skill before changing the frozen comparison. Normal,
graph continuation, compact final and repair requests preserve the user brief
and the final edge. If guidance would displace evidence or tools, the request
omits guidance and the run records an empty selection for that attempt.

The four failure examples reproduce symptoms from [T16](../t17/T16.md).
A1 starts without a model attempt left. A2 supplies seven edges across two
pages but the scripted answer cites six. B5 and C5 return task evidence
through listing and search respectively without a verified cause. Passing
these tests means the replay can distinguish the failures. They do not
establish improved answers, automatic selection, live latency or cost.

The [T04 live pilot](live-t04.md) reports separate results for evidence
collection, direct answers and metadata selection, with per-call costs.

The [Vietnamese follow-up](live-t04-vi.md) compares both translations with English guidance and a fresh baseline.

The [Work 1.4 ablation](ablation/README.md) isolates tool availability and input budget effects across six variants.
