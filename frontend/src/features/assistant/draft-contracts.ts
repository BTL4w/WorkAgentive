import { z } from "zod";
import {
  planningDependencySchema,
  planningFieldValueSchema,
  planningFindingSchema,
  planningFingerprintSchema,
  planningMaturitySchema,
  planningRequirednessSchema,
  planningVersionSchema,
  planningWorkItemKindSchema,
} from "@/shared/api/planning-review";

export const planningFieldSchema = z
  .object({
    value: planningFieldValueSchema,
    status: z.enum([
      "USER_STATED",
      "AUTHORIZED_SOURCE",
      "AI_ASSUMPTION",
      "UNKNOWN",
      "CONFLICTING",
    ]),
    source_refs: z.array(z.string()).default([]),
    assumption_reason: z.string().nullable().optional(),
  })
  .strict();
const phaseSchema = z
  .object({
    ref: z.string(),
    title: z.string(),
    start_day: z.number().int().nonnegative(),
    end_day: z.number().int().positive(),
  })
  .strict();
const conflictSchema = z
  .object({
    code: z.string(),
    requested_days: z.number().int(),
    minimum_days: z.number().int(),
    chain_refs: z.array(z.string()),
    estimated: z.boolean(),
  })
  .strict();
const draftSnapshotFields = {
  draft_id: z.uuid(),
  workflow_run_id: z.uuid(),
  draft_version: planningVersionSchema,
  current_version: planningVersionSchema,
  fingerprint: planningFingerprintSchema,
  can_edit: z.boolean().optional(),
  suggested_anchor_date: z.iso.date().nullable().default(null),
  question: z.object({ text: z.string() }).passthrough().nullable(),
  versions: z.record(z.string(), z.string()),
  change_summary: z.string().nullable(),
};
const legacyDraftSnapshotSchema = z.strictObject({
  ...draftSnapshotFields,
  can_prepare: z.boolean().default(true),
  content: z
    .object({
      schema_version: z.literal("planning-draft.v1"),
      brief: z
        .object({
          objective: planningFieldSchema,
          audience: planningFieldSchema,
          timing: planningFieldSchema,
          budget: z
            .object({
              amount: z.number().int().nonnegative().nullable(),
              currency: z.string(),
              status: z.string(),
              source_refs: z.array(z.string()),
              assumption_reason: z.string().nullable().optional(),
            })
            .nullable()
            .optional(),
        })
        .passthrough(),
      duration_days: z.number().int().positive(),
      phases: z.array(phaseSchema),
      tasks: z.array(
        z
          .object({
            ref: z.string(),
            title: z.string(),
            start_day: z.number().int(),
            end_day: z.number().int(),
            duration_days: z.number().int(),
            duration_source: z.string(),
          })
          .passthrough(),
      ),
      dependencies: z.array(
        z
          .object({ predecessor_ref: z.string(), successor_ref: z.string() })
          .strict(),
      ),
      assumptions: z.array(planningFieldSchema),
      open_questions: z.array(z.object({ text: z.string() }).passthrough()),
    })
    .strict(),
  validation: z
    .object({
      errors: z.array(
        z.object({ path: z.string(), code: z.string() }).strict(),
      ),
      warnings: z
        .array(z.object({ path: z.string(), code: z.string() }).strict())
        .optional(),
      conflicts: z.array(conflictSchema),
    })
    .strict(),
});

