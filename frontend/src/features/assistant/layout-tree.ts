import { z } from "zod";

export const containerSchema = z.strictObject({
  type: z.enum(["column", "row", "grid", "section", "tabs", "collapsible"]),
  get children(): z.ZodArray<z.ZodUnion<readonly [z.ZodString, typeof containerSchema]>> {
    return z.array(z.union([z.string(), containerSchema])).min(1).max(8);
  },
  weights: z.array(z.int()).optional(),
  columns: z.int().optional(),
});

export type Container = z.infer<typeof containerSchema>;

export function leaves(node: Container | string): string[] {
  return typeof node === "string" ? [node] : node.children.flatMap(leaves);
}

export function matchesTree({ version, root, blocks }: {
  version: string; root?: Container; blocks: string[];
}) {
  if (version === "1") return !root && blocks.length <= 6;
  if (!root) return false;
  const order = leaves(root);
  return order.length === blocks.length && order.every((name, i) => name === blocks[i]);
}
