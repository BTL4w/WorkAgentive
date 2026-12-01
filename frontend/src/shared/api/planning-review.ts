import { z } from "zod";

export const planningFingerprintSchema = z.string().regex(/^[a-f0-9]{64}$/);
export const planningVersionSchema = z.number().int().positive();
export const planningWorkItemKindSchema = z.enum(["WORK_PACKAGE", "TASK"]);
export const planningMaturitySchema = z.enum(["CONCEPT", "OUTLINED", "DETAILED"]);
export const planningRequirednessSchema = z.enum(["REQUIRED", "OPTIONAL", "CONDITIONAL"]);
export const planningFieldValueSchema = z.union([z.string(), z.number().int(), z.array(z.string())]).nullable();
export const planningDependencySchema = z.strictObject({
  predecessor_id: z.uuid(),
  successor_id: z.uuid(),
  kind: z.literal("FINISH_TO_START"),
});
export const planningFindingSchema = z.strictObject({
  code: z.string(),
  severity: z.enum(["ERROR", "WARNING"]),
  blocking_gates: z.array(z.enum(["SAVE", "PREPARE", "APPLY"])),
  affected_entities: z.array(z.string()),
  evidence_refs: z.array(z.string()),
  resolution: z.string(),
  feasibility: z.enum(["FAIL", "INCONCLUSIVE"]).nullable().optional(),
});

const draftBindingSchema = z.strictObject({
  draft_id: z.uuid(),
  draft_version: planningVersionSchema,
  fingerprint: planningFingerprintSchema,
});

export const materializationScopeSchema = z.strictObject({
  horizon_days: z.number().int().min(1).max(3650),
  selected_item_ids: z.array(z.uuid()).nullable(),
});

const sharedCriterionSchema = z.strictObject({
  id: z.uuid(),
  statement: z.string(),
  verification: z.string().nullable(),
  requiredness: planningRequirednessSchema,
  condition: z.string().nullable().optional(),
  condition_met: z.boolean().nullable().optional(),
});

export const planningReviewSchema = z.strictObject({
  schema_version: z.literal("planning-review.v1"),
  binding: draftBindingSchema,
  scope: materializationScopeSchema.extend({ project_id: z.uuid().nullable().optional() }),
  calendar_anchor: z.iso.date(),
  timezone: z.string(),
  outline: z.strictObject({
    objective: z.string(),
    scope_in: z.array(z.string()),
    scope_out: z.array(z.string()),
    success_criteria: z.array(sharedCriterionSchema),
    deliverables: z.array(z.strictObject({
      id: z.uuid(),
      title: z.string(),
      expected_outcome: planningFieldValueSchema,
      requiredness: planningRequirednessSchema,
      condition: z.string().nullable(),
      condition_met: z.boolean().nullable().optional(),
      acceptance_criteria: z.array(sharedCriterionSchema),
    })),
    work_items: z.array(z.strictObject({
      id: z.uuid(),
      parent_id: z.uuid(),
      kind: planningWorkItemKindSchema,
      title: z.string(),
      maturity: planningMaturitySchema,
      acceptance_criteria: z.array(sharedCriterionSchema),
    })),
    milestones: z.array(z.strictObject({
      id: z.uuid(),
      title: z.string(),
      deliverable_ids: z.array(z.uuid()),
    })),
    dependencies: z.array(planningDependencySchema),
    review_checkpoints: z.array(z.strictObject({
      trigger: z.string(),
      decision: z.string(),
      affected_item_ids: z.array(z.uuid()),
    })),
  }),
  eligibility: z.array(z.strictObject({
    item_id: z.uuid(),
    status: z.enum(["ELIGIBLE", "INELIGIBLE"]),
    reasons: z.array(z.string()),
  })),
  selected_item_ids: z.array(z.uuid()),
  remaining_item_ids: z.array(z.uuid()),
  selected_dates: z.array(z.strictObject({
    item_id: z.uuid(),
    start_date: z.iso.date(),
    due_date: z.iso.date(),
  })),
  findings: z.array(planningFindingSchema),
  applies_through: z.iso.date(),
  confirmed_constraint_ids: z.array(z.uuid()),
  fingerprint: planningFingerprintSchema,
});

export type PlanningReview = z.infer<typeof planningReviewSchema>;
