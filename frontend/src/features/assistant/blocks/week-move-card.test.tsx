import { WorkloadPanel } from "./workload-panel";
import { fireEvent, screen } from "@testing-library/react";
import { expect, it, vi } from "vitest";
import { renderWithAppProviders } from "@/test/render";
import { teamBalanceSchema, type WeekMove } from "../contracts";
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

it("presents the verified people and risks and submits only the reassignment decision", async () => {
  const transfer = {
    ...card, task_title: "Load", week: 1, hours: 14, due: "2030-01-13",
    source: "Minh", target: "Lan", skills: ["SQL"], open_links: 2, in_progress: true,
  };
  const decide = vi.fn().mockResolvedValue({ ...transfer, status: "APPLIED", applied_version: 2 });
  renderWithAppProviders(<WeekMoveCard card={transfer} decide={decide} />);
  expect(screen.getByRole("region", { name: "Duyệt đổi người phụ trách" })).toBeVisible();
  expect(screen.getByText("Minh → Lan")).toBeVisible();
  expect(screen.getByText(/Kỹ năng đã xác minh · SQL/)).toBeVisible();
  expect(screen.getByText(/2 quan hệ phụ thuộc/)).toBeVisible();
  expect(screen.getByText(/Cần bàn giao/)).toBeVisible();
  fireEvent.click(screen.getByRole("button", { name: "Phê duyệt" }));
  expect(decide).toHaveBeenCalledWith(card.id, "APPROVE");
  expect(await screen.findByText("Đã đổi người phụ trách · phiên bản 2")).toBeVisible();
  expect(screen.queryByRole("button")).not.toBeInTheDocument();
});

const plan = {
    id: card.id, project: card.project, week: 1, expires_at: card.expires_at,
    status: "PENDING" as const, applied_versions: [], overload_before: 8, overload_after: 0,
    changes: [
      { task: "Load", source: "Minh", target: "Lan", source_week: 1, target_week: 1,
        hours: 6, due: "2030-01-13", skills: ["SQL"], open_links: 1, in_progress: true },
      { task: "Export", source: "Minh", target: "Minh", source_week: 1, target_week: 2,
        hours: 4, due: null, skills: [], open_links: 0, in_progress: false },
    ],
    loads: [
      { member: "Minh", week: 1, before: 48, after: 38, capacity: 40 },
      { member: "Lan", week: 1, before: 0, after: 6, capacity: 40 },
      { member: "Minh", week: 2, before: 8, after: 12, capacity: 40 },
    ],
  };

it("keeps every change available in a large approval", () => {
  const changes = Array.from({ length: 40 }, (_, i) => ({ ...plan.changes[0]!, task: `Task ${i + 1}` }));
  const large = teamBalanceSchema.parse({ ...plan, changes });
  expect(teamBalanceSchema.safeParse({ ...plan, changes: changes.concat(changes) }).success).toBe(false);
  renderWithAppProviders(<WeekMoveCard card={large} decide={vi.fn()} />);
  const last = screen.getByText(/Task 40 ·/);
  expect(last).not.toBeVisible();
  fireEvent.click(screen.getByText("Chi tiết 40 công việc"));
  expect(last).toBeVisible();
});

it("shows cumulative loads and approves all edits through one immutable card ID", async () => {
  const decide = vi.fn().mockResolvedValue({ ...plan, status: "APPLIED", applied_versions: [2, 3] });
  renderWithAppProviders(<WeekMoveCard card={plan} decide={decide} />);
  expect(screen.getByText("8 → 0 h")).toBeVisible();
  expect(screen.getByText("Minh → Lan")).toBeVisible();
  expect(screen.getByText("Minh · Tuần 1 → Tuần 2")).toBeVisible();
  expect(screen.getByText("38")).toBeVisible();
  fireEvent.click(screen.getByRole("button", { name: "Duyệt toàn bộ" }));
  expect(decide).toHaveBeenCalledWith(plan.id, "APPROVE");
  expect(await screen.findByText("Đã cập nhật 2 công việc")).toBeVisible();
  expect(screen.queryByRole("button")).not.toBeInTheDocument();
});

it("compares ten simulations and expands details without any decision controls", () => {
  const options = Array.from({ length: 10 }, (_, i) => ({
    ...plan, changes: [{ ...plan.changes[0], task: `Task ${i + 1}` }, plan.changes[1]],
  }));
  renderWithAppProviders(<WorkloadPanel message={{ team_comparison: {
    priority: "BALANCE", week: 1, search_limited: true, options,
  } }} />);
  expect(screen.getByRole("radiogroup", { name: "So sánh phương án" })).toBeVisible();
  expect(screen.getAllByRole("radio")).toHaveLength(10);
  expect(screen.getByText(/Đã giới hạn tìm kiếm/)).toBeVisible();
  expect(screen.queryByRole("button")).not.toBeInTheDocument();
  expect(screen.getByRole("radio", { name: "Phương án 1" })).toBeChecked();
  fireEvent.click(screen.getByRole("radio", { name: "Phương án 10" }));
  fireEvent.click(screen.getByText("Đổi người · 1 việc · 6 h"));
  const taskItem = screen.getAllByText("Task 10").find(el => el.closest("li"));
  expect(taskItem).toBeVisible();
  expect(taskItem?.closest("li")).toHaveTextContent("6 h");
  expect(screen.getAllByText("Task 1").every(el => !el.closest("li"))).toBe(true);
  expect(screen.getByText("Minh → Lan")).toBeVisible();
  expect(screen.getByText("Còn 2 h")).toBeVisible();
});

it("shows split scope and dependency order before one bound decision", async () => {
  const split = {
    id: card.id, project: "Launch", week: 1, expires_at: card.expires_at,
    status: "PENDING" as const, applied_versions: [], total: 12, remaining: 8,
    source: "Minh", task: "Import", due: "2030-01-13", external_links: 1,
    parts: ["Load", "Check"].map((title, index) => ({
      title, deliverable: title, skills: ["SQL"], depends_on: index ? [1] : [], hours: 4,
    })),
    owners: ["Minh", "Lan"], loads: [{ member: "Lan", before: 6, after: 10, capacity: 40 }],
  };
  const decide = vi.fn().mockResolvedValue({ ...split, status: "APPLIED", applied_versions: [1, 1] });
  renderWithAppProviders(<WeekMoveCard card={split} decide={decide} />);
  expect(screen.getByText(/12 giờ ban đầu · 8 giờ còn lại/)).toBeVisible();
  expect(screen.getByText("Sau phần 1")).toBeVisible();
  fireEvent.click(screen.getByRole("button", { name: "Duyệt toàn bộ" }));
  expect(decide).toHaveBeenCalledWith(split.id, "APPROVE");
  expect(await screen.findByText("Đã tạo 2 việc thành phần")).toBeVisible();
});
