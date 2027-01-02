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
