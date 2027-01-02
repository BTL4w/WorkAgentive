import { fireEvent, screen } from "@testing-library/react";
import { expect, it, vi } from "vitest";
import { renderWithAppProviders } from "@/test/render";
import { assistantMessageSchema, workloadReviewSchema, workloadViewSchema, type WorkloadOption } from "../contracts";
import { SchedulePanel, WorkloadPanel } from "./workload-panel";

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

it("retains the combined panel and daily warning with a verified destination end", () => {
  const move = { ...plan.changes[1], due: "2030-01-16", target_end: "2030-01-20" };
  const view = workloadViewSchema.parse({
    ...combined, options: [{ ...plan, changes: [plan.changes[0], move] }],
  });
  renderWithAppProviders(<WorkloadPanel message={{ workload_view: view }} />);
  fireEvent.click(screen.getByText(/Dời tuần · 1 việc/));
  expect(screen.getByText(/Hãy kiểm tra lịch từng ngày/)).toBeVisible();
});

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

const review = workloadReviewSchema.parse({
  id: "11111111-1111-4111-8111-111111111111", option: 2, project: "Launch",
  week: 1, status: "PENDING", expires_at: new Date(Date.now() + 600000).toISOString(),
  plan: { ...plan, method: "mixed", splits: [], split_started: null },
});

it("binds the second row to the message and waits for a separate approval", async () => {
  const prepare = vi.fn().mockResolvedValue(review);
  const decide = vi.fn().mockResolvedValue({ ...review, status: "APPLIED" });
  const message = {
    id: "source",
    team_comparison: {
      week: 1, priority: "BALANCE" as const, search_limited: false,
      options: [plan.changes.slice(0, 1), plan.changes].map(changes => ({
        changes, loads: plan.loads, overload_before: 26, overload_after: 0,
      })),
    },
  };
  renderWithAppProviders(<WorkloadPanel message={message} actions={{ prepare, decide }} />);
  fireEvent.click(screen.getByRole("radio", { name: "Phương án 2" }));
  expect(prepare).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole("button", { name: "Xem trước phương án 2" }));
  expect(prepare).toHaveBeenCalledWith("source", 2);
  const approve = await screen.findByRole("button", { name: "Duyệt toàn bộ" });
  expect(screen.getByText("Load")).toBeVisible();
  expect(screen.getByText("Review")).toBeVisible();
  expect(decide).not.toHaveBeenCalled();
  fireEvent.click(approve);
  expect(decide).toHaveBeenCalledWith(review.id, "APPROVE");
  expect(await screen.findByText("Đã áp dụng toàn bộ phương án")).toBeVisible();
  expect(screen.queryByRole("button")).toBeNull();
});

it("restores a pending review and never reports success after a failed decision", async () => {
  const decide = vi.fn().mockRejectedValue(new Error("offline"));
  renderWithAppProviders(<WorkloadPanel message={{ workload_review: review }}
    actions={{ prepare: vi.fn(), decide }} />);
  fireEvent.click(screen.getByRole("button", { name: "Từ chối" }));
  expect(decide).toHaveBeenCalledWith(review.id, "REJECT");
  expect(await screen.findByRole("alert")).toBeVisible();
  expect(screen.getByText("Chờ duyệt")).toBeVisible();
  expect(screen.queryByText("Đã áp dụng toàn bộ phương án")).toBeNull();
});

it("flags the daily schedule check for a dated week move even when weekly hours fit", () => {
  const move = { ...plan.changes[1], due: "2030-01-17" };
  const card = workloadReviewSchema.parse({
    ...review, plan: { ...review.plan, method: "schedule", changes: [move] },
  });
  renderWithAppProviders(<WorkloadPanel message={{ workload_review: card }} />);
  expect(screen.getByText(/Tải theo tuần chưa cho biết ngày hoàn thành/)).toBeVisible();
  expect(screen.getByText(/Giữ hạn giao 17/)).toBeVisible();
});

