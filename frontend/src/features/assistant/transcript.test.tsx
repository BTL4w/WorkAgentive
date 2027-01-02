import { fireEvent, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { renderWithAppProviders } from "@/test/render";

import { assistantMessageSchema, type AssistantMessage } from "./contracts";
import { formatWorkedDuration } from "./message-timing";
import { Transcript } from "./transcript";

const callbacks = {
  onEdit: vi.fn(),
  onRevise: vi.fn(),
  onApprove: vi.fn(),
  onReject: vi.fn(),
};

function activityMessage(
  sequence: number,
  labelKey: string,
  workflowRunId?: string,
): AssistantMessage {
  const activityBlock = {
    kind: "activity",
    label_key: labelKey,
    status: "COMPLETED",
    agent_id: "planning",
    ...(workflowRunId ? { workflow_run_id: workflowRunId } : {}),
  } as unknown as AssistantMessage["content_blocks"][number];
  return {
    id: `00000000-0000-4000-8000-${sequence.toString().padStart(12, "0")}`,
    sequence,
    role: "ASSISTANT",
    content_blocks: [activityBlock],
    created_at: `2026-08-18T00:00:${sequence.toString().padStart(2, "0")}Z`,
  };
}

describe("Transcript", () => {
  afterEach(() => vi.unstubAllGlobals());

  it("renders consecutive workflow activities as one visual card", () => {
    renderWithAppProviders(<Transcript
      messages={[
        activityMessage(1, "ai.activity.workflow_policy_checked"),
        activityMessage(2, "ai.activity.workflow_context_loaded"),
        activityMessage(3, "ai.activity.workflow_generating"),
        activityMessage(4, "ai.activity.workflow_schema_validating"),
        activityMessage(5, "ai.activity.workflow_verifying"),
        activityMessage(6, "ai.activity.workflow_generating"),
        activityMessage(7, "ai.activity.workflow_schema_validating"),
        activityMessage(8, "ai.activity.workflow_verifying"),
        activityMessage(9, "ai.activity.workflow_persisting_proposal"),
      ]}
      canManage
      {...callbacks}
    />);

    expect(screen.getAllByText("Trợ lý đang xử lý một bước an toàn")).toHaveLength(1);
    expect(screen.getAllByRole("button", { name: "Xem chi tiết hoạt động" })).toHaveLength(1);
    fireEvent.click(screen.getByRole("button", { name: "Xem chi tiết hoạt động" }));
    expect(screen.getByText("9 bước xử lý dữ liệu công việc đã được kiểm soát")).toBeVisible();
  });

  it("does not group activities across a real conversation message", () => {
    const userMessage: AssistantMessage = {
      id: "10000000-0000-4000-8000-000000000002",
      sequence: 2,
      role: "USER",
      content_blocks: [{ kind: "text", text: "Hãy chỉnh lại kế hoạch" }],
      created_at: "2026-08-18T00:00:02Z",
    };

    renderWithAppProviders(<Transcript
      messages={[
        activityMessage(1, "ai.activity.workflow_generating"),
        userMessage,
        activityMessage(3, "ai.activity.workflow_verifying"),
      ]}
      canManage
      {...callbacks}
    />);

    expect(screen.getByText("Hãy chỉnh lại kế hoạch")).toBeVisible();
    expect(screen.getAllByText("Trợ lý đang xử lý một bước an toàn")).toHaveLength(2);
  });

  it("marks conventional chat sides for user and assistant messages", () => {
    const userMessage: AssistantMessage = {
      id: "10000000-0000-4000-8000-000000000011",
      sequence: 1,
      role: "USER",
      content_blocks: [{ kind: "text", text: "Lập kế hoạch ra mắt" }],
      created_at: "2026-08-18T00:00:01Z",
    };
    const assistantMessage: AssistantMessage = {
      id: "10000000-0000-4000-8000-000000000012",
      sequence: 2,
      role: "ASSISTANT",
      content_blocks: [{ kind: "text", text: "Đây là bản kế hoạch" }],
      created_at: "2026-08-18T00:00:02Z",
    };

    renderWithAppProviders(<Transcript messages={[userMessage, assistantMessage]} canManage {...callbacks} />);

    expect(screen.getByText("Lập kế hoạch ra mắt").closest("article")).toHaveAttribute("data-side", "right");
    expect(screen.getByText("Đây là bản kế hoạch").closest("article")).toHaveAttribute("data-side", "left");
  });

  it("groups one workflow even when a proposal boundary separates its activities", () => {
    const workflowRunId = "20000000-0000-4000-8000-000000000001";
    const proposalBoundary: AssistantMessage = {
      id: "20000000-0000-4000-8000-000000000002",
      sequence: 2,
      role: "ASSISTANT",
      content_blocks: [{
        kind: "planning_run",
        workflow_run_id: workflowRunId,
        status: "AWAITING_HUMAN",
      }],
      created_at: "2026-08-18T00:00:02Z",
    };

    renderWithAppProviders(<Transcript
      messages={[
        activityMessage(1, "ai.activity.workflow_generating", workflowRunId),
        proposalBoundary,
        activityMessage(3, "ai.activity.workflow_waiting_for_decision", workflowRunId),
      ]}
      canManage
      {...callbacks}
    />);

    expect(screen.getByText("Workflow lập kế hoạch: AWAITING_HUMAN")).toBeVisible();
    expect(screen.getAllByText("Trợ lý đang xử lý một bước an toàn")).toHaveLength(1);
  });

  it("keeps one immutable history card per proposal version", async () => {
    const proposalId = "30000000-0000-4000-8000-000000000001";
    const workflowRunId = "30000000-0000-4000-8000-000000000002";
    const content = (title: string) => ({
      project: { title, description: null, start_date: null, due_date: null },
      goal: { title, description: null, expected_outcomes: [], target_date: null },
      milestones: [],
      project_weeks: [],
      tasks: [],
      dependencies: [],
      assumptions: [],
    });
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
      const version = String(input).endsWith("/versions/1") ? 1 : 2;
      return new Response(JSON.stringify({
        proposal_id: proposalId,
        workflow_run_id: workflowRunId,
        version,
        current_version: version,
        content: content(version === 1 ? "Original" : "Revised"),
        creator_type: "AI_SYSTEM",
      }), { headers: { "Content-Type": "application/json" } });
    }));
    const proposalMessage = (
      sequence: number,
      proposalVersion: number,
      state: "READY_FOR_DECISION" | "SUPERSEDED",
    ): AssistantMessage => ({
      id: `30000000-0000-4000-8000-${sequence.toString().padStart(12, "0")}`,
      sequence,
      role: "ASSISTANT",
      content_blocks: [{
        kind: "proposal",
        workflow_run_id: workflowRunId,
        proposal_id: proposalId,
        proposal_version: proposalVersion,
        state,
        read_only: state === "SUPERSEDED",
        current_version: state === "SUPERSEDED" ? 2 : null,
        error_codes: [],
      }],
      created_at: `2026-08-18T00:00:${sequence.toString().padStart(2, "0")}Z`,
    });

    const revisionRequest: AssistantMessage = {
      id: "30000000-0000-4000-8000-000000000099",
      sequence: 2,
      role: "USER",
      content_blocks: [{ kind: "text", text: "Extend the plan" }],
      created_at: "2026-08-18T00:00:02Z",
    };
    const { container } = renderWithAppProviders(<Transcript
      messages={[
        proposalMessage(1, 1, "READY_FOR_DECISION"),
        revisionRequest,
        proposalMessage(3, 1, "SUPERSEDED"),
        proposalMessage(4, 2, "READY_FOR_DECISION"),
      ]}
      canManage
      {...callbacks}
    />);

    expect(await screen.findAllByText("Proposal v1")).toHaveLength(1);
    expect(await screen.findAllByText("Proposal v2")).toHaveLength(1);
    expect(screen.getByRole("heading", { name: "Original" })).toBeVisible();
    expect(screen.getByRole("heading", { name: "Revised" })).toBeVisible();
    expect(screen.getByText("Version chỉ đọc")).toBeVisible();
    expect(screen.getByText("Card này chỉ đọc. Version hiện tại là v2.")).toBeVisible();
    expect(screen.getAllByRole("button", { name: "Phê duyệt kế hoạch" })).toHaveLength(1);
    expect(screen.getAllByRole("button", { name: "Chỉnh thủ công" })).toHaveLength(1);
    expect(screen.getAllByText(/^Proposal v/)).toHaveLength(2);
    const transcript = container.querySelector(".assistant-transcript")?.textContent ?? "";
    expect(transcript.indexOf("Proposal v1")).toBeLessThan(transcript.indexOf("Extend the plan"));
    expect(transcript.indexOf("Extend the plan")).toBeLessThan(transcript.indexOf("Proposal v2"));
  });

  it("renders team decisions and explicit assignments as assistant transcript blocks", () => {
    const recommendationId = "40000000-0000-4000-8000-000000000001";
    const messages: AssistantMessage[] = [{
      id: "40000000-0000-4000-8000-000000000002",
      sequence: 1,
      role: "ASSISTANT",
      content_blocks: [{
        kind: "team_decision_result",
        recommendation_id: recommendationId,
        recommendation_version: 2,
        decision: "APPROVE",
      }, {
        kind: "assignment_result",
        task_id: "40000000-0000-4000-8000-000000000003",
        task_version: 5,
        membership_id: "40000000-0000-4000-8000-000000000004",
        warning_codes: ["CAPACITY_EXCEEDED"],
      }],
      created_at: "2026-08-18T00:00:01Z",
    }];

    renderWithAppProviders(<Transcript messages={messages} canManage {...callbacks} />);

    expect(screen.getByText("Đã phê duyệt đội ngũ · v2")).toBeVisible();
    expect(screen.getByText("Đã giao Task · v5")).toBeVisible();
    expect(screen.getByText("Khối lượng vượt capacity đã biết")).toBeVisible();
  });

  it("displays user sent time and Worked for duration + timestamp on assistant responses", () => {
    const userMessage: AssistantMessage = {
      id: "50000000-0000-4000-8000-000000000001",
      sequence: 1,
      role: "USER",
      content_blocks: [{ kind: "text", text: "Kiểm tra tiến độ" }],
      created_at: "2026-08-18T10:00:00Z",
    };
    const assistantMessage: AssistantMessage = {
      id: "50000000-0000-4000-8000-000000000002",
      sequence: 2,
      role: "ASSISTANT",
      content_blocks: [{ kind: "text", text: "Đã kiểm tra xong." }],
      created_at: "2026-08-18T10:01:12Z",
    };

    renderWithAppProviders(<Transcript messages={[userMessage, assistantMessage]} canManage {...callbacks} />);

    const userArticle = screen.getByText("Kiểm tra tiến độ").closest("article")!;
    const userTime = userArticle.querySelector("time");
    expect(userTime).not.toBeNull();
    expect(userTime).toHaveAttribute("datetime", "2026-08-18T10:00:00Z");
    expect(userArticle.textContent).not.toContain("Worked for");

    const assistantArticle = screen.getByText("Đã kiểm tra xong.").closest("article")!;
    const assistantTime = assistantArticle.querySelector("time");
    expect(assistantTime).not.toBeNull();
    expect(assistantTime).toHaveAttribute("datetime", "2026-08-18T10:01:12Z");
    expect(assistantArticle.textContent).toContain("Worked for 1m 12.00s");
    expect(assistantArticle.querySelector(".assistant-meta-sep")?.textContent).toBe("-");
  });

  it("formats sub-second, second, minute, and hour work durations with 2 decimals", () => {
    expect(formatWorkedDuration(450)).toBe("0.45s");
    expect(formatWorkedDuration(4234)).toBe("4.23s");
    expect(formatWorkedDuration(60_000)).toBe("1m 0.00s");
    expect(formatWorkedDuration(72_350)).toBe("1m 12.35s");
    expect(formatWorkedDuration(3_900_000)).toBe("1h 5m 0.00s");
  });
});

