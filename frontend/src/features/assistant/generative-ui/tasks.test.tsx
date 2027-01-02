import { fireEvent, screen, within } from "@testing-library/react";
import { expect, it } from "vitest";
import { renderWithAppProviders } from "@/test/render";
import { WorkEvidenceBlock } from "../blocks/work-evidence-block";
import { assistantMessageSchema, workEvidenceBlockSchema } from "../contracts";
import { taskViewSchema } from "../task-layout";

const ids = ["efbf46ca-557a-48cb-ad7f-89a346ffa320", "f70dd761-a8c3-4900-b569-023ebfe6bbfa"];
const block = workEvidenceBlockSchema.parse({
  kind: "work_evidence", summary: "Only one page.",
  evidence: ids.map(id => ({ evidence_id: id, resource_id: id, resource_type: "TASK", version: 2 })),
});
const layout = { blocks: ["table", "metrics", "bars"], columns: ["due_date", "status"], group_by: "status" };
const view = taskViewSchema.parse({
  scope: "displayed_rows", layout, limited: true,
  rows: [
    { evidence_id: ids[0], title: "<img src=x> **Review**", status: "DONE", version: 2, due_date: "2027-01-01" },
    { evidence_id: ids[1], title: "Check", status: "IN_PROGRESS", version: 2, due_date: null },
  ],
});
const message = {
  id: ids[0], sequence: 1, role: "ASSISTANT", content_blocks: [block],
  created_at: "2027-01-01T00:00:00Z", task_view: view,
};

it("binds only matching citations and discards invalid views without losing evidence", () => {
  expect(assistantMessageSchema.parse(message).task_view).toEqual(view);
  for (const bad of [
    { rows: [] }, { rows: [...view.rows].reverse() }, { rows: [view.rows[0], view.rows[0]] },
    { rows: [{ ...view.rows[0], version: 1 }, view.rows[1]] },
    { layout: { ...layout, columns: ["url"] } }, { layout: { ...layout, on: "approve" } },
    { layout: { ...layout, group_by: null } }, { layout: { ...layout, blocks: ["bars"] } },
  ]) {
    const parsed = assistantMessageSchema.parse({ ...message, task_view: { ...view, ...bad } });
    expect(parsed.task_view).toBeUndefined();
    expect(parsed.content_blocks).toEqual([block]);
  }
});

it("shows literal task titles, UTC calendar dates, partial coverage and source details", async () => {
  renderWithAppProviders(<WorkEvidenceBlock block={block} view={view} />, "en");
  const table = await screen.findByRole("table", { name: "Task" });
  expect(within(table).getAllByRole("columnheader").map(el => el.textContent))
    .toEqual(["Task", "Due date", "Status"]);
  expect(within(table).getByText("<img src=x> **Review**")).toBeVisible();
  expect(screen.queryByRole("img")).toBeNull();
  expect(within(table).getByText("Jan 1, 2027")).toBeVisible();
  expect(within(table).getByText("No due date")).toBeVisible();
  expect(screen.getByText(/Source coverage/)).toBeVisible();
  expect(screen.getByText("Without a due date").nextElementSibling).toHaveTextContent("1");
  expect(within(screen.getByRole("list", { name: "Task" })).getAllByRole("listitem")).toHaveLength(2);
  fireEvent.click(screen.getByText("Original answer and sources"));
  expect(screen.getByText("Only one page.")).toBeVisible();
});

it("renders the requested Vietnamese order and reverts to evidence alone", async () => {
  const reversed = taskViewSchema.parse({ ...view, layout: { blocks: ["table"], columns: ["status", "due_date"] } });
  const screenView = renderWithAppProviders(<WorkEvidenceBlock block={block} view={reversed} />);
  const table = await screen.findByRole("table");
  expect(within(table).getAllByRole("columnheader").map(el => el.textContent))
    .toEqual(["Công việc", "Trạng thái", "Hạn hoàn thành"]);
  expect(within(table).getByText("Chưa có hạn")).toBeVisible();
  screenView.unmount();
  renderWithAppProviders(<WorkEvidenceBlock block={block} />);
  expect(screen.queryByRole("table")).toBeNull();
  expect(screen.getByText("Only one page.")).toBeVisible();
});

it("counts only cited tasks and keeps the table when too few due dates are known", async () => {
  const chartView = taskViewSchema.parse({ ...view,
    layout: { ...layout, blocks: ["pie", "line", "table"] },
  });
  renderWithAppProviders(<WorkEvidenceBlock block={block} view={chartView} />);
  expect(await screen.findByRole("table")).toBeVisible();
  expect(screen.getAllByText("1 · 50%")).toHaveLength(2);
  expect(screen.getByText("Cần ít nhất hai ngày đến hạn khác nhau.")).toBeVisible();
});
