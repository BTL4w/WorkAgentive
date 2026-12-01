import { fireEvent, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { jsonResponse, renderWithAppProviders } from "@/test/render";
import { adaptiveDraft, adaptiveDraftBlock, draftFingerprint, selectedTaskId } from "./adaptive-planning.test-fixtures";
import { PlanningDraftBlock } from "./planning-draft-block";

const draftId = "11111111-1111-4111-8111-111111111111";
const runId = "22222222-2222-4222-8222-222222222222";
const block = {
  kind: "planning_draft" as const,
  workflow_run_id: runId,
  draft_id: draftId,
  draft_version: 1,
  summary: "Launch course",
  state: "DRAFT_AVAILABLE" as const,
  conflicts: [],
};
const field = {
  value: "Six weeks",
  status: "AI_ASSUMPTION",
  source_refs: [],
  assumption_reason: "No date supplied",
};
const snapshot = {
  draft_id: draftId,
  workflow_run_id: runId,
  draft_version: 1,
  current_version: 1,
  fingerprint: "a".repeat(64),
  content: {
    schema_version: "planning-draft.v1",
    brief: {
      objective: {
        value: "100 learners",
        status: "USER_STATED",
        source_refs: ["message:1"],
      },
      audience: field,
      timing: field,
      budget: null,
    },
    duration_days: 42,
    phases: [{ ref: "p1", title: "Prepare course", start_day: 0, end_day: 14 }],
    tasks: [],
    dependencies: [],
    assumptions: [field],
    open_questions: [],
  },
  question: { text: "Do you have a launch date?" },
  validation: { errors: [], conflicts: [] },
  versions: {},
  change_summary: null,
};
afterEach(() => vi.unstubAllGlobals());
it.each(["vi", "en"] as const)(
  "shows early draft, assumptions and optional question in %s without approval",
  async (locale) => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async () => jsonResponse(snapshot)),
    );
    const prepare = vi.fn();
    renderWithAppProviders(
      <PlanningDraftBlock block={block} canManage onAction={prepare} />,
      locale,
    );
    expect(await screen.findByText("100 learners")).toBeVisible();
    expect(screen.getAllByText("Six weeks").length).toBeGreaterThan(0);
    expect(screen.getByText("Do you have a launch date?")).toBeVisible();
    expect(
      screen.queryByRole("button", { name: /Phê duyệt|Approve/ }),
    ).not.toBeInTheDocument();
    const input = screen.getByLabelText(
      locale === "vi" ? "Ngày bắt đầu" : "Start date",
    );
    fireEvent.change(input, { target: { value: "2026-10-20" } });
    fireEvent.click(
      screen.getByRole("button", {
        name:
          locale === "vi" ? "Chuẩn bị tạo dự án" : "Prepare project creation",
      }),
    );
    expect(prepare).toHaveBeenCalledWith({
      kind: "PLANNING_DRAFT_PREPARE",
      schema_version: "1.0",
      workflow_run_id: runId,
      draft_id: draftId,
      draft_version: 1,
      anchor_date: "2026-10-20",
    });
  },
);
it("keeps an old card read-only when current version changes", async () => {
  vi.stubGlobal(
    "fetch",
    vi.fn(async () => jsonResponse({ ...snapshot, current_version: 2 })),
  );
  renderWithAppProviders(
    <PlanningDraftBlock block={block} canManage onAction={vi.fn()} />,
  );
  expect(await screen.findByText("100 learners")).toBeVisible();
  expect(
    screen.queryByRole("button", { name: "Chuẩn bị tạo dự án" }),
  ).not.toBeInTheDocument();
});

it("keeps an applied draft read-only", async () => {
  vi.stubGlobal(
    "fetch",
    vi.fn(async () => jsonResponse({ ...snapshot, can_prepare: false })),
  );
  renderWithAppProviders(
    <PlanningDraftBlock block={block} canManage onAction={vi.fn()} />,
  );
  expect(await screen.findByText("100 learners")).toBeVisible();
  expect(
    screen.queryByRole("button", { name: "Chuẩn bị tạo dự án" }),
  ).not.toBeInTheDocument();
});

it("shows the application-clock suggestion and binds the displayed date when preparing", async () => {
  vi.stubGlobal(
    "fetch",
    vi.fn(async () =>
      jsonResponse({ ...snapshot, suggested_anchor_date: "2026-10-20" }),
    ),
  );
  const prepare = vi.fn();
  renderWithAppProviders(
    <PlanningDraftBlock block={block} canManage onAction={prepare} />,
  );
  expect(await screen.findByLabelText("Ngày bắt đầu")).toHaveValue(
    "2026-10-20",
  );
  fireEvent.click(screen.getByRole("button", { name: "Chuẩn bị tạo dự án" }));
  expect(prepare).toHaveBeenCalledWith({
      kind: "PLANNING_DRAFT_PREPARE",
      schema_version: "1.0",
      workflow_run_id: runId,
      draft_id: draftId,
      draft_version: 1,
      anchor_date: "2026-10-20",
    });
});

