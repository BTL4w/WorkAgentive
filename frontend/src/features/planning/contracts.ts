import { z } from "zod";

const scheduleValuesSchema = z.object({
  project_week_id: z.uuid().nullable(),
  due_date: z.iso.date().nullable(),
  estimated_effort_hours: z.number().int().nullable(),
});

export const scheduleRepairPreparedSchema = z.object({
  review: z.object({
    schema_version: z.literal("live-schedule-repair.v1"),
    project_id: z.uuid(),
    write_set: z.object({ tasks: z.array(z.object({
      task_id: z.uuid(), title: z.string(), expected_version: z.number().int(),
      before: scheduleValuesSchema, after: scheduleValuesSchema,
    })) }),
    affected_task_ids: z.array(z.uuid()),
    affected_deliverables: z.array(z.object({ deliverable_id: z.uuid(), title: z.string() })),
    dependency_impact: z.array(z.object({ predecessor_id: z.uuid(), successor_id: z.uuid(), due_date_gap_days: z.number().int().nullable(), predecessor_status: z.enum(["TO_DO", "IN_PROGRESS", "DONE"]) })),
    findings: z.array(z.object({ code: z.string(), status: z.enum(["BLOCKED", "INCONCLUSIVE"]), task_ids: z.array(z.uuid()) })),
  }),
  proposal_id: z.uuid().nullable(),
  proposal_version: z.number().int().nullable(),
  approval_id: z.uuid().nullable(),
});

const liveCriterionSchema = z.object({
  criterion_id: z.uuid(), statement: z.string(),
  status: z.enum(["ATTESTED", "MISSING_EVIDENCE"]),
});

export const deliverableProgressSchema = z.object({
  project_id: z.uuid(),
  outline_available: z.boolean(),
  deliverables: z.array(z.object({
    deliverable_id: z.uuid(), title: z.string(),
    requiredness: z.enum(["REQUIRED", "OPTIONAL", "CONDITIONAL"]),
    condition_met: z.boolean().nullable(),
    remaining_plan_item_ids: z.array(z.uuid()),
    criteria: z.array(liveCriterionSchema),
    tasks: z.array(z.object({
      task_id: z.uuid(), title: z.string(), status: z.enum(["TO_DO", "IN_PROGRESS", "DONE"]), criteria: z.array(liveCriterionSchema),
      open_blocker_ids: z.array(z.uuid()),
      blocking_predecessor_ids: z.array(z.uuid()).default([]),
    })),
  })),
  success_criteria: z.array(liveCriterionSchema),
  completion_assessment: z.object({
    status: z.enum(["READY_FOR_CLOSURE_REVIEW", "INCOMPLETE", "UNKNOWN"]),
    criteria: z.array(z.object({
      criterion_id: z.uuid(),
      status: z.enum(["SATISFIED", "MISSING", "UNKNOWN", "OPTIONAL"]),
      verification: z.string().nullish(),
      deliverable_id: z.uuid().nullish(),
      work_item_id: z.uuid().nullish(),
      statement: z.string(),
    })),
    deliverables: z.array(z.object({
      deliverable_id: z.uuid(),
      remaining_plan_item_ids: z.array(z.uuid()),
    })),
  }).nullish(),
  forecast: z.object({
    status: z.enum(["UNKNOWN", "ESTIMATED"]),
    earliest_date: z.iso.date().nullable(),
    latest_date: z.iso.date().nullable(),
  }).nullish(),
});

export type ScheduleRepairPrepared = z.infer<typeof scheduleRepairPreparedSchema>;
export const scheduleRepairReviewSchema = scheduleRepairPreparedSchema.shape.review;

const versionFields = {
  version: z.number().int().positive(),
  created_at: z.iso.datetime(),
  updated_at: z.iso.datetime(),
};

const nullableDescriptionSchema = z.string().max(5000).nullable();

export const goalCreateSchema = z.object({
  project_id: z.uuid(),
  title: z.string().trim().min(1).max(200),
  description: nullableDescriptionSchema.optional(),
  expected_outcomes: z.array(z.string()).default([]),
  target_date: z.iso.date().nullable().optional(),
});

export const goalUpdateSchema = z.object({
  title: z.string().trim().min(1).max(200).nullable().optional(),
  description: nullableDescriptionSchema.optional(),
  expected_outcomes: z.array(z.string()).nullable().optional(),
  target_date: z.iso.date().nullable().optional(),
});

export const goalSchema = z.object({
  id: z.uuid(),
  project_id: z.uuid(),
  title: z.string(),
  description: z.string().nullable(),
  expected_outcomes: z.array(z.string()),
  target_date: z.iso.date().nullable(),
  ...versionFields,
});

export const milestoneCreateSchema = z.object({
  project_id: z.uuid(),
  name: z.string().trim().min(1).max(200),
  description: nullableDescriptionSchema.optional(),
  target_date: z.iso.date().nullable().optional(),
  position: z.number().int().positive(),
});

