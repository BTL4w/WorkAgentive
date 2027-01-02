import { z } from "zod";

export const workloadLayoutSchema = z.strictObject({
  version: z.literal("1").default("1"),
  blocks: z.array(z.enum(["metrics", "bars", "table", "timeline", "comparison", "recommendation"])).min(1).max(6),
  columns: z.array(z.enum(["before", "after", "capacity", "spare"])).max(4).default([]),
  group_by: z.enum(["week", "member"]).default("week"),
}).refine(({ blocks, columns }) =>
  new Set(blocks).size === blocks.length && new Set(columns).size === columns.length &&
  (blocks.includes("bars") || blocks.includes("table")) &&
  blocks.includes("table") === (columns.length > 0));

export type WorkloadLayout = z.infer<typeof workloadLayoutSchema>;