it("renders verified retrieval sources in the shared transcript", async () => {
  const { retrievalFixture } = await import("@/test/retrieval");
  const { assistantBlockSchema } = await import("./contracts");
  renderWithAppProviders(<Transcript messages={[{
    id:"99999999-9999-4999-8999-999999999999", sequence:1, role:"ASSISTANT",
    content_blocks:[assistantBlockSchema.parse(retrievalFixture())], created_at:"2026-10-23T01:00:00Z",
  }]} canManage={false} {...callbacks}/>);
  expect(screen.getByRole("region", {name:"Nghiên cứu web"})).toBeVisible();
  expect(screen.getByRole("link", {name:"Nguồn 1: Public planning guide"})).toHaveAttribute("href","https://example.org/guide");
});

it("renders Markdown in assistant prose and preserves literal user text", () => {
  const messages: AssistantMessage[] = [
    {
      ...activityMessage(1, "ai.activity.workflow_generating"),
      role: "USER",
      content_blocks: [{ kind: "text", text: "# Tiêu đề\n**chữ**" }],
    },
    {
      ...activityMessage(2, "ai.activity.workflow_generating"),
      content_blocks: [
        { kind: "text", text: "# Phản hồi" },
        { kind: "question", question: "- Câu hỏi", response_context: {} },
        { kind: "work_evidence", summary: "**Bằng chứng đã đọc**", evidence: [{
          evidence_id: "e1",
          resource_type: "task",
          resource_id: "10000000-0000-4000-8000-000000000001",
        }] },
      ],
    },
  ];
  const { container } = renderWithAppProviders(<Transcript messages={messages} canManage {...callbacks} />);
  expect(container.querySelector(".role-user .assistant-message-content p")?.textContent).toBe("# Tiêu đề\n**chữ**");
  expect(screen.getByRole("heading", { name: "Phản hồi" })).toBeVisible();
  expect(screen.getByText("Câu hỏi").closest("li")).toBeVisible();
  expect(container.querySelector(".assistant-evidence strong")).toHaveTextContent("Bằng chứng đã đọc");
  expect(screen.getByText("10000000-0000-4000-8000-000000000001")).toBeVisible();
});

