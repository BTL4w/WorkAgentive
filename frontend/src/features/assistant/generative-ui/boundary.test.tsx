import { render, screen, waitFor } from "@testing-library/react";
import { lazy } from "react";
import { expect, it, vi } from "vitest";
import { PanelBoundary } from "./boundary";

it("keeps the existing panel and unrelated controls usable if the presentation chunk fails", async () => {
  const Missing = lazy(async () => { throw new Error("unavailable chunk"); });
  const caught = vi.fn();
  render(<>
    <button>Review</button>
    <PanelBoundary fallback={<p>Original answer</p>}><Missing /></PanelBoundary>
    <PanelBoundary fallback={null}><p>Other panel</p></PanelBoundary>
  </>, { onCaughtError: caught });
  expect(screen.getByText("Original answer")).toBeVisible();
  await waitFor(() => expect(caught).toHaveBeenCalled());
  expect(screen.getByText("Original answer")).toBeVisible();
  expect(screen.getByText("Other panel")).toBeVisible();
  expect(screen.getByRole("button")).toBeEnabled();
});
