import { boundedContainer, matchesTree } from "./layout-tree";
import { z } from "zod";

export const taskLayoutSchema = z.strictObject({
  root: boundedContainer.optional(),
  version: z.enum(["1", "2"]).default("1"),
  blocks: z.array(z.enum(["table", "metrics", "bars", "pie", "donut", "line", "area"])).min(1).max(8),
  columns: z.array(z.enum(["due_date", "status"])).min(1).max(2),
  group_by: z.literal("status").nullish(),
}).refine(matchesTree).refine(({ blocks, columns, group_by }) =>
  new Set(blocks).size === blocks.length && new Set(columns).size === columns.length &&
  blocks.includes("table") && blocks.some(b => b === "bars" || b === "pie" || b === "donut") === (group_by === "status"));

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