it("renders received answer blocks immediately without a typing timer", () => {
  const requestFrame = vi.fn();
  vi.stubGlobal("requestAnimationFrame", requestFrame);
  const message: AssistantMessage = {
    id: "11111111-1111-4111-8111-111111111111", sequence: 1, role: "ASSISTANT",
    content_blocks: [
      { kind: "text", text: "Alpha ".repeat(20) },
      { kind: "text", text: "Beta ".repeat(20) },
      { kind: "text", text: "Gamma ".repeat(20) },
    ],
    created_at: "2026-11-29T14:00:00Z",
  };
  const view = renderWithAppProviders(<Transcript messages={[message]}
    canManage={false} {...callbacks} />);
  const content = view.container.querySelector(".assistant-message-content")!;
  expect(content).toHaveTextContent("Alpha");
  expect(content).toHaveTextContent("Beta");
  expect(content).toHaveTextContent("Gamma");
  expect(requestFrame).not.toHaveBeenCalled();
});

it("shows a concise lead-in above multi-option workload cards and keeps full prose as fallback", () => {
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
  const message: AssistantMessage = {
    id: "11111111-1111-4111-8111-111111111112",
    sequence: 1,
    role: "ASSISTANT",
    content_blocks: [{ kind: "text", text: "Văn bản mô phỏng đầy đủ từng phương án 1, 2, 3." }],
    created_at: "2027-01-02T07:00:00Z",
    team_comparison: {
      week: 4,
      priority: "BALANCE",
      search_limited: true,
      ranking_reason: "FEWER_CHANGES",
      options: [
        { overload_before: 24, overload_after: 0, loads,
          changes: [...shared, { ...shared[0], task: "Kiểm tra GPS", hours: 12 }] },
        { overload_before: 24, overload_after: 0, loads,
          changes: [...shared, { ...shared[0], task: "Kiểm tra GPS", hours: 7 },
            { ...shared[0], task: "Rà soát định mức", hours: 5 }] },
        { overload_before: 24, overload_after: 0, loads,
          changes: [...shared, { ...shared[0], task: "Kiểm tra GPS", hours: 7 },
            { ...shared[0], task: "Chuẩn hóa mã kho", hours: 5 }] },
      ],
    },
  };

  // Manager view: concise verified lead-in + interactive comparison cards replace verbose prose.
  const managerView = renderWithAppProviders(<Transcript messages={[message]} canManage {...callbacks} />);
  expect(screen.getByText(/Cả 3 phương án đều giải quyết được 24 giờ quá tải\./)).toBeVisible();
  expect(screen.getByText(/Đề xuất Phương án 1 vì chỉ cần chuyển 3 công việc, trong khi các phương án còn lại cần 4\./)).toBeVisible();
  expect(screen.queryByText("Văn bản mô phỏng đầy đủ từng phương án 1, 2, 3.")).toBeNull();
  expect(screen.getByRole("radiogroup", { name: "So sánh phương án" })).toBeVisible();
  managerView.unmount();

  // Fallback (when WorkloadPanel is not rendered, e.g. non-manager): full original prose remains intact.
  renderWithAppProviders(<Transcript messages={[message]} canManage={false} {...callbacks} />);
  expect(screen.getByText("Văn bản mô phỏng đầy đủ từng phương án 1, 2, 3.")).toBeVisible();
  expect(screen.queryByRole("radiogroup")).toBeNull();
});

