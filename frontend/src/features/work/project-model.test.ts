import { expect, it } from "vitest";
import { canMove, monday, projectGraph } from "./project-model";
import type { Task } from "./contracts";
import type { TaskDependency } from "../planning/contracts";

const tasks = ["a", "b", "c"].map(
  (id) => ({ id, status: "TO_DO", due_date: "2026-10-01", assignee: { membership_id: "owner" } }) as Task,
);
const edge = (from: string, to: string) =>
  ({ predecessor_task_id: from, successor_task_id: to }) as TaskDependency;

it("uses only direct edges, placing a join after its deepest predecessor", () => {
  const graph = projectGraph(tasks, [edge("b", "c"), edge("a", "c"), edge("a", "b")]);
  expect(graph.nodes.get("c")?.level).toBe(2);
  expect(graph.nodes.get("b")?.before).toEqual([tasks[0]]);
  expect(graph.nodes.get("a")?.after).toHaveLength(2);
  expect(projectGraph(tasks, []).nodes.get("c")?.before).toEqual([]);
  expect(projectGraph(tasks, [edge("a", "hidden")]).incomplete).toBe(true);
  expect(projectGraph(tasks, [edge("a", "b"), edge("b", "a")]).incomplete).toBe(true);
});

it("limits employee moves to their own tasks", () => {
  expect(canMove(tasks[0], { canManage: false, actorMembershipId: "other" })).toBe(false);
  expect(canMove(tasks[0], { canManage: false, actorMembershipId: "owner" })).toBe(true);
  expect(canMove({ ...tasks[0], assignee: null }, { canManage: false, actorMembershipId: "owner" })).toBe(
    false,
  );
});

it("groups Sunday deadlines across year boundaries without local date shifts", () => {
  expect(monday("2027-01-03")).toBe("2026-12-28");
  expect(monday("2027-01-04")).toBe("2027-01-04");
});
