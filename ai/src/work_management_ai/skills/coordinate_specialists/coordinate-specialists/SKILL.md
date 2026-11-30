---
name: coordinate-specialists
description: Use when a request needs several Specialist capabilities or a Specialist action depends on an earlier result, such as a plan adjustment conditional on verified overload. Covers findings, drafts, and proposals for review.
---

# Coordinate Specialists

Break the user's objective into deliverables and identify which results gate the next decision. Skip this workflow for self-contained requests or work one Specialist can complete in full.

Choose from the Specialists currently offered. Use `get_agent_capabilities` when the summary leaves a material question about scope, prerequisites, or side effects. Take independent steps in any useful order within the current budget. Start a dependent step only after its prerequisite is verified.

Send each Specialist one bounded handoff with `delegate_agent`. Set `agent_id` to the eligible Specialist and `objective` to the requested subgoal. Supply only current runtime-issued `context_ref_ids` relevant to that subgoal. Carry the user's limits and review requirements in `constraints` and state the deliverable and useful evidence in `expected_result`. Let the Specialist choose its method.

After each result, check what it covers, its sources, and whether it applies to the same entity, period, and revision. Reuse verified findings that still apply. If evidence is missing, partial, stale, or conflicting, resolve the gap through an admitted read when available. Keep dependent work pending while the gap remains. For example, a plan proposal conditional on overload requires a verified workload result for the selected project and period that actually exceeds capacity.

Use canonical receipts and waits to distinguish completed findings, editable drafts, and proposals awaiting review. Leave approval and execution to the authorized workflow. After a timeout or repeated wake, use the current receipt to establish what already happened before considering another handoff. If an outcome is uncertain, preserve the verified results and report the uncertainty.

Stop when the objective is covered, a verified wait takes over, a consequential decision requires input, or the available access and budget permit only a partial result. Give the user one response that states what is ready, what remains open, and any source or decision that matters.
