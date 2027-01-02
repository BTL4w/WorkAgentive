import { screen, within } from "@testing-library/react";
import { expect, it } from "vitest";
import { renderWithAppProviders } from "@/test/render";
import { workloadLayoutSchema } from "../workload-layout";
import { WorkloadBlocks } from "./workload-blocks";

const loads = [
  { member: "Minh", week: 5, before: 28, after: 36, capacity: 40 },
  { member: "Minh", week: 4, before: 64, after: 56, capacity: 40 },
];

it("renders ordered, computed blocks without reordering evidence", () => {
  const layout = workloadLayoutSchema.parse({
    blocks: ["timeline", "table", "metrics"], columns: ["spare", "after"], group_by: "member",
  });
  renderWithAppProviders(<WorkloadBlocks layout={layout} loads={loads} />, "en");
  const table = screen.getByRole("table");
  expect(within(table).getAllByRole("columnheader").slice(1).map(c => c.textContent))
    .toEqual(["Spare / short", "After"]);
  expect(within(table).getByText("-16 h")).toBeVisible();
  expect(screen.getByText("24 → 16 h")).toBeVisible();
  expect(screen.getByRole("list").compareDocumentPosition(table) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  expect(loads[0].week).toBe(5);
});

it("rejects injected actions and keeps the original load bars", () => {
  const layout = workloadLayoutSchema.optional().catch(undefined).parse({ blocks: ["bars"], action: "approve" });
  renderWithAppProviders(<WorkloadBlocks layout={layout} loads={loads} />);
  expect(screen.getByText("Vượt 16 h")).toBeVisible();
  expect(screen.queryByRole("button")).toBeNull();
});

it("keeps exact hours and the visual load comparison together", () => {
  const layout = workloadLayoutSchema.parse({
    blocks: ["recommendation", "comparison", "table", "bars"],
    columns: ["before", "after", "spare"],
  });
  renderWithAppProviders(<WorkloadBlocks layout={layout} loads={loads}
    recommendation={<strong>Preferred</strong>} comparison={<p>Compare</p>} />, "en");
  expect(screen.getByRole("table")).toBeVisible();
  expect(screen.getByRole("list")).toBeVisible();
  expect(screen.getByText("-16 h")).toBeVisible();
});