export const milestoneUpdateSchema = z.object({
  name: z.string().trim().min(1).max(200).nullable().optional(),
  description: nullableDescriptionSchema.optional(),
  target_date: z.iso.date().nullable().optional(),
  position: z.number().int().positive().nullable().optional(),
});

export const milestoneSchema = z.object({
  id: z.uuid(),
  project_id: z.uuid(),
  name: z.string(),
  description: z.string().nullable(),
  target_date: z.iso.date().nullable(),
  position: z.number().int().positive(),
  ...versionFields,
});

export const projectWeekStatusSchema = z.enum(["PLANNED", "ACTIVE", "COMPLETED"]);
export const projectWeekCreateSchema = z.object({
  week_number: z.number().int().positive(),
  start_date: z.iso.date(),
  end_date: z.iso.date(),
  objective: z.string().trim().min(1).max(2000),
  status: projectWeekStatusSchema.default("PLANNED"),
});
export const projectWeekUpdateSchema = z.object({
  week_number: z.number().int().positive().nullable().optional(),
  start_date: z.iso.date().nullable().optional(),
  end_date: z.iso.date().nullable().optional(),
  objective: z.string().trim().min(1).max(2000).nullable().optional(),
  status: projectWeekStatusSchema.nullable().optional(),
});
export const projectWeekSchema = z.object({
  id: z.uuid(),
  project_id: z.uuid(),
  week_number: z.number().int().positive(),
  start_date: z.iso.date(),
  end_date: z.iso.date(),
  objective: z.string(),
  status: projectWeekStatusSchema,
  ...versionFields,
});

export const dependencyCreateSchema = z.object({
  predecessor_task_id: z.uuid(),
  successor_task_id: z.uuid(),
});

export const dependencyUpdateSchema = z.object({
  predecessor_task_id: z.uuid().nullable().optional(),
  successor_task_id: z.uuid().nullable().optional(),
});

export const taskDependencySchema = z.object({
  id: z.uuid(),
  predecessor_task_id: z.uuid(),
  successor_task_id: z.uuid(),
  ...versionFields,
});

export const acceptanceCriterionCreateSchema = z.object({
  task_id: z.uuid(),
  text: z.string().trim().min(1).max(1000),
  position: z.number().int().positive(),
});

export const acceptanceCriterionUpdateSchema = z.object({
  text: z.string().trim().min(1).max(1000).nullable().optional(),
  position: z.number().int().positive().nullable().optional(),
});

export const acceptanceCriterionSchema = z.object({
  id: z.uuid(),
  task_id: z.uuid(),
  text: z.string(),
  position: z.number().int().positive(),
  ...versionFields,
});

export const deleteResultSchema = z.object({ id: z.uuid(), version: z.number().int().positive() });

function pageSchema<T extends z.ZodType>(item: T) {
  return z.object({
    items: z.array(item),
    page: z.number().int().positive(),
    page_size: z.number().int().positive(),
    total: z.number().int().nonnegative(),
  });
}

export const goalPageSchema = pageSchema(goalSchema);
export const milestonePageSchema = pageSchema(milestoneSchema);
export const projectWeekPageSchema = pageSchema(projectWeekSchema);
export const dependencyPageSchema = pageSchema(taskDependencySchema);
export const acceptanceCriterionPageSchema = pageSchema(acceptanceCriterionSchema);
export const planningPageSchema = pageSchema(z.union([
  goalSchema,
  milestoneSchema,
  projectWeekSchema,
  taskDependencySchema,
  acceptanceCriterionSchema,
]));

export const projectPlanSchema = z.object({
  goal: goalSchema.nullable(),
  milestones: z.array(milestoneSchema),
  project_weeks: z.array(projectWeekSchema),
  dependencies: z.array(taskDependencySchema),
  acceptance_criteria: z.array(acceptanceCriterionSchema),
});

export type GoalInput = z.input<typeof goalCreateSchema>;
export type GoalPatch = z.input<typeof goalUpdateSchema>;
export type Goal = z.infer<typeof goalSchema>;
export type MilestoneInput = z.input<typeof milestoneCreateSchema>;
export type MilestonePatch = z.input<typeof milestoneUpdateSchema>;
export type Milestone = z.infer<typeof milestoneSchema>;
export type ProjectWeekInput = z.input<typeof projectWeekCreateSchema>;
export type ProjectWeekPatch = z.input<typeof projectWeekUpdateSchema>;
export type ProjectWeek = z.infer<typeof projectWeekSchema>;
export type DependencyInput = z.input<typeof dependencyCreateSchema>;
export type DependencyPatch = z.input<typeof dependencyUpdateSchema>;
export type TaskDependency = z.infer<typeof taskDependencySchema>;
export type AcceptanceCriterionInput = z.input<typeof acceptanceCriterionCreateSchema>;
export type AcceptanceCriterionPatch = z.input<typeof acceptanceCriterionUpdateSchema>;
export type AcceptanceCriterion = z.infer<typeof acceptanceCriterionSchema>;
export type ProjectPlan = z.infer<typeof projectPlanSchema>;


