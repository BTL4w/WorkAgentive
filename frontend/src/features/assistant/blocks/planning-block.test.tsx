import { fireEvent, screen, within } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { jsonResponse, renderWithAppProviders } from "@/test/render";
import { adaptiveDraft, adaptiveProposal, adaptiveProposalBlock } from "./adaptive-planning.test-fixtures";
import { PlanningBlock } from "./planning-block";

afterEach(() => vi.unstubAllGlobals());

it("shows the exact prepared review and opens its bound draft for revision", async () => {
  const fetch = vi.fn(async (input: unknown) => jsonResponse(
    String(input).includes("/proposals/") ? adaptiveProposal : adaptiveDraft,
  ));
  vi.stubGlobal("fetch", fetch);
  const onEdit = vi.fn();
  const onRevise = vi.fn();
  renderWithAppProviders(
    <PlanningBlock
      block={adaptiveProposalBlock}
      canManage
      onEdit={onEdit}
      onRevise={onRevise}
      onApprove={vi.fn()}
      onReject={vi.fn()}
      onDraftAction={vi.fn()}
    />,
    "en",
  );
  const review = await screen.findByRole("region", { name: "Prepared planning review" });
  expect(within(review).getByText("Publish course")).toBeVisible();
  expect(within(review).getByText(/2026-12-15.*2026-12-16/)).toBeVisible();
  expect(within(review).getByText("Evaluate the pilot")).toBeVisible();
  expect(within(review).getByText("Outside the preparation horizon")).toBeVisible();
  expect(screen.queryByRole("button", { name: "Edit manually" })).not.toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "Open source draft to revise" }));
  expect(await screen.findByText("Revise draft")).toBeVisible();
  expect(fetch.mock.calls.map(([input]) => String(input)).filter((url) => url !== "/api/v1/me")).toEqual([
    expect.stringContaining(`/proposals/${adaptiveProposal.proposal_id}/versions/3`),
    expect.stringContaining(`/planning-drafts/${adaptiveDraft.draft_id}/versions/2`),
  ]);
  expect(onEdit).not.toHaveBeenCalled();
  expect(onRevise).not.toHaveBeenCalled();
});

it("refuses draft actions if the exact source fingerprint differs from the prepared review", async () => {
  vi.stubGlobal("fetch", vi.fn(async (input: unknown) => jsonResponse(
    String(input).includes("/proposals/") ? adaptiveProposal : { ...adaptiveDraft, fingerprint: "f".repeat(64) },
  )));
  const onDraftAction = vi.fn();
  renderWithAppProviders(
    <PlanningBlock
      block={adaptiveProposalBlock}
      canManage
      onEdit={vi.fn()}
      onRevise={vi.fn()}
      onApprove={vi.fn()}
      onReject={vi.fn()}
      onDraftAction={onDraftAction}
    />,
    "en",
  );
  fireEvent.click(await screen.findByRole("button", { name: "Open source draft to revise" }));
  expect(await screen.findByRole("alert")).toHaveTextContent("Planning content is unavailable");
  expect(screen.queryByText("Revise draft")).not.toBeInTheDocument();
  expect(onDraftAction).not.toHaveBeenCalled();
});