it("prepares and edits only the exact v2 draft using explicit selections", async () => {
  vi.stubGlobal("fetch", vi.fn(async () => jsonResponse(adaptiveDraft)));
  const onAction = vi.fn();
  renderWithAppProviders(
    <PlanningDraftBlock block={adaptiveDraftBlock} canManage onAction={onAction} />,
    "en",
  );
  expect(await screen.findByText("Launch an accessible English course")).toBeVisible();
  const binding = {
    schema_version: "2.0",
    workflow_run_id: adaptiveDraft.workflow_run_id,
    draft_id: adaptiveDraft.draft_id,
    draft_version: adaptiveDraft.draft_version,
    draft_fingerprint: draftFingerprint,
  };
  expect(screen.getByLabelText("Planning horizon in days")).toHaveAttribute("readonly");
  expect(screen.getByLabelText("Planning horizon in days")).toHaveValue(21);
  fireEvent.click(screen.getByLabelText("Choose tasks explicitly"));
  fireEvent.click(screen.getByRole("checkbox", { name: "Publish course" }));
  fireEvent.click(screen.getByRole("button", { name: "Prepare project creation" }));
  expect(onAction).toHaveBeenCalledWith({
    ...binding,
    kind: "PLANNING_DRAFT_PREPARE",
    anchor_date: "2026-12-15",
    adaptive_scope: { horizon_days: 21, selected_item_ids: [selectedTaskId] },
  });

  fireEvent.click(screen.getByText("Revise draft"));
  fireEvent.change(screen.getByLabelText("Item or criterion to revise"), { target: { value: selectedTaskId } });
  fireEvent.change(screen.getByLabelText("Field to change"), { target: { value: "schedule" } });
  fireEvent.change(screen.getByLabelText("Revision instruction"), { target: { value: "Move publishing to the second week" } });
  fireEvent.click(screen.getByRole("button", { name: "Send revision" }));
  expect(onAction).toHaveBeenLastCalledWith({
    ...binding,
    kind: "PLANNING_DRAFT_UPDATE",
    adaptive_edit: {
      target_ids: [selectedTaskId],
      operations: ["update_item"],
      field_masks: { [selectedTaskId]: ["schedule"] },
    },
  }, "Move publishing to the second week");
});

it("opens the current version of a stale v2 card without submitting a mutation", async () => {
  const fetch = vi.fn(async (input: unknown) => jsonResponse(String(input).endsWith("/2")
    ? { ...adaptiveDraft, current_version: 3 }
    : { ...adaptiveDraft, current_version: 3, draft_version: 3, fingerprint: "c".repeat(64) }));
  vi.stubGlobal("fetch", fetch);
  const onAction = vi.fn();
  renderWithAppProviders(
    <PlanningDraftBlock block={adaptiveDraftBlock} canManage onAction={onAction} />,
    "en",
  );
  expect(await screen.findByText(/Previous version/)).toBeVisible();
  expect(screen.queryByText("Revise draft")).not.toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Prepare project creation" })).not.toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "Open version 3 of this draft" }));
  expect(await screen.findByText("Revise draft")).toBeVisible();
  expect(fetch.mock.calls.map(([input]) => String(input)).filter((url) => url !== "/api/v1/me")).toEqual([
    expect.stringContaining(`/planning-drafts/${adaptiveDraft.draft_id}/versions/2`),
    expect.stringContaining(`/planning-drafts/${adaptiveDraft.draft_id}/versions/3`),
  ]);
  expect(onAction).not.toHaveBeenCalled();
});


it("allows refining an adaptive draft that cannot yet be prepared", async () => {
  vi.stubGlobal("fetch", vi.fn(async () => jsonResponse({
    ...adaptiveDraft,
    can_edit: true,
    can_prepare: false,
    suggested_anchor_date: null,
  })));
  renderWithAppProviders(
    <PlanningDraftBlock block={adaptiveDraftBlock} canManage onAction={vi.fn()} />,
    "en",
  );

  expect(await screen.findByText("Revise draft")).toBeVisible();
  expect(screen.queryByRole("button", { name: "Prepare project creation" })).not.toBeInTheDocument();
});


it("scopes an objective edit to the exact draft", async () => {
  vi.stubGlobal("fetch", vi.fn(async () => jsonResponse(adaptiveDraft)));
  const onAction = vi.fn();
  renderWithAppProviders(
    <PlanningDraftBlock block={adaptiveDraftBlock} canManage onAction={onAction} />,
    "en",
  );

  fireEvent.click(await screen.findByText("Revise draft"));
  fireEvent.change(screen.getByLabelText("Item or criterion to revise"), {
    target: { value: adaptiveDraft.draft_id },
  });
  fireEvent.change(screen.getByLabelText("Field to change"), { target: { value: "objective" } });
  fireEvent.change(screen.getByLabelText("Revision instruction"), {
    target: { value: "Launch the captioned pilot" },
  });
  fireEvent.click(screen.getByRole("button", { name: "Send revision" }));
  expect(onAction).toHaveBeenCalledWith({
    kind: "PLANNING_DRAFT_UPDATE",
    schema_version: "2.0",
    workflow_run_id: adaptiveDraft.workflow_run_id,
    draft_id: adaptiveDraft.draft_id,
    draft_version: adaptiveDraft.draft_version,
    draft_fingerprint: adaptiveDraft.fingerprint,
    adaptive_edit: {
      target_ids: [adaptiveDraft.draft_id],
      operations: ["update_objective"],
      field_masks: { [adaptiveDraft.draft_id]: ["objective"] },
    },
  }, "Launch the captioned pilot");
});