const weeklyLoad = {
  id: "11111111-1111-4111-8111-111111111112",
  sequence: 1, role: "ASSISTANT", created_at: "2027-01-02T07:00:00Z",
  content_blocks: [{ kind: "text", text: "Verified summary" }],
  current_workload: { week: 1, project_tasks: 3, rows: [
    { member: "Minh", allocated: 48, capacity: 40, unknown_efforts: 0 },
    { member: "Lan", allocated: 0, capacity: 36, unknown_efforts: 0 },
    { member: "Hoa", allocated: 32, capacity: 32, unknown_efforts: 0 },
  ] },
};

it("renders actual hours without simulating changes or offering approval", async () => {
  const message = assistantMessageSchema.parse({ ...weeklyLoad, workload_layout: {
    blocks: ["table", "metrics", "bars"], columns: ["before", "after", "capacity", "spare"],
  } });
  const view = renderWithAppProviders(<Transcript messages={[message]} canManage {...callbacks} />);
  const table = await screen.findByRole("table", { name: "Thành viên" });
  expect(table.querySelectorAll("thead th")).toHaveLength(4);
  expect(table).toHaveTextContent("-8 h");
  expect(screen.getByText("Vượt 8 h")).toBeVisible();
  expect(screen.getByText("Còn 36 h")).toBeVisible();
  expect(screen.getByText("Đầy tải")).toBeVisible();
  expect(screen.getByText("80 h")).toBeVisible();
  expect(screen.queryByRole("radiogroup")).toBeNull();
  expect(screen.queryByText(/Xem trước phương án/)).toBeNull();
  view.unmount();
  renderWithAppProviders(<Transcript messages={[message]} canManage={false} {...callbacks} />);
  expect(screen.queryByText("Minh")).toBeNull();
  expect(screen.getByText("Verified summary")).toBeVisible();
});

