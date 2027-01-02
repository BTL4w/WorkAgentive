import { z } from "zod";

export const taskLayoutSchema = z.strictObject({
  version: z.literal("1").default("1"),
  blocks: z.array(z.enum(["table", "metrics", "bars"])).min(1).max(3),
  columns: z.array(z.enum(["due_date", "status"])).min(1).max(2),
  group_by: z.literal("status").nullish(),
}).refine(({ blocks, columns, group_by }) =>
  new Set(blocks).size === blocks.length && new Set(columns).size === columns.length &&
  blocks.includes("table") && blocks.includes("bars") === (group_by === "status"));

export const taskViewSchema = z.strictObject({
  layout: taskLayoutSchema,
  limited: z.boolean().optional(),
  scope: z.literal("displayed_rows"),
  rows: z.array(z.strictObject({
    evidence_id: z.uuid(),
    version: z.number().int().positive(),
    title: z.string().min(1),
    status: z.enum(["TO_DO", "IN_PROGRESS", "DONE"]),
    due_date: z.iso.date().nullable(),
  })).min(1).max(16),
}).refine(({ rows }) => new Set(rows.map(row => row.evidence_id)).size === rows.length);

export type TaskView = z.infer<typeof taskViewSchema>;