const outlineRequiredness = z.enum(["REQUIRED", "OPTIONAL", "CONDITIONAL"]);
const outlineCriterion = z.object({
  id: z.uuid(),
  statement: z.string(),
  requiredness: outlineRequiredness,
  condition: z.string().nullable(),
  condition_met: z.boolean().nullable(),
});

export const approvedPlanOutlineResponseSchema = z.object({
  outline: z.object({
    schema_version: z.literal("approved-plan-outline.v1"),
    remaining_item_ids: z.array(z.uuid()),
    deferred_item_ids: z.array(z.uuid()).default([]),
    task_ids_by_plan_item: z.record(z.uuid(), z.uuid()),
    outline: z.object({
      objective: z.string(),
      scope_in: z.array(z.string()),
      scope_out: z.array(z.string()),
      success_criteria: z.array(outlineCriterion),
      deliverables: z.array(z.object({
        id: z.uuid(),
        title: z.string(),
        requiredness: outlineRequiredness,
        condition: z.string().nullable(),
        condition_met: z.boolean().nullable(),
        acceptance_criteria: z.array(outlineCriterion),
      })),
      work_items: z.array(z.object({
        id: z.uuid(), title: z.string(), parent_id: z.uuid().optional(),
        kind: z.enum(["WORK_PACKAGE", "TASK"]).optional(),
      })),
      dependencies: z.array(z.object({ predecessor_id: z.uuid(), successor_id: z.uuid() })).default([]),
    }),
  }).nullable(),
});
export type ApprovedPlanOutline = NonNullable<z.infer<typeof approvedPlanOutlineResponseSchema>["outline"]>;

const structuralEndpoint = z.object({ kind: z.enum(["task", "plan_item"]), id: z.uuid() });
const structuralEdge = z.object({ predecessor: structuralEndpoint, successor: structuralEndpoint });
const reviewedOutlineItem = z.object({
  id: z.uuid(),
  parent_id: z.uuid(),
  title: z.string(),
  kind: z.enum(["WORK_PACKAGE", "TASK"]),
  acceptance_criteria: z.array(outlineCriterion),
});

export const structuralRepairReviewSchema = z.object({
  schema_version: z.literal("live-structural-repair.v1"),
  project_id: z.uuid(),
  read_set: z.object({
    outline_source: z.object({ proposal_id: z.uuid(), proposal_version: z.number().int() }),
    tasks: z.array(z.object({ task_id: z.uuid(), title: z.string() })),
    milestones: z.array(z.object({ milestone_id: z.uuid(), name: z.string(), target_date: z.iso.date().nullable() })).default([]),
  }),
  write_set: z.object({
    new_items: z.array(reviewedOutlineItem),
    deferred_items: z.array(reviewedOutlineItem),
    new_tasks: z.array(z.object({
      item: reviewedOutlineItem,
      project_week_id: z.uuid(),
      due_date: z.iso.date().nullable(),
      estimated_effort_hours: z.number().int(),
      milestone_id: z.uuid().nullable().default(null),
    })),
    added_dependencies: z.array(structuralEdge),
    removed_dependencies: z.array(structuralEdge.extend({ dependency_id: z.uuid() })),
  }),
  affected_deliverables: z.array(z.object({ deliverable_id: z.uuid(), title: z.string() })),
  readiness: z.array(z.object({
    item_id: z.uuid(),
    status: z.enum(["READY", "BLOCKED", "UNKNOWN"]),
    blocking_predecessors: z.array(z.uuid()),
  })),
  findings: z.array(z.object({
    code: z.enum(["STRUCTURAL_DEPENDENCY_TIMING_UNVERIFIED", "STRUCTURAL_CAPACITY_EVIDENCE_UNAVAILABLE"]),
    status: z.literal("INCONCLUSIVE"),
  })).default([]),
});

export const structuralRepairPreparedSchema = z.object({
  review: structuralRepairReviewSchema,
  proposal_id: z.uuid(),
  proposal_version: z.number().int().positive(),
  approval_id: z.uuid(),
});
export type StructuralRepairPrepared = z.infer<typeof structuralRepairPreparedSchema>;
export type StructuralRepairInput = {
  scope: { outline_item_ids: string[]; task_ids: string[]; week_ids: string[] };
  patch: (
    | { kind: "refine_outline"; parent_id: string; item_id: string; title: string;
        item_kind: "TASK" | "WORK_PACKAGE"; acceptance_criterion_id?: string; acceptance_criterion?: string }
    | { kind: "defer_outline"; item_id: string }
    | { kind: "create_unassigned_task"; item_id: string; project_week_id: string;
        due_date?: string; estimated_effort_hours: number }
    | { kind: "add_dependency" | "remove_dependency";
        predecessor: z.infer<typeof structuralEndpoint>; successor: z.infer<typeof structuralEndpoint> }
  )[];
};