it("keeps missing estimates and capacity distinct from zero and rejects malformed snapshots", async () => {
  const row = { member: "Minh", allocated: 7, capacity: null, unknown_efforts: 1 };
  const message = assistantMessageSchema.parse({ ...weeklyLoad,
    current_workload: { ...weeklyLoad.current_workload, rows: [row] } });
  renderWithAppProviders(<Transcript messages={[message]} canManage {...callbacks} />);
  expect(await screen.findByText("Ít nhất 7 h / —")).toBeVisible();
  expect(screen.getAllByText("Chưa đủ dữ liệu")).toHaveLength(2);
  expect(screen.queryByText("Đầy tải")).toBeNull();
  const bad = assistantMessageSchema.parse({ ...weeklyLoad,
    current_workload: { ...weeklyLoad.current_workload, rows: [{ ...row, allocated: -1 }] } });
  expect(bad.current_workload).toBeUndefined();
  expect(bad.content_blocks).toEqual(weeklyLoad.content_blocks);
});

it("honors a bars-only request and distinguishes zero capacity from full load", async () => {
  const message = assistantMessageSchema.parse({
    ...weeklyLoad,
    workload_layout: { blocks: ["bars"] },
    current_workload: { ...weeklyLoad.current_workload, rows: [
      { member: "Lan", allocated: 0, capacity: 0, unknown_efforts: 0 },
      { member: "Hoa", allocated: 5, capacity: 0, unknown_efforts: 0 },
    ] },
  });
  renderWithAppProviders(<Transcript messages={[message]} canManage {...callbacks} />);
  expect(await screen.findByText("Không có giờ khả dụng")).toBeVisible();
  expect(screen.getByText("Vượt 5 h")).toBeVisible();
  expect(screen.queryByText("Đầy tải")).toBeNull();
  expect(screen.queryByText("Giờ quá tải")).toBeNull();
  expect(screen.queryByRole("table")).toBeNull();
});

