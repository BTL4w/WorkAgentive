import { boundedContainer, matchesTree } from "./layout-tree";
import { z } from "zod";

export const chartKinds = ["pie", "donut", "line", "area", "grouped", "stacked"] as const;
export type ChartKind = typeof chartKinds[number];
export function isChart(block: string): block is ChartKind {
  return chartKinds.some(kind => kind === block);
}

export const currentBlocks = new Set<string>(["metrics", "bars", "table", "pie", "donut", "grouped", "stacked"]);

export const workloadLayoutSchema = z.strictObject({
  root: boundedContainer.optional(),
  version: z.enum(["1", "2"]).default("1"),
  blocks: z.array(z.enum(["metrics", "bars", "table", "timeline", "comparison", "recommendation", ...chartKinds])).min(1).max(8),
  columns: z.array(z.enum(["before", "after", "capacity", "spare"])).max(4).default([]),
  group_by: z.enum(["week", "member"]).default("week"),
}).refine(matchesTree).refine(({ blocks, columns }) =>
  new Set(blocks).size === blocks.length && new Set(columns).size === columns.length &&
  (blocks.some(isChart) || blocks.includes("bars") || blocks.includes("table")) &&
  blocks.includes("table") === (columns.length > 0));

export type WorkloadLayout = z.infer<typeof workloadLayoutSchema>;