it("keeps each move separate and drafts only a recheck for the eligible task", () => {
  const onDraft = vi.fn();
  const loads = [
    { member: "Quân", week: 4, before: 64, after: 56, capacity: 40 },
    { member: "Quân", week: 5, before: 28, after: 36, capacity: 40 },
  ];
  const check = {
    start: "2027-01-25", end: "2027-01-31", due: "2027-01-31",
    blocked_by: 0, blocks: 0, uncertain_links: 0, checked_links: 0,
  };
  renderWithAppProviders(<SchedulePanel onDraft={onDraft} preview={{ limited: true, trials: [
    { loads, review_week: 5, tasks: [{ title: "Sync", check: { ...check, deadline: "CLEAR" } }] },
    { loads, review_week: null, tasks: [{ title: "Pack", check: {
      ...check, due: "2027-01-27", deadline: "WITHIN_WEEK", uncertain_links: 1,
    } }] },
  ] }} />);
  expect(screen.getByText("Vượt 16 h", { selector: "details[open] small" })).toBeVisible();
  expect(screen.getByText("Còn 4 h", { selector: "details[open] small" })).toBeVisible();
  fireEvent.click(screen.getByText(/Pack/));
  expect(screen.getByText(/cần kiểm tra ngày hoàn thành.*phụ thuộc/)).toBeVisible();
  fireEvent.click(screen.getByRole("button", { name: "Soạn yêu cầu duyệt" }));
  expect(onDraft).toHaveBeenCalledWith(expect.stringContaining("“Sync” từ tuần 4 sang tuần 5"));
});

it("omits the daily warning when a moved task is due at the end of the destination week", () => {
  const move = { ...plan.changes[1], due: "2030-01-20", target_end: "2030-01-20" };
  const view = workloadViewSchema.parse({
    ...combined, options: [{ ...plan, changes: [plan.changes[0], move] }],
  });
  renderWithAppProviders(<WorkloadPanel message={{ workload_view: view }} />);
  fireEvent.click(screen.getByText(/Dời tuần · 1 việc/));
  expect(screen.queryByText(/Hãy kiểm tra lịch từng ngày/)).not.toBeInTheDocument();
});

it("keeps a verified preview and its warning when layout input is invalid", () => {
  const message = assistantMessageSchema.parse({
    id: "11111111-1111-4111-8111-111111111111", sequence: 1, role: "ASSISTANT",
    content_blocks: [{ kind: "text", text: "Simulation" }],
    created_at: "2027-01-01T09:00:00Z", workload_view: combined,
    workload_layout: { blocks: ["table"], columns: ["after"], action: "APPROVE" },
  });
  expect(message.workload_layout).toBeUndefined();
  renderWithAppProviders(<WorkloadPanel message={message} />);
  expect(screen.getByText("Quá tải · 26 → 0 h")).toBeVisible();
  expect(screen.getByText("Còn 30 h")).toBeVisible();
  expect(screen.queryByRole("button")).toBeNull();
});

it("switches ranked options with an agent-selected table and preserves the review number", () => {
  const prepare = vi.fn().mockReturnValue(new Promise(() => {}));
  const view = workloadViewSchema.parse({ ...combined, kind: "strategies", options: [
    { ...plan, method: "split", changes: [] },
    { ...plan, method: "transfers", splits: [], split_started: null, changes: [plan.changes[0]] },
  ] });
  renderWithAppProviders(<WorkloadPanel message={{ id: "message", workload_view: view,
    workload_layout: { version: "1", blocks: ["recommendation", "table", "comparison"],
      columns: ["spare"], group_by: "week" } }} actions={{ prepare, decide: vi.fn() }} />, "en");
  expect(screen.getByText("Preferred · Task split")).toBeVisible();
  expect(screen.getByRole("radiogroup", { name: "Compare options" })).toBeVisible();
  expect(screen.getAllByRole("table")).toHaveLength(1);
  fireEvent.click(screen.getByRole("radio", { name: "Reassignments" }));
  expect(prepare).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole("button"));
  expect(prepare).toHaveBeenCalledWith("message", 2);
});

