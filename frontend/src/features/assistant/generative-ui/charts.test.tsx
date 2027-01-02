import { SeriesChart } from "./series-chart";
import { TrendChart } from "./trend-chart";
import { screen } from "@testing-library/react";
import { expect, it } from "vitest";
import { renderWithAppProviders } from "@/test/render";
import { ShareChart } from "./share-chart";

it.each([false, true])("shows shares, including zero labels, donut=%s", donut => {
  const rows = [{ label: "A", value: 3 }, { label: "B", value: 1 }, { label: "C", value: 0 }];
  const { container } = renderWithAppProviders(
    <ShareChart title="Hours" rows={rows} donut={donut} unavailable="Empty" unit=" h" />, "en");
  expect(container.querySelectorAll("path")).toHaveLength(2);
  expect(screen.getByText("3 h · 75%")).toBeVisible();
  expect(screen.getByText("0 h · 0%")).toBeVisible();
  expect(Boolean(screen.queryByText("4 h"))).toBe(donut);
});

it("does not invent shares for an empty total", () => {
  renderWithAppProviders(<ShareChart title="Hours" rows={[{label: "A", value: 0}]} donut unavailable="Empty" />);
  expect(screen.getByText("Empty")).toBeVisible();
});

it.each([false, true])("uses chronological spacing for uneven intervals, area=%s", filled => {
  const points = [5, 1, 2].map(time => ({ time, label: "W" + time, value: 0 }));
  const { container } = renderWithAppProviders(
    <TrendChart title="Hours" points={points} filled={filled} unavailable="Empty" />);
  expect(Array.from(container.querySelectorAll("circle"), c => c.getAttribute("cx"))).toEqual(["14", "87", "306"]);
  expect(container.querySelectorAll("path[fill-opacity]")).toHaveLength(filled ? 1 : 0);
  expect(container.innerHTML).not.toContain("NaN");
});

it("requires at least two dates", () => {
  renderWithAppProviders(<TrendChart title="Due" points={[{ time: 1, value: 2, label: "Today" }]}
    filled unavailable="Missing history" />);
  expect(screen.getByText("Missing history")).toBeVisible();
});

it.each([false, true])("scales all members against the same maximum, stacked=%s", stacked => {
  const rows = [{ label: "A", values: [3, 1] }, { label: "B", values: [2, 0] }];
  renderWithAppProviders(<SeriesChart title="Team" rows={rows} series={["Used", "Free"]}
    stacked={stacked} unit=" h" />);
  expect(screen.getByTitle("Used · 3 h")).toHaveStyle({ width: stacked ? "75%" : "100%" });
  expect(screen.getByTitle("Free · 0 h")).toHaveStyle({ width: "0%" });
});