it("pairs adjacent charts in order and keeps a table between separate groups", async () => {
  const message = assistantMessageSchema.parse({ ...weeklyLoad, workload_layout: {
    blocks: ["metrics", "donut", "grouped", "table", "stacked"], columns: ["before", "capacity"],
  } });
  const { container } = renderWithAppProviders(<Transcript messages={[message]} canManage {...callbacks} />);
  await screen.findByRole("table");
  const [share, grouped, stacked] = screen.getAllByRole("figure");
  expect(share.parentElement).toBe(grouped.parentElement);
  expect(stacked.parentElement).not.toBe(grouped.parentElement);
  expect(Array.from(container.querySelectorAll("dl,figcaption,table"), el =>
    el.tagName === "FIGCAPTION" ? el.textContent : el.tagName))
    .toEqual(["DL", "Tỷ trọng giờ đã phân bổ", "Giờ phân bổ và công suất", "TABLE", "Phân bổ công suất"]);
  expect(share).toHaveTextContent("48 h · 60%");
  expect(stacked).toHaveTextContent("Vượt tải 8 h");
  expect(screen.queryByRole("radiogroup")).toBeNull();
});

it.each([
  ["line", 8, 40, 0, "Cần dữ liệu từ ít nhất hai tuần để thể hiện xu hướng."],
  ["donut", 0, 40, 0, "Chưa có số liệu dương để tính tỷ trọng."],
  ["pie", 8, 40, 1, "Thiếu ước lượng hoặc công suất để vẽ biểu đồ này."],
  ["stacked", 8, null, 0, "Thiếu ước lượng hoặc công suất để vẽ biểu đồ này."],
] as const)("keeps verified hours visible when %s lacks data", async (kind, allocated, capacity, unknown_efforts, note) => {
  const message = assistantMessageSchema.parse({ ...weeklyLoad,
    current_workload: { ...weeklyLoad.current_workload, rows: [{ member: "Minh", allocated, capacity, unknown_efforts }] },
    workload_layout: { blocks: [kind] },
  });
  renderWithAppProviders(<Transcript messages={[message]} canManage {...callbacks} />);
  expect(await screen.findByText(note)).toBeVisible();
  expect(screen.getByRole("figure").querySelector("svg")).toBeNull();
  expect(screen.getByText("Minh")).toBeVisible();
});

it("preserves every hour in a large team's six-slice donut", async () => {
  const message = assistantMessageSchema.parse({ ...weeklyLoad,
    current_workload: { ...weeklyLoad.current_workload, rows: Array.from({ length: 100 }, (_, i) => ({
      member: "Member " + i, allocated: 1, capacity: 40, unknown_efforts: 0,
    })) },
    workload_layout: { blocks: ["donut"] },
  });
  renderWithAppProviders(<Transcript messages={[message]} canManage {...callbacks} />);
  const chart = await screen.findByRole("figure");
  expect(chart.querySelectorAll("path")).toHaveLength(6);
  expect(chart).toHaveTextContent("Khác (95)");
  expect(chart).toHaveTextContent("95 h · 95%");
  expect(chart.querySelector("svg text")).toHaveTextContent("100 h");
});

it.each(["both", "invalid task", "invalid load"])("restores isolated chat dashboards: %s", async mode => {
  const evidence_id = "11111111-1111-4111-8111-111111111114";
  const message = assistantMessageSchema.parse(JSON.parse(JSON.stringify({
    ...weeklyLoad,
    content_blocks: [{ kind: "work_evidence", summary: "Work", evidence: [{
      evidence_id, resource_id: evidence_id, resource_type: "TASK", version: 1,
    }] }],
    task_view: { scope: "displayed_rows", layout: { version: "2", blocks: ["table"], columns: ["status"],
      root: { type: "column", children: ["table"] } },
      rows: [{ title: "Task A", evidence_id, version: mode === "invalid task" ? 2 : 1, status: "DONE", due_date: null }] },
    current_workload: mode === "invalid load" ? {} : weeklyLoad.current_workload,
    workload_layout: { version: "2", blocks: ["bars"], root: { type: "column", children: ["bars"] } },
  })));
  renderWithAppProviders(<Transcript messages={[message]} canManage {...callbacks} />);
  if (mode !== "invalid task") expect(await screen.findByText("Task A")).toBeVisible();
  if (mode !== "invalid load") expect(await screen.findByText("Minh")).toBeVisible();
  if (mode === "invalid task") expect(screen.queryByText("Task A")).toBeNull();
  if (mode === "invalid load") expect(screen.queryByText("Minh")).toBeNull();
});