it("highlights real task differences, separates preferred from selected, and hides zero risks", () => {
  const shared = [
    { task: "Gộp tuyến trùng", source: "Quân", target: "Trang", source_week: 4, target_week: 4,
      hours: 8, due: "2027-01-24", skills: ["SQL"], in_progress: false, open_links: 0 },
    { task: "Tổng hợp thời gian chờ", source: "Quân", target: "Trang", source_week: 4, target_week: 4,
      hours: 10, due: "2027-01-24", skills: ["SQL"], in_progress: false, open_links: 0 },
  ];
  const loads = [
    { member: "Trang", week: 4, before: 0, after: 30, capacity: 36 },
    { member: "Quân", week: 4, before: 64, after: 34, capacity: 40 },
  ];
  renderWithAppProviders(<WorkloadPanel message={{
    id: "m1",
    team_comparison: {
      week: 4, priority: "BALANCE", search_limited: true, ranking_reason: "FEWER_CHANGES",
      options: [
        { overload_before: 24, overload_after: 0, loads,
          changes: [...shared, { ...shared[0], task: "Kiểm tra dữ liệu GPS", hours: 12 }] },
        { overload_before: 24, overload_after: 0, loads,
          changes: [...shared, { ...shared[0], task: "Kiểm tra dữ liệu GPS", hours: 7 },
            { ...shared[0], task: "Rà soát định mức tuyến", hours: 5 }] },
        { overload_before: 24, overload_after: 0, loads,
          changes: [...shared, { ...shared[0], task: "Kiểm tra dữ liệu GPS", hours: 7 },
            { ...shared[0], task: "Chuẩn hóa mã kho", hours: 5 }] },
      ],
    },
    workload_layout: { version: "1", blocks: ["recommendation", "comparison", "bars"], columns: [], group_by: "week" },
  }} actions={{ prepare: vi.fn(), decide: vi.fn() }} />);

  // Shared overload is shown once in the header, not repeated in each card or recommendation strip.
  expect(screen.getAllByText("Quá tải · 24 → 0 h")).toHaveLength(1);
  // Zero-value risk chips are omitted when no option has started tasks or open links.
  expect(screen.queryByText(/đang làm/i)).toBeNull();
  expect(screen.queryByText(/liên kết mở/i)).toBeNull();
  // Option #1 displays backend-verified ranking reason; #2 and #3 display their distinguishing tasks.
  expect(screen.getAllByText("Ít thay đổi nhất")).toHaveLength(2); // recommendation strip + card #1
  expect(screen.getByText("Rà soát định mức tuyến")).toBeVisible();
  expect(screen.getByText("Chuẩn hóa mã kho")).toBeVisible();
  // Selecting option #2 keeps recommendation on #1 while marking #2 as currently viewing.
  fireEvent.click(screen.getByRole("radio", { name: "Phương án 2" }));
  expect(screen.getByRole("radio", { name: "Phương án 2" })).toBeChecked();
  expect(screen.getByText("Đang xem")).toBeVisible();
  expect(screen.getByText("Đề xuất")).toBeVisible();
  expect(screen.getByRole("button", { name: "Xem trước phương án 2" })).toBeVisible();
});

it("does not invent a ranking reason when the backend omits ranking_reason and surfaces non-zero risks", () => {
  const loads = [
    { member: "Trang", week: 4, before: 20, after: 36, capacity: 36 },
    { member: "Quân", week: 4, before: 64, after: 40, capacity: 40 },
  ];
  renderWithAppProviders(<WorkloadPanel message={{
    team_comparison: {
      week: 4, priority: "CONTINUITY", search_limited: false,
      options: [
        { overload_before: 24, overload_after: 0, loads,
          changes: [{ task: "Task A", source: "Quân", target: "Trang", source_week: 4, target_week: 4,
            hours: 16, due: "2027-01-24", skills: ["SQL"], in_progress: true, open_links: 0 }] },
        { overload_before: 24, overload_after: 4, loads,
          changes: [{ task: "Task B", source: "Quân", target: "Trang", source_week: 4, target_week: 4,
            hours: 12, due: "2027-01-24", skills: ["SQL"], in_progress: false, open_links: 2 }] },
      ],
    },
  }} />);

  expect(screen.queryByText("Ít thay đổi nhất")).toBeNull();
  expect(screen.queryByText("Giảm quá tải nhiều nhất")).toBeNull();
  expect(screen.getByText("1 đang làm")).toBeVisible();
  expect(screen.getByText("2 liên kết mở")).toBeVisible();
  expect(screen.getByText("Hết quá tải")).toBeVisible();
  expect(screen.getByText("Còn 4 h quá tải")).toBeVisible();
});
