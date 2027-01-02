import { taskViewSchema } from "./task-layout";
import { workloadLayoutSchema } from "./workload-layout";
import { z } from "zod";
import {
  materializationScopeSchema,
  planningFingerprintSchema,
  planningVersionSchema,
} from "@/shared/api/planning-review";

const uuid = z.uuid();
const strict = <T extends z.ZodRawShape>(shape: T) => z.object(shape).strict();

export const textBlockSchema = strict({ kind: z.literal("text"), text: z.string() });
export const activityBlockSchema = strict({
  kind: z.literal("activity"),
  label_key: z.string(),
  status: z.enum(["PENDING", "RUNNING", "COMPLETED", "FAILED"]),
  agent_id: z.string().nullable().optional(),
  workflow_run_id: uuid.nullable().optional(),
});
const publicEvidenceSchema = strict({
  evidence_id: z.string(),
  resource_type: z.string(),
  resource_id: uuid,
  version: z.number().int().positive().nullable().optional(),
});
export const workEvidenceBlockSchema = strict({
  kind: z.literal("work_evidence"),
  summary: z.string(),
  evidence: z.array(publicEvidenceSchema),
});
function publicHttpUrl(value: string): boolean {
  try {
    const url = new URL(value);
    const host = url.hostname.toLowerCase();
    if (!/^https?:\/\//i.test(value) || value.trim() !== value || /[\s\u0000-\u001f\u007f]/.test(value) ||
      !["http:", "https:"].includes(url.protocol) || url.username || url.password || url.hash ||
      url.port || host === "localhost" || /\.(localhost|local|internal)$/.test(host)) return false;
    if (host.includes(":")) return /^\[?[23][0-9a-f]{3}:/.test(host) && !/^\[?2001:db8:/i.test(host);
    if (/^\d+\.\d+\.\d+\.\d+$/.test(host)) {
      const [a, b] = host.split(".").map(Number);
      if ([0, 10, 127].includes(a) || a >= 224 || (a === 169 && b === 254) ||
        (a === 172 && b >= 16 && b <= 31) || (a === 192 && b === 168) ||
        (a === 100 && b >= 64 && b <= 127)) return false;
    }
    return Boolean(host);
  } catch { return false; }
}

const retrievalClaimSchema = strict({
  text: z.string().min(1).max(3000), evidence_ids: z.array(uuid).min(1).max(8),
});
const retrievalSourceSchema = strict({
  evidence_id: uuid, title: z.string().min(1).max(500),
  canonical_url: z.string().min(1).max(2048).refine(publicHttpUrl),
  method: z.enum(["SEARCH_SNIPPET", "PAGE_CONTENT"]), excerpt: z.string().min(1).max(65536),
  published_at: z.iso.datetime({offset: true}).nullable().default(null),
  source_fetched_at: z.iso.datetime({offset: true}).nullable().default(null),
});
export const retrievalAnswerBlockSchema = strict({
  kind: z.literal("retrieval_answer"), schema_version: z.literal("1.0").default("1.0"),
  context_run_id: uuid,
  outcome: z.enum(["ANSWER_READY", "EVIDENCE_READY", "PARTIAL", "NOT_FOUND", "SOURCE_UNAVAILABLE", "DOCUMENTS_NOT_READY", "REJECTED"]),
  claims: z.array(retrievalClaimSchema).max(12).default([]),
  sources: z.array(retrievalSourceSchema).max(8).default([]),
  limitations: z.array(z.string().min(1).max(500)).max(16).default([]),
  observed_at: z.iso.datetime({offset: true}),
  availability: z.enum(["AVAILABLE", "EXPIRED", "UNAVAILABLE"]).default("AVAILABLE"),
}).superRefine((block, ctx) => {
  const ids = new Set(block.sources.map(source => source.evidence_id));
  const bad = ids.size !== block.sources.length || block.claims.some(claim => claim.evidence_ids.some(id => !ids.has(id))) ||
    (block.availability !== "AVAILABLE" && (block.claims.length > 0 || block.sources.length > 0)) ||
    (block.availability === "AVAILABLE" && ((block.outcome === "ANSWER_READY" && !block.claims.length) ||
      (block.outcome === "EVIDENCE_READY" && (!block.sources.length || block.claims.length > 0)) ||
      (!["ANSWER_READY", "PARTIAL"].includes(block.outcome) && block.claims.length > 0)));
  if (bad) ctx.addIssue({code: "custom", message: "Invalid retrieval evidence bindings"});
});

export const questionBlockSchema = strict({
  kind: z.literal("question"),
  question: z.string(),
  response_context: z.record(z.string(), z.unknown()),
});
export const capabilityUnavailableBlockSchema = strict({
  kind: z.literal("capability_unavailable"),
  capability: z.string(),
  message_key: z.string(),
});
export const planningRunBlockSchema = strict({
  kind: z.literal("planning_run"),
  workflow_run_id: uuid,
  status: z.string(),
});
export const planningDraftBlockSchema = strict({kind:z.literal("planning_draft"),workflow_run_id:uuid,draft_id:uuid,draft_version:z.number().int().positive(),summary:z.string(),state:z.enum(["DRAFT_AVAILABLE","CONFLICTED"]),conflicts:z.array(z.string()).default([])});
export const proposalBlockSchema = strict({
  kind: z.literal("proposal"),
  workflow_run_id: uuid,
  proposal_id: uuid,
  proposal_version: z.number().int().positive(),
  approval_id: uuid.nullable().optional(),
  state: z.string().nullable().optional(),
  can_approve: z.boolean().nullable().optional(),
  read_only: z.boolean().default(false),
  current_version: z.number().int().positive().nullable().optional(),
  error_codes: z.array(z.string()).default([]),
  manual_fallback: z.string().nullable().optional(),
});
export const decisionResultBlockSchema = strict({
  kind: z.literal("decision_result"),
  workflow_run_id: uuid,
  decision: z.enum(["APPROVE", "REJECT", "UNKNOWN"]),
  proposal_id: uuid,
  proposal_version: z.number().int().positive(),
  project_id: uuid.nullable().optional(),
  continue_team: z.boolean().default(false),
});
export const teamRecommendationBlockSchema = strict({
  kind: z.literal("team_recommendation"),
  project_id: uuid,
  recommendation_id: uuid,
  recommendation_version: z.number().int().positive(),
  status: z.enum(["PROPOSED", "APPROVED", "REJECTED", "STALE"]),
  explanation_status: z.enum(["NOT_REQUESTED", "AVAILABLE", "UNAVAILABLE"]),
});
export const teamDecisionResultBlockSchema = strict({
  kind: z.literal("team_decision_result"),
  recommendation_id: uuid,
  recommendation_version: z.number().int().positive(),
  decision: z.enum(["APPROVE", "REJECT"]),
});
export const assignmentResultBlockSchema = strict({
  kind: z.literal("assignment_result"),
  task_id: uuid,
  task_version: z.number().int().positive(),
  membership_id: uuid,
  warning_codes: z.array(z.string()).default([]),
});
export const dailySummaryBlockSchema = strict({
  kind:z.literal("daily_summary"), project_id:uuid, draft_id:uuid.nullable(),
  expected_version:z.number().int().nonnegative(),operation:z.enum(["CONFIGURE","PAUSE","RESUME"]),
  needs_manager_confirmation:z.literal(true),
});
export const dailyUpdateBlockSchema = strict({
 kind:z.literal("daily_update"),draft_id:uuid,draft_version:z.number().int().positive(),
 task_id:uuid,task_version:z.number().int().positive(),assessment_id:uuid.nullable().default(null),
 needs_owner_confirmation:z.literal(true),
});
export const riskBlockSchema = strict({
  kind: z.literal("risk"), task_id: uuid, fingerprint: z.string(),
  content: strict({
    task_id: uuid, task_version: z.number().int().positive(),
    risk_assessment_id: uuid.nullable(), version: z.number().int().positive(), fingerprint: z.string(),
    state: z.enum(["READY", "PENDING", "STALE", "UNAVAILABLE"]),
    score: z.string().nullable(), band: z.enum(["LOW", "MEDIUM", "HIGH"]).nullable(),
    scope: z.enum(["MANAGER", "OWN_WORK"]), rationale: z.string(),
    permitted_sources: z.array(strict({id:z.string(),kind:z.string(),values:z.record(z.string(),z.unknown())})),
    observations:z.array(strict({id:z.string(),text:z.string(),source_ids:z.array(z.string())})),
    explanation: strict({
      observation_explanations:z.array(strict({text:z.string(),observation_ids:z.array(z.string()),source_ids:z.array(z.string()),assertions:z.array(strict({source_id:z.string(),field:z.string(),value:z.union([z.string(),z.number(),z.boolean(),z.null()])}))})),
      limitations:z.array(z.string()), recommendations:z.array(z.string()), replan_requested:z.boolean(),
    }),
    limitations:z.array(z.string()), recommendations:z.array(z.string()),
    affected_week_ids:z.array(uuid), fallback:z.boolean(),
  }),
});
const reportSummary = {
 project_id:uuid,project_label:z.string().max(200),snapshot_id:uuid,snapshot_hash:z.string().regex(/^[a-f0-9]{64}$/),
 period_start:z.string().max(10),period_end:z.string().max(10),timezone:z.string().max(100),report_kind:z.enum(["DAILY","WEEKLY"]),captured_at:z.iso.datetime(),
 metrics:z.array(strict({key:z.string().max(256),value:z.string().nullable(),unit:z.string().max(32),state:z.enum(["KNOWN","PARTIAL","UNKNOWN","STALE","NOT_APPLICABLE"]),time_basis:z.string().max(64)})).max(6),
 sources:z.array(strict({resource_type:z.string().max(100),resource_id:uuid,version:z.number().int().positive()})).max(8),limitations:z.array(z.string()).max(10),
};
export const reportBlockSchema = strict({kind:z.literal("report"),context_run_id:z.uuid(),...reportSummary,report_id:uuid,report_version_id:uuid,generation_state:z.string().max(32),href:z.string().regex(/^\/\?project=[0-9a-f-]{36}&report=[0-9a-f-]{36}&version=[0-9a-f-]{36}$/),needs_manager_review:z.literal(true)});
export const projectStatusBlockSchema = strict({kind:z.literal("project_status"),...reportSummary,context_run_id:uuid,analysis:z.array(z.string()).max(3),analysis_state:z.enum(["VERIFIED","UNAVAILABLE"])});

export const safeErrorBlockSchema = strict({
  kind: z.literal("safe_error"),
  code: z.string(),
  message_key: z.string(),
  manual_fallback: z.string().nullable().optional(),
});

export const assistantBlockSchema = z.discriminatedUnion("kind", [
  textBlockSchema,
  activityBlockSchema,
  workEvidenceBlockSchema,
  retrievalAnswerBlockSchema,
  questionBlockSchema,
  capabilityUnavailableBlockSchema,
  planningRunBlockSchema,
  planningDraftBlockSchema,
  proposalBlockSchema,
  decisionResultBlockSchema,
  teamRecommendationBlockSchema,
  teamDecisionResultBlockSchema,
  assignmentResultBlockSchema,
  dailySummaryBlockSchema,
  dailyUpdateBlockSchema,
  riskBlockSchema,
  reportBlockSchema,
  projectStatusBlockSchema,
  safeErrorBlockSchema,
]);

export const conversationSchema = strict({
  id: uuid,
  locale: z.enum(["vi", "en"]),
  title: z.string().nullable(),
  status: z.string(),
  version: z.number().int().positive().default(1),
  is_pinned: z.boolean().default(false),
  last_message_sequence: z.number().int().nonnegative(),
  last_event_sequence: z.number().int().nonnegative(),
  created_at: z.iso.datetime(),
  updated_at: z.iso.datetime(),
});
export const weekMoveSchema = strict({
  id: uuid, project: z.string(), task: z.string(),
  source_week: z.number().int().positive(), target_week: z.number().int().positive(),
  source_before: z.number(), source_after: z.number(), source_capacity: z.number(),
  target_before: z.number(), target_after: z.number(), target_capacity: z.number(),
  due: z.iso.date().nullable(), expires_at: z.iso.datetime({ offset: true }),
  status: z.enum(["PENDING", "REJECTED", "REVISE", "EXPIRED", "STALE", "APPLIED"]),
  applied_version: z.number().int().positive().nullable(),
});
export type WeekMove = z.infer<typeof weekMoveSchema>;
export type DecideWeekMove = (id: string, action: "APPROVE" | "REJECT" | "REVISE") => Promise<WeekMove>;

const singleTransferSchema = weekMoveSchema.omit({
  task: true, source_week: true, target_week: true,
}).extend({
  week: z.number().int().positive(), task_title: z.string(),
  source: z.string(), target: z.string(), hours: z.number().int().positive(),
  skills: z.array(z.string()).min(1), due: z.iso.date(),
  open_links: z.number().int().nonnegative(), in_progress: z.boolean(),
});
const positive = z.number().int().positive();
const hours = z.number().int().nonnegative();
const maxTeamChanges = 40;
export const teamBalanceSchema = weekMoveSchema.pick({
  id: true, project: true, expires_at: true, status: true,
}).extend({
  week: positive, overload_before: hours, overload_after: hours,
  changes: z.array(strict({
    task: z.string(), source: z.string(), target: z.string(),
    source_week: positive, target_week: positive, hours: positive,
    target_end: z.iso.date().optional(),
    due: z.iso.date().nullable(), skills: z.array(z.string()),
    in_progress: z.boolean(), open_links: hours,
  })).min(1).max(maxTeamChanges),
  loads: z.array(strict({
    member: z.string(), week: positive, before: hours, after: hours, capacity: hours,
  })).min(2).max(2 * maxTeamChanges),
  applied_versions: z.array(positive).max(maxTeamChanges),
});
export const rankingReasonSchema = z.enum([
  "LOWER_OVERLOAD",
  "FEWER_STARTED",
  "FEWER_NEWLY_FULL",
  "LOWER_PEAK_LOAD",
  "MORE_EVEN_LOAD",
  "FEWER_CHANGES",
  "FEWER_OPEN_LINKS",
]);
export type RankingReason = z.infer<typeof rankingReasonSchema>;

export const teamComparisonSchema = strict({
  week: positive,
  priority: z.enum(["BALANCE", "CONTINUITY"]),
  search_limited: z.boolean(),
  options: z.array(teamBalanceSchema.pick({
    changes: true, loads: true, overload_before: true, overload_after: true,
  })).min(1).max(10),
  ranking_reason: rankingReasonSchema.optional(),
});
export type TeamComparison = z.infer<typeof teamComparisonSchema>;
export const splitPreviewSchema = strict({
  task: z.string(), source: z.string(), week: positive, due: z.iso.date(),
  total: positive, remaining: positive, external_links: hours,
  parts: z.array(strict({
    title: z.string(), deliverable: z.string(), hours: positive,
    skills: z.array(z.string()), depends_on: z.array(positive),
  })).min(2).max(6),
  owners: z.array(z.string()).min(2).max(6),
  loads: z.array(strict({ member: z.string(), before: hours, after: hours, capacity: hours })),
});
export type SplitPreview = z.infer<typeof splitPreviewSchema>;
export const splitCardSchema = splitPreviewSchema.extend({
  ...weekMoveSchema.pick({ id: true, project: true, expires_at: true, status: true }).shape,
  applied_versions: z.array(positive).max(6),
});
export const reassignmentSchema = z.union([singleTransferSchema, teamBalanceSchema, splitCardSchema]);
export type Reassignment = z.infer<typeof reassignmentSchema>;
export type DecideReassignment = (...args: Parameters<DecideWeekMove>) => Promise<Reassignment>;

const splitAllocationSchema = splitPreviewSchema.omit({ week: true, loads: true })
  .refine(s => s.owners.length === s.parts.length &&
    s.parts.reduce((sum, p) => sum + p.hours, 0) === s.remaining && s.remaining <= s.total);

const workloadOptionSchema = strict({
  method: z.enum(["transfers", "schedule", "split", "combined", "mixed"]),
  overload_before: hours, overload_after: hours,
  changes: z.array(teamBalanceSchema.shape.changes.element).max(maxTeamChanges),
  loads: z.array(teamBalanceSchema.shape.loads.element).min(1).max(2 * maxTeamChanges),
  splits: z.array(splitAllocationSchema).max(3),
  split_started: z.boolean().nullable(),
}).refine(option => {
  const moves = option.changes.filter(c => c.source_week !== c.target_week).length;
  const transfers = option.changes.length - moves;
  switch (option.method) {
    case "mixed": return moves > 0 && transfers > 0 && !option.splits.length;
    case "combined": return moves > 0 && transfers > 0 && option.splits.length === 1;
    case "split": return !option.changes.length && option.splits.length > 0;
    case "transfers": return !moves && transfers > 0 && !option.splits.length;
    case "schedule": return !transfers && moves > 0 && !option.splits.length;
  }
});

export const schedulePreviewSchema = strict({
  limited: z.boolean(),
  trials: z.array(strict({
    loads: teamBalanceSchema.shape.loads.max(10),
    review_week: positive.nullable(),
    tasks: z.array(strict({
      title: z.string(),
      check: strict({
        start: z.iso.date().nullable(), end: z.iso.date().nullable(), due: z.iso.date().nullable(),
        deadline: z.enum(["LATE", "WITHIN_WEEK", "AFTER_WEEK", "CLEAR", "UNKNOWN"]),
        blocked_by: hours, blocks: hours, uncertain_links: hours, checked_links: hours,
      }),
    })).min(1).max(5),
  })).min(1).max(6),
});

export const workloadViewSchema = z.discriminatedUnion("kind", [
  strict({
    kind: z.literal("deadline"), week: positive, target_week: positive,
    latest_due: z.iso.date(), target_start: z.iso.date(), task_count: positive,
  }),
  strict({
    kind: z.enum(["combined", "batch", "strategies"]), week: positive,
    search_limited: z.boolean(), options: z.array(workloadOptionSchema).min(1).max(3),
    ranking_reason: rankingReasonSchema.optional(),
  }),
]).refine(view => {
  if (view.kind === "deadline") return view.target_week > view.week && view.latest_due < view.target_start;
  if (view.kind === "strategies") return view.options.every(o => o.method !== "combined" && o.method !== "mixed");
  return view.options.length === 1 && view.options[0].method === (view.kind === "batch" ? "split" : "combined");
});
export type WorkloadView = z.infer<typeof workloadViewSchema>;
export type WorkloadOption = z.infer<typeof workloadOptionSchema>;

export const workloadReviewSchema = strict({
  ...weekMoveSchema.pick({ id: true, project: true, expires_at: true, status: true }).shape,
  week: positive, option: positive.max(10), plan: z.union([workloadOptionSchema, splitPreviewSchema]),
});
export type WorkloadReview = z.infer<typeof workloadReviewSchema>;
export type ReviewActions = {
  prepare: (message: string, option: number) => Promise<WorkloadReview>;
  decide: (...args: Parameters<DecideWeekMove>) => Promise<WorkloadReview>;
};

export const assistantMessageSchema = strict({
  current_workload: strict({
    week: positive, project_tasks: hours,
    rows: z.array(strict({
      member: z.string().min(1).max(200), allocated: hours,
      capacity: hours.nullable(), unknown_efforts: hours,
    })).min(1).max(100),
  }).optional().catch(undefined),
  task_view: taskViewSchema.optional().catch(undefined),
  workload_layout: workloadLayoutSchema.optional().catch(undefined),
  schedule_layout: workloadLayoutSchema.optional().catch(undefined),
  workload_review: workloadReviewSchema.optional().catch(undefined),
  workload_view: workloadViewSchema.optional().catch(undefined),
  split_preview: splitPreviewSchema.optional(),
  team_comparison: teamComparisonSchema.optional(),
  reassignment: reassignmentSchema.optional(),
  schedule_preview: schedulePreviewSchema.optional().catch(undefined),
  week_move: weekMoveSchema.optional(),
  id: uuid,
  sequence: z.number().int().positive(),
  role: z.enum(["USER", "ASSISTANT", "SYSTEM"]),
  content_blocks: z.array(assistantBlockSchema),
  created_at: z.iso.datetime(),
}).transform(message => {
  const view = message.task_view;
  if (!view) return message;
  const blocks = message.content_blocks.filter(block => block.kind === "work_evidence");
  const refs = blocks[0]?.evidence;
  if (message.role === "ASSISTANT" && blocks.length === 1 && refs?.length === view.rows.length &&
      refs.every((ref, i) => ref.resource_type === "TASK" && ref.version === view.rows[i].version &&
        ref.evidence_id === view.rows[i].evidence_id)) return message;
  delete message.task_view;
  return message;
});
export const conversationListSchema = strict({ items: z.array(conversationSchema) });
const assistantResponseRefSchema = strict({
  turn_id: uuid,
  orchestration_run_id: uuid,
  message_id: uuid,
});

const previewEnvelope = {
  conversation_id: uuid,
  turn_id: uuid,
  orchestration_run_id: uuid,
  attempt_id: uuid,
  offset: z.number().int().min(0).max(8_000),
};
const previewEncoder = new TextEncoder();
export const assistantAnswerPreviewEventSchema = z.discriminatedUnion("kind", [
  strict({
    ...previewEnvelope,
    kind: z.literal("append"),
    block_index: z.number().int().min(0).max(7),
    text: z.string().min(1).max(4096).refine((text) => previewEncoder.encode(text).length <= 4096),
  }),
  strict({ ...previewEnvelope, kind: z.literal("abort") }),
]);
export type AssistantAnswerPreviewEvent = z.infer<typeof assistantAnswerPreviewEventSchema>;
export type AssistantResponseRef = z.infer<typeof assistantResponseRefSchema>;

const contextUsageSchema = strict({
  input_tokens: z.number().int().nonnegative(),
  output_tokens: z.number().int().nonnegative(),
  context_window_tokens: z.number().int().positive().optional(),
});
export type ContextUsage = z.infer<typeof contextUsageSchema>;

export const conversationSnapshotSchema = strict({
  conversation: conversationSchema,
  messages: z.array(assistantMessageSchema),
  response_refs: z.array(assistantResponseRefSchema).optional(),
  context_usage: contextUsageSchema.optional(),
});
export const assistantTurnAcceptedSchema = strict({
  conversation_id: uuid,
  message_id: uuid,
  turn_id: uuid,
  orchestration_run_id: uuid,
  status: z.literal("QUEUED"),
});

const draftCardBinding = {
  workflow_run_id: uuid,
  draft_id: uuid,
  draft_version: planningVersionSchema,
};
const adaptiveDraftCardBinding = {
  ...draftCardBinding,
  schema_version: z.literal("2.0"),
  draft_fingerprint: planningFingerprintSchema,
};
const adaptiveEditSchema = strict({
  target_ids: z.array(uuid),
  operations: z.array(z.enum([
    "update_objective", "update_item", "update_acceptance", "add_child", "add_dependency",
    "remove_dependency", "remove_item",
  ])),
  field_masks: z.record(uuid, z.array(z.string())),
  node_grants: strict({
    add_child: z.array(z.string()).optional(),
    remove_item: z.array(z.string()).optional(),
  }).optional(),
  edge_grants: strict({
    add_dependency: z.array(z.tuple([z.string(), z.string()])).optional(),
    remove_dependency: z.array(z.tuple([z.string(), z.string()])).optional(),
  }).optional(),
});
const draftUpdateActionSchema = z.union([
  strict({
    kind: z.literal("PLANNING_DRAFT_UPDATE"),
    ...draftCardBinding,
    schema_version: z.literal("1.0").optional(),
  }),
  strict({
    kind: z.literal("PLANNING_DRAFT_UPDATE"),
    ...adaptiveDraftCardBinding,
    adaptive_edit: adaptiveEditSchema,
  }),
]);
const draftPrepareActionSchema = z.union([
  strict({
    kind: z.literal("PLANNING_DRAFT_PREPARE"),
    ...draftCardBinding,
    schema_version: z.literal("1.0").optional(),
    anchor_date: z.iso.date(),
  }),
  strict({
    kind: z.literal("PLANNING_DRAFT_PREPARE"),
    ...adaptiveDraftCardBinding,
    anchor_date: z.iso.date(),
    adaptive_scope: materializationScopeSchema,
  }),
]);
const cardActionSchema = z.union([
  draftUpdateActionSchema,
  draftPrepareActionSchema,
  strict({
    kind: z.literal("PLANNING_INPUT"),
    workflow_run_id: uuid,
    schema_version: z.literal("2.0").optional(),
  }),
  strict({ kind: z.literal("PLANNING_REVISE"), workflow_run_id: uuid, proposal_id: uuid }),
  strict({
    kind: z.literal("TEAM_REVISE"),
    recommendation_id: uuid,
    recommendation_version: z.number().int().positive(),
  }),
]);
export const postMessageInputSchema = strict({
  message: z.string().min(1).max(8000),
  locale: z.enum(["vi", "en"]),
  card_action: cardActionSchema.optional(),
});

export type AssistantBlock = z.infer<typeof assistantBlockSchema>;
export type AssistantConversation = z.infer<typeof conversationSchema>;
export type AssistantMessage = z.infer<typeof assistantMessageSchema>;
export type ConversationSnapshot = z.infer<typeof conversationSnapshotSchema>;
export type AssistantTurnAccepted = z.infer<typeof assistantTurnAcceptedSchema>;
export type PostMessageInput = z.infer<typeof postMessageInputSchema>;

export type PlanningDraftAction = z.infer<typeof draftUpdateActionSchema> | z.infer<typeof draftPrepareActionSchema>;
export type PlanningDraftActionHandler = (action: PlanningDraftAction, instruction?: string) => void;
