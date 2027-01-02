import { fireEvent, screen, within } from "@testing-library/react";
import { expect, it, vi } from "vitest";
import { renderWithAppProviders } from "@/test/render";
import { WorkloadBlocks } from "../blocks/workload-blocks";
import { workloadLayoutSchema } from "../workload-layout";
import cases from "./layout-cases.json";
import Presentation from "./workload-panel";

it("matches the server's layout cases", () => {
  for (const [valid, raw] of cases) expect(workloadLayoutSchema.safeParse(raw).success).toBe(valid);
});

const loads = [
  { member: "Lan", week: 5, before: 9, after: 3, capacity: 0 },
  { member: "Lan", week: 4, before: 42, after: 41, capacity: 40 },
];
const layout = workloadLayoutSchema.parse({
  blocks: ["table", "metrics", "bars", "timeline"], columns: ["spare", "after"],
});

it("keeps panels independent and counts members once across weeks", () => {
  renderWithAppProviders(<>
    <Presentation layout={layout} loads={loads} />
    <Presentation layout={layout} loads={[{...loads[0], member: "Minh", after: 0}]} />
  </>, "en");
  const [a, b] = screen.getAllByRole("table");
  expect(within(a).getByText("-3 h")).toBeVisible();
  expect(within(b).queryByText("-3 h")).toBeNull();
  expect(screen.getByText("1 → 1")).toBeVisible();
  expect(screen.getByText("11 → 4 h")).toBeVisible();
  expect(loads[0].week).toBe(5);
  expect(screen.getAllByRole("region")[0]).toHaveAttribute("tabindex", "0");
});

it("loads the opt-in renderer while keeping the ranked controls", async () => {
  vi.stubEnv("NEXT_PUBLIC_GENERATIVE_UI_WORKLOAD", "true");
  try {
    renderWithAppProviders(<WorkloadBlocks loads={loads} layout={layout}
      comparison={<button>Choose</button>} />);
    expect(await screen.findByRole("region")).toBeVisible();
    expect(screen.getByRole("button")).toHaveTextContent("Choose");
  } finally { vi.unstubAllEnvs(); }
});

it("aggregates only displayed simulated hours in chronological order", () => {
  const layout = workloadLayoutSchema.parse({ blocks: ["area"] });
  const { container } = renderWithAppProviders(<Presentation layout={layout}
    loads={[...loads, { ...loads[1], member: "Minh", after: 5 }]} />);
  expect(Array.from(container.querySelectorAll("figure li"), li => li.textContent))
    .toEqual(["Tuần 4 46 h", "Tuần 5 3 h"]);
  expect(container.querySelectorAll("circle")).toHaveLength(2);
});

it("renders nested V2 leaves once in reading order", () => {
  const tree = workloadLayoutSchema.parse({
    version: "2", blocks: ["metrics", "table"], columns: ["after"],
    root: { type: "column", children: ["metrics", { type: "section", children: ["table"] }] },
  });
  renderWithAppProviders(<Presentation layout={tree} loads={loads} />);
  const table = screen.getByRole("table");
  expect(table.closest('[data-layout="column"] [data-layout="section"]')).toBeTruthy();
  expect(table.closest('[data-layout="column"]')?.firstElementChild?.tagName).toBe("DL");
});

it("uses validated grid and weighted tracks", () => {
  const tree = workloadLayoutSchema.parse({
    version: "2", blocks: ["metrics", "donut", "grouped"],
    root: { type: "grid", columns: 2, children: ["metrics",
      { type: "row", weights: [1, 2], children: ["donut", "grouped"] }] },
  });
  const { container } = renderWithAppProviders(<Presentation layout={tree} loads={loads} />);
  expect(container.querySelector('[data-layout="grid"]')).toHaveStyle("--tracks: repeat(2, minmax(0, 1fr))");
  expect(container.querySelector('[data-layout="row"]')).toHaveStyle("--tracks: minmax(0, 1fr) minmax(0, 2fr)");
});

it("moves focus between tabs and discloses the detail table", () => {
  const tree = workloadLayoutSchema.parse({
    version: "2", blocks: ["bars", "table"], columns: ["after"],
    root: { type: "tabs", children: ["bars", { type: "collapsible", children: ["table"] }] },
  });
  renderWithAppProviders(<Presentation layout={tree} loads={loads} />, "en");
  const [first, second] = screen.getAllByRole("tab");
  fireEvent.keyDown(first, { key: "ArrowRight" });
  expect(second).toHaveFocus();
  expect(second).toHaveAttribute("aria-selected", "true");
  fireEvent.click(within(screen.getByRole("tabpanel")).getByText("Details"));
  expect(screen.getByRole("table")).toBeVisible();
});
