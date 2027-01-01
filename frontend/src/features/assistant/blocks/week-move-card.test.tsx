import { fireEvent, screen } from "@testing-library/react";
import { expect, it, vi } from "vitest";
import { renderWithAppProviders } from "@/test/render";
import type { WeekMove } from "../contracts";
import { WeekMoveCard } from "./week-move-card";

const card: WeekMove = {
  id: "11111111-1111-4111-8111-111111111111", project: "Launch", task: "Import",
  source_week: 1, target_week: 2, source_before: 48, source_after: 34, source_capacity: 40,
  target_before: 8, target_after: 22, target_capacity: 40, due: null, status: "PENDING",
  expires_at: new Date(Date.now() + 600000).toISOString(), applied_version: null,
};

it.each([
  ["Phê duyệt", "APPROVE", "APPLIED", "Đã chuyển việc · phiên bản 2"],
  ["Từ chối", "REJECT", "REJECTED", "Đã từ chối"],
  ["Điều chỉnh", "REVISE", "REVISE", "Đã đóng để điều chỉnh"],
])("submits the immutable decision %s", async (label, decision, status, final) => {
  const decide = vi.fn().mockResolvedValue({ ...card, status, applied_version: 2 });
  renderWithAppProviders(<WeekMoveCard card={card} decide={decide} />);
  expect(screen.getByText(/Chưa đặt hạn giao/)).toBeVisible();
  fireEvent.click(screen.getByRole("button", { name: label }));
  expect(decide).toHaveBeenCalledWith(card.id, decision);
  expect(await screen.findByText(final)).toBeVisible();
  expect(screen.queryByRole("button")).not.toBeInTheDocument();
});

it("does not claim success on a lost response", async () => {
  renderWithAppProviders(<WeekMoveCard card={card} decide={vi.fn().mockRejectedValue(new Error())} />, "en");
  fireEvent.click(screen.getByRole("button", { name: "Approve" }));
  expect(await screen.findByRole("alert")).toHaveTextContent("Result unconfirmed");
  expect(screen.queryByRole("button")).not.toBeInTheDocument();
});