const optionalProvenance = { source_refs: z.array(z.string()).default([]) };
const criterion = {
  id: z.uuid(),
  statement: z.string(),
  verification: z.string().nullable().optional(),
  ...optionalProvenance,
};
const acceptanceCriterionSchema = z.strictObject({
  ...criterion,
  requiredness: z.enum(["REQUIRED", "OPTIONAL"]),
});
const conditionalRequiredness = {
  requiredness: planningRequirednessSchema,
  requiredness_basis: planningFieldSchema.optional(),
  condition: z.strictObject({
    statement: z.string(),
    ...optionalProvenance,
    confirmation_required_from: z.string().nullable().optional(),
  }).nullable().optional(),
};
const adaptiveDraftContentSchema = z.strictObject({
  schema_version: z.literal("planning-draft.v2"),
  objective: planningFieldSchema,
  horizon_days: z.number().int().positive().nullable(),
  scope_in: z.array(planningFieldSchema),
  scope_out: z.array(planningFieldSchema),
  success_criteria: z.array(z.strictObject({ ...criterion, ...conditionalRequiredness })),
  deliverables: z.array(z.strictObject({
    id: z.uuid(),
    title: z.string(),
    expected_outcome: planningFieldSchema,
    acceptance_criteria: z.array(acceptanceCriterionSchema),
    ...conditionalRequiredness,
  })),
  work_items: z.array(z.strictObject({
    plan_item_id: z.uuid(),
    parent_id: z.uuid(),
    kind: planningWorkItemKindSchema,
    title: z.string(),
    description: z.string().nullable().optional(),
    expected_outcome: planningFieldSchema.optional(),
    acceptance_criteria: z.array(acceptanceCriterionSchema),
    maturity: planningMaturitySchema,
    priority: z.enum(["LOW", "MEDIUM", "HIGH"]).nullable().optional(),
    schedule: z.strictObject({
      start_day: z.number().int().nonnegative(),
      end_day: z.number().int().positive(),
      ...optionalProvenance,
    }).nullable().optional(),
    duration_days: z.number().int().positive().nullable().optional(),
    estimated_effort_hours: z.number().int().positive().nullable().optional(),
    estimate_source_refs: z.array(z.string()).optional(),
  })),
  dependencies: z.array(planningDependencySchema),
  milestones: z.array(z.strictObject({
    id: z.uuid(),
    title: z.string(),
    deliverable_ids: z.array(z.uuid()),
    target_day: z.number().int().nonnegative().nullable().optional(),
    ...optionalProvenance,
  })),
  constraints: z.array(z.strictObject({
    id: z.uuid(),
    kind: z.enum(["CAPACITY", "DEADLINE", "BUDGET", "OTHER"]),
    hardness: z.enum(["HARD", "SOFT"]),
    description: z.string(),
    limit: planningFieldSchema,
    unit: z.string(),
    affected_item_ids: z.array(z.uuid()),
  })),
  assumptions: z.array(z.strictObject({
    id: z.uuid(),
    statement: z.string(),
    reason: z.string(),
    verification: z.string(),
    affected_item_ids: z.array(z.uuid()),
    ...optionalProvenance,
  })),
  review_checkpoints: z.array(z.strictObject({
    id: z.uuid(),
    trigger: z.string(),
    decision: z.string(),
    affected_item_ids: z.array(z.uuid()),
    ...optionalProvenance,
  })),
});

const adaptiveDraftSnapshotSchema = z.strictObject({
  ...draftSnapshotFields,
  can_prepare: z.boolean(),
  content: adaptiveDraftContentSchema,
  validation: z.strictObject({
    findings: z.array(planningFindingSchema),
    revision: z.strictObject({
      evidence_refs: z.array(z.string()),
      write_set: z.array(z.strictObject({
        collection: z.enum(["objective", "deliverables", "work_items", "dependencies"]),
        target_ids: z.array(z.uuid()),
      })),
    }).optional(),
  }),
});

export const planningDraftSnapshotSchema = z.union([
  legacyDraftSnapshotSchema,
  adaptiveDraftSnapshotSchema,
]);
export type LegacyPlanningDraft = z.infer<typeof legacyDraftSnapshotSchema>;
export type AdaptivePlanningDraft = z.infer<typeof adaptiveDraftSnapshotSchema>;
export type PlanningDraftSnapshot = z.infer<typeof planningDraftSnapshotSchema>;
export function isAdaptiveDraft(snapshot: PlanningDraftSnapshot): snapshot is AdaptivePlanningDraft {
  return snapshot.content.schema_version === "planning-draft.v2";
}
