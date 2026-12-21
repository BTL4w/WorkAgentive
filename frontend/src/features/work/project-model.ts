import type { TaskDependency } from "../planning/contracts";
import type { Task, TaskStatus } from "./contracts";

export const states = { TO_DO: "Todo", IN_PROGRESS: "Doing", DONE: "Done" };
export const targets: Record<TaskStatus, TaskStatus[]> = {
  TO_DO: ["IN_PROGRESS"],
  IN_PROGRESS: ["TO_DO", "DONE"],
  DONE: ["IN_PROGRESS"],
};
export function canMove(task: Task, actor: { canManage: boolean; actorMembershipId: string }) {
  return actor.canManage || task.assignee?.membership_id === actor.actorMembershipId;
}

export function projectGraph(tasks: Task[], links: TaskDependency[]) {
  const nodes = new Map(
    tasks.map((task) => [task.id, { task, before: [] as Task[], after: [] as Task[], level: 0, row: 0 }]),
  );
  let incomplete = false;
  for (const link of links) {
    const from = nodes.get(link.predecessor_task_id),
      to = nodes.get(link.successor_task_id);
    if (!from || !to) {
      incomplete = true;
      continue;
    }
    from.after.push(to.task);
    to.before.push(from.task);
  }
  // Place each successor beyond its last predecessor. Keep malformed cycles inspectable.
  const remaining = new Map(tasks.map((task) => [task.id, nodes.get(task.id)!.before.length]));
  const queue = [...nodes.values()].filter((node) => !node.before.length);
  for (const node of queue) {
    for (const successor of node.after) {
      const next = nodes.get(successor.id)!;
      next.level = Math.max(next.level, node.level + 1);
      const count = remaining.get(successor.id)! - 1;
      remaining.set(successor.id, count);
      if (!count) queue.push(next);
    }
  }
  const heights: number[] = [];
  for (const node of nodes.values()) {
    node.row = heights[node.level] ?? 0;
    heights[node.level] = node.row + 1;
  }
  return { nodes, incomplete: incomplete || queue.length !== tasks.length, heights };
}

export const day = (iso: string) => Date.parse(iso) / 86400000;
export const isoDate = (day: number) => new Date(day * 86400000).toISOString().slice(0, 10);
export function monday(iso: string) {
  const d = day(iso);
  return isoDate(d - ((new Date(iso).getUTCDay() + 6) % 7));
}
