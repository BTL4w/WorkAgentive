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
  function hidesControl(node: Container | string, hidden = false): boolean {
    if (typeof node === "string") return hidden && (node === "comparison" || node === "recommendation");
    return node.children.some(child => hidesControl(child, hidden || node.type === "tabs" || node.type === "collapsible"));
  }
  if (hidesControl(root)) return false;
  const order = leaves(root);
  return order.length === blocks.length && order.every((name, i) => name === blocks[i]);
}

// Reject oversized inputs before Zod descends into recursive children.
export const boundedContainer = z.custom<unknown>((raw) => {
  let remaining = 20;
  function check(value: unknown, depth: number): boolean {
    if (--remaining < 0 || depth > 4) return false;
    if (typeof value === "string") return true;
    if (!value || typeof value !== "object") return false;
    const { type, children, weights, columns } = value as Container;
    if (!Array.isArray(children) || children.length > remaining) return false;
    if (type === "row" && children.length > 3 || type === "tabs" && children.length > 5) return false;
    if (weights !== undefined && (type !== "row" || !Array.isArray(weights) ||
      weights.length !== children.length || weights.some(w => !Number.isInteger(w) || w < 1 || w > 3))) return false;
    if (type === "grid" ? ![1, 2, 3].includes(columns ?? 0) : columns !== undefined) return false;
    return children.every(child => check(child, depth + 1));
  }
  return check(raw, 1);
}).pipe(containerSchema);
