import { fireEvent, screen } from "@testing-library/react";
import { expect, it } from "vitest";
import { renderWithAppProviders } from "@/test/render";
import { assistantMessageSchema, workloadViewSchema, type WorkloadOption } from "../contracts";
import { WorkloadPanel } from "./workload-panel";

const split = {
  task: "Reports", source: "Minh", due: "2030-01-13", total: 8, remaining: 8,
  owners: ["Minh", "Lan"], external_links: 0,
  parts: ["Extract", "Verify"].map((title, i) => ({
    title, deliverable: title, hours: i ? 2 : 6, skills: ["SQL"], depends_on: i ? [1] : [],
  })),
};
const plan: WorkloadOption = {
  method: "combined", overload_before: 26, overload_after: 0, splits: [split], split_started: false,
  changes: [
    { task: "Load", source: "Minh", target: "Lan", source_week: 1, target_week: 1,
      hours: 14, due: "2030-01-13", skills: ["SQL"], in_progress: false, open_links: 0 },
    { task: "Review", source: "Minh", target: "Minh", source_week: 1, target_week: 2,
      hours: 10, due: null, skills: [], in_progress: false, open_links: 0 },
  ],
  loads: [
    { member: "Lan", week: 1, before: 20, after: 36, capacity: 36 },
    { member: "Minh", week: 1, before: 66, after: 40, capacity: 40 },
    { member: "Minh", week: 2, before: 0, after: 10, capacity: 40 },
  ],
};
const combined = { kind: "combined", week: 1, search_limited: true, options: [plan] };

it("composes one simulation with all changes and shared member-weeks", () => {
  renderWithAppProviders(<WorkloadPanel message={{ workload_view: workloadViewSchema.parse(combined) }} />);
  expect(screen.getByText("Quá tải · 26 → 0 h")).toBeVisible();
  expect(screen.getAllByText("Đầy tải")).toHaveLength(2);
  expect(screen.getByText("Còn 30 h")).toBeVisible();
  fireEvent.click(screen.getByText(/Dời tuần · 1 việc/));
  expect(screen.getByText("Minh · Tuần 1 → Tuần 2")).toBeVisible();
  expect(screen.getByText("Sau phần 1")).toBeVisible();
  expect(screen.queryByRole("button")).toBeNull();
});

it("keeps server order and switches only the selected method's evidence", () => {
  const view = workloadViewSchema.parse({ ...combined, kind: "strategies", options: [
    { ...plan, method: "split", changes: [], loads: [
      { member: "Minh", week: 1, before: 42, after: 40, capacity: 40 },
      { member: "Lan", week: 1, before: 20, after: 22, capacity: 36 },
    ], overload_before: 2 },
    { ...plan, method: "transfers", changes: [plan.changes[0]], splits: [], split_started: null,
      overload_before: 2, loads: [
        { member: "Minh", week: 1, before: 42, after: 28, capacity: 40 },
        { member: "Lan", week: 1, before: 20, after: 34, capacity: 36 },
      ] },
  ] });
  renderWithAppProviders(<WorkloadPanel message={{ workload_view: view }} />, "en");
  expect(screen.getByRole("radio", { name: "Task split" })).toBeChecked();
  expect(screen.getByText("14 h spare")).toBeVisible();
  fireEvent.click(screen.getByRole("radio", { name: "Reassignments" }));
  expect(screen.queryByText("14 h spare")).toBeNull();
  expect(screen.getByText("2 h spare")).toBeVisible();
  expect(screen.queryByText("After part 1")).toBeNull();
});

it("shows a deadline conflict without suggesting any change or review", () => {
  const deadline = workloadViewSchema.parse({ kind: "deadline", week: 4, target_week: 5,
    latest_due: "2027-01-24", target_start: "2027-01-25", task_count: 8 });
  renderWithAppProviders(<WorkloadPanel message={{ workload_view: deadline }} />);
  expect(screen.getByText(/Cả 8 việc/)).toBeVisible();
  expect(screen.getByText(/24 thg/)).toHaveAttribute("datetime", "2027-01-24");
  expect(screen.queryByRole("table")).toBeNull();
  expect(screen.queryByRole("button")).toBeNull();
});

it("keeps the answer readable when the optional view is malformed or contains actions", () => {
  for (const view of [
    { ...combined, action: "APPROVE" },
    { ...combined, options: [{ ...plan, changes: [] }] },
    { ...combined, options: [{ ...plan, splits: [{ ...split, owners: ["Minh"] }] }] },
  ]) {
    const message = assistantMessageSchema.parse({
      id: "11111111-1111-4111-8111-111111111111", sequence: 1, role: "ASSISTANT",
      content_blocks: [{ kind: "text", text: "Simulation" }],
      created_at: "2027-01-01T09:00:00Z", workload_view: view,
    });
    expect(message.workload_view).toBeUndefined();
    expect(message.content_blocks).toHaveLength(1);
  }
});

it("groups multiple parents while displaying shared capacity only once", () => {
  const batch = workloadViewSchema.parse({ kind: "batch", week: 1, search_limited: false, options: [{
    method: "split", changes: [], splits: [split, {
      ...split, task: "Invoices", parts: split.parts.map(p => ({ ...p, title: p.title + " invoices" })),
    }], split_started: null, overload_before: 4, overload_after: 0, loads: [
      { member: "Minh", week: 1, before: 44, after: 40, capacity: 40 },
      { member: "Lan", week: 1, before: 32, after: 36, capacity: 36 },
    ],
  }] });
  renderWithAppProviders(<WorkloadPanel message={{ workload_view: batch }} />, "en");
  expect(screen.getAllByText("At capacity")).toHaveLength(2);
  fireEvent.click(screen.getByText("Task split · Invoices · 2 parts"));
  expect(screen.getByText("Verify invoices · 2 h")).toBeVisible();
  expect(screen.getByText("Verify · 2 h")).not.toBeVisible();
  expect(screen.queryByRole("radio")).toBeNull();
});
