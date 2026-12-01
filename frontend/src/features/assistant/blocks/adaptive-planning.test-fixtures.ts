export const adaptiveDraftId = "11111111-1111-4111-8111-111111111111";
export const adaptiveRunId = "22222222-2222-4222-8222-222222222222";
export const adaptiveProposalId = "33333333-3333-4333-8333-333333333333";
const deliverableId = "44444444-4444-4444-8444-444444444444";
export const selectedTaskId = "55555555-5555-4555-8555-555555555555";
export const remainingTaskId = "66666666-6666-4666-8666-666666666666";
const criterionId = "77777777-7777-4777-8777-777777777777";
export const draftFingerprint = "a".repeat(64);
const criterion = {
  id: criterionId,
  statement: "The course is accessible from a public URL",
  verification: "Open the URL while signed out",
  requiredness: "REQUIRED",
};
const objective = "Launch an accessible English course";
const objectiveField = { value: objective, status: "USER_STATED", source_refs: ["message:1"] };
const task = {
  parent_id: deliverableId,
  kind: "TASK",
  title: "Publish course",
  maturity: "DETAILED",
  acceptance_criteria: [{ ...criterion, source_refs: ["message:1"] }],
};
export const adaptiveDraft = {
  draft_id: adaptiveDraftId,
  workflow_run_id: adaptiveRunId,
  draft_version: 2,
  current_version: 2,
  fingerprint: draftFingerprint,
  can_prepare: true,
  suggested_anchor_date: "2026-12-15",
  question: null,
  validation: { findings: [] },
  versions: {},
  change_summary: null,
  content: {
    schema_version: "planning-draft.v2",
    objective: objectiveField,
    horizon_days: 21,
    scope_in: [objectiveField],
    scope_out: [],
    success_criteria: [],
    deliverables: [{
      id: deliverableId,
      title: "Public course",
      expected_outcome: objectiveField,
      requiredness: "REQUIRED",
      acceptance_criteria: [],
    }],
    work_items: [
      { ...task, plan_item_id: selectedTaskId, schedule: { start_day: 0, end_day: 2 } },
      { ...task, plan_item_id: remainingTaskId, title: "Evaluate the pilot", maturity: "CONCEPT", acceptance_criteria: [] },
    ],
    dependencies: [],
    milestones: [],
    assumptions: [],
    constraints: [],
    review_checkpoints: [],
  },
};
export const adaptiveDraftBlock = {
  kind: "planning_draft" as const,
  workflow_run_id: adaptiveRunId,
  draft_id: adaptiveDraftId,
  draft_version: 2,
  summary: objective,
  state: "DRAFT_AVAILABLE" as const,
  conflicts: [],
};
export const adaptiveProposal = {
  proposal_id: adaptiveProposalId,
  workflow_run_id: adaptiveRunId,
  version: 3,
  current_version: 3,
  content: {
    project: { title: "English course", description: null, start_date: "2026-12-15", due_date: null },
    goal: { title: "Launch the course", description: null, expected_outcomes: [], target_date: null },
    milestones: [],
    tasks: [],
    dependencies: [],
    assumptions: [],
  },
  creator_type: "AI_SYSTEM",
  planning_review: {
    schema_version: "planning-review.v1",
    binding: { draft_id: adaptiveDraftId, draft_version: 2, fingerprint: draftFingerprint },
    scope: { horizon_days: 21, selected_item_ids: null, project_id: null },
    calendar_anchor: "2026-12-15",
    timezone: "Asia/Ho_Chi_Minh",
    outline: {
      objective,
      scope_in: ["Public launch"],
      scope_out: ["Corporate training"],
      success_criteria: [criterion],
      deliverables: [{
        id: deliverableId,
        title: "Public course",
        expected_outcome: objective,
        requiredness: "REQUIRED",
        condition: null,
        acceptance_criteria: [],
      }],
      work_items: [
        { id: selectedTaskId, parent_id: deliverableId, kind: "TASK", title: "Publish course", maturity: "DETAILED", acceptance_criteria: [] },
        { id: remainingTaskId, parent_id: deliverableId, kind: "TASK", title: "Evaluate the pilot", maturity: "CONCEPT", acceptance_criteria: [] },
      ],
      milestones: [],
      dependencies: [],
      review_checkpoints: [],
    },
    eligibility: [
      { item_id: selectedTaskId, status: "ELIGIBLE", reasons: [] },
      { item_id: remainingTaskId, status: "INELIGIBLE", reasons: ["OUTSIDE_HORIZON"] },
    ],
    selected_item_ids: [selectedTaskId],
    remaining_item_ids: [remainingTaskId],
    selected_dates: [{ item_id: selectedTaskId, start_date: "2026-12-15", due_date: "2026-12-16" }],
    findings: [],
    applies_through: "2026-12-16",
    confirmed_constraint_ids: [],
    fingerprint: "b".repeat(64),
  },
};
export const adaptiveProposalBlock = {
  kind: "proposal" as const,
  workflow_run_id: adaptiveRunId,
  proposal_id: adaptiveProposalId,
  proposal_version: 3,
  approval_id: "88888888-8888-4888-8888-888888888888",
  read_only: false,
  error_codes: [],
};
