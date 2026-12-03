import { expect, test, type Page } from "@playwright/test";

import {
  adaptiveDraft,
  adaptiveDraftBlock,
  adaptiveProposal,
  adaptiveProposalBlock,
  selectedTaskId,
} from "../src/features/assistant/blocks/adaptive-planning.test-fixtures";

const password = "WorkDemo123!";
type Snapshot = {
  messages: Array<{
    content_blocks: Array<{
      kind: string;
      workflow_run_id?: string;
      draft_id?: string;
      draft_version?: number;
      proposal_id?: string;
      proposal_version?: number;
      approval_id?: string;
    }>;
  }>;
};
async function snapshot(page: Page): Promise<Snapshot> {
  const id = new URL(page.url()).searchParams.get("conversation");
  const response = await page.request.get(`/api/v1/ai/conversations/${id}`);
  expect(response.ok()).toBeTruthy();
  return response.json();
}
async function send(page: Page, message: string, locale: "vi" | "en") {
  await page
    .getByLabel(
      locale === "vi" ? "Nhắn cho Trợ lý AI" : "Message the AI Assistant",
    )
    .fill(message);
  await page
    .getByRole("button", {
      name: locale === "vi" ? "Gửi" : "Send",
      exact: true,
    })
    .click();
  await expect(page).toHaveURL(/[?&]conversation=[0-9a-f-]+(?:&|$)/);
}
async function latestDraft(page: Page, version: number) {
  let found: Snapshot["messages"][number]["content_blocks"][number] | undefined;
  await expect
    .poll(
      async () => {
        found = (await snapshot(page)).messages
          .flatMap((message) => message.content_blocks)
          .filter(
            (block) =>
              block.kind === "planning_draft" &&
              block.draft_version === version,
          )
          .at(-1);
        return Boolean(found);
      },
      { timeout: 30000 },
    )
    .toBe(true);
  return found!;
}
for (const locale of ["vi", "en"] as const) {
  test(`Progressive Planning ${locale}: missing goal, concrete draft, edits and exact confirmation`, async ({
    page,
  }) => {
    await page.goto("/login");
    await page.getByLabel("Email").fill("manager@example.test");
    await page.getByLabel("Mật khẩu").fill(password);
    await page.getByRole("button", { name: "Đăng nhập", exact: true }).click();
    await expect(page.getByRole("button", { name: "Đăng xuất" })).toBeVisible();
    if (locale === "en")
      await page.getByRole("button", { name: "en", exact: true }).click();
    const composer = page.getByLabel(
      locale === "vi" ? "Nhắn cho Trợ lý AI" : "Message the AI Assistant",
    );
    await expect(composer).toBeVisible();
    await send(
      page,
      locale === "vi" ? "Tạo Plan cho tôi" : "Create a plan for me",
      locale,
    );
    await expect(
      page.getByText(locale === "vi" ? /Thiếu mục tiêu/ : /Missing information/),
    ).toBeVisible();
    await expect(page.getByRole("heading", {
      name: locale === "vi" ? "Cần thêm thông tin" : "More information needed",
    })).toHaveCount(0);
    await expect(page.locator(".assistant-question")).toHaveCount(0);
    expect(
      (await snapshot(page)).messages
        .flatMap((message) => message.content_blocks)
        .filter((block) => ["planning_draft", "proposal", "planning_run"].includes(block.kind)),
    ).toHaveLength(0);
    await expect(page.locator(".assistant-planning-draft")).toHaveCount(0);
    await send(
      page,
      locale === "vi"
        ? "Tôi muốn ra mắt khóa học tiếng Anh online, dành cho người đi làm, mục tiêu 100 học viên."
        : "I want to launch an online English course for working adults, targeting 100 learners.",
      locale,
    );
    const initial = await latestDraft(page, 1);
    await expect(
      page.locator(".assistant-planning-draft").first(),
    ).toBeVisible();
    await expect(
      page.getByRole("button", {
        name: locale === "vi" ? "Phê duyệt kế hoạch" : "Approve plan",
        exact: true,
      }),
    ).toHaveCount(0);
    await send(
      page,
      locale === "vi"
        ? "Giữ 6 tuần, ngân sách 20 triệu"
        : "Keep six weeks, with a budget of VND 20 million",
      locale,
    );
    const second = await latestDraft(page, 2);
    expect(second.draft_id).toBe(initial.draft_id);
    await page.reload();
    const restored = await latestDraft(page, 2);
    expect(restored.draft_id).toBe(initial.draft_id);
    const current = page.locator(
      `.assistant-planning-draft[data-draft-id="${initial.draft_id}"][data-draft-version="2"]`,
    );
    await expect(current).toContainText("20,000,000");
    await send(
      page,
      locale === "vi"
        ? "Tạo kế hoạch khác về tuyển dụng"
        : "Create another plan for recruitment",
      locale,
    );
    let other:
      | Snapshot["messages"][number]["content_blocks"][number]
      | undefined;
    await expect
      .poll(
        async () => {
          other = (await snapshot(page)).messages
            .flatMap((message) => message.content_blocks)
            .filter(
              (block) =>
                block.kind === "planning_draft" &&
                block.draft_id !== initial.draft_id,
            )
            .at(-1);
          return Boolean(other);
        },
        { timeout: 30000 },
      )
      .toBe(true);
    const untouched = await page.request.get(
      `/api/v1/planning-drafts/${initial.draft_id}`,
    );
    expect((await untouched.json()).current_version).toBe(2);
    await expect(current).toContainText("20,000,000");
    const anchor = new Date(Date.now() + 7 * 86400000)
      .toISOString()
      .slice(0, 10);
    await current
      .getByLabel(locale === "vi" ? "Ngày bắt đầu" : "Start date")
      .fill(anchor);
    await current
      .getByRole("button", {
        name:
          locale === "vi" ? "Chuẩn bị tạo dự án" : "Prepare project creation",
        exact: true,
      })
      .click();
    let old: Snapshot["messages"][number]["content_blocks"][number] | undefined;
    await expect
      .poll(
        async () => {
          old = (await snapshot(page)).messages
            .flatMap((message) => message.content_blocks)
            .find(
              (block) =>
                block.kind === "proposal" && block.proposal_version === 1,
            );
          return Boolean(old?.approval_id);
        },
        { timeout: 30000 },
      )
      .toBe(true);
    expect(old!.workflow_run_id).toBe(initial.workflow_run_id);
    await send(
      page,
      locale === "vi"
        ? "Đổi ngân sách thành 10 triệu"
        : "Change the budget to VND 10 million",
      locale,
    );
    await latestDraft(page, 3);
    const stale = await page.request.post(
      `/api/v1/approvals/${old!.approval_id}/decision`,
      {
        headers: {
          "Idempotency-Key": `stale-${locale}-${Date.now()}`,
          "If-Match": '"1"',
        },
        data: { decision: "APPROVE", reason: null },
      },
    );
    expect([409, 422]).toContain(stale.status());
    const newest = page.locator(
      `.assistant-planning-draft[data-draft-id="${initial.draft_id}"][data-draft-version="3"]`,
    );
    await expect(newest).toContainText("10,000,000");
    const preserved = await page.request.get(
      `/api/v1/planning-drafts/${other!.draft_id}`,
    );
    expect((await preserved.json()).current_version).toBe(1);
    await newest
      .getByLabel(locale === "vi" ? "Ngày bắt đầu" : "Start date")
      .fill(anchor);
    await newest
      .getByRole("button", {
        name:
          locale === "vi" ? "Chuẩn bị tạo dự án" : "Prepare project creation",
        exact: true,
      })
      .click();
    await expect
      .poll(
        async () =>
          Boolean(
            (await snapshot(page)).messages
              .flatMap((message) => message.content_blocks)
              .find(
                (block) =>
                  block.kind === "proposal" && block.proposal_version === 2,
              ),
          ),
        { timeout: 30000 },
      )
      .toBe(true);
    await page
      .getByRole("button", {
        name: locale === "vi" ? "Phê duyệt kế hoạch" : "Approve plan",
        exact: true,
      })
      .last()
      .click();
    await expect(
      page.getByRole("heading", {
        name: locale === "vi" ? "Kết quả quyết định" : "Decision result",
      }),
    ).toBeVisible();
  });
}


test("adaptive planning cards submit and review the exact draft version", async ({ page }) => {
  await page.goto("/login");
  await page.getByLabel("Email").fill("manager@example.test");
  await page.getByLabel("Mật khẩu").fill(password);
  await page.getByRole("button", { name: "Đăng nhập", exact: true }).click();
  await expect(page.getByRole("button", { name: "Đăng xuất" })).toBeVisible();
  await page.getByRole("button", { name: "en", exact: true }).click();

  // These fixtures isolate the browser wire contract. The legacy cases above run against the worker.
  const conversationId = "90111111-1111-4111-8111-111111111111";
  const messageId = "90222222-2222-4222-8222-222222222222";
  const otherDraftId = "90333333-3333-4333-8333-333333333333";
  const otherRunId = "90444444-4444-4444-8444-444444444444";
  const oldDraftBlock = { ...adaptiveDraftBlock, draft_version: 1 };
  const otherDraftBlock = { ...adaptiveDraftBlock, draft_id: otherDraftId, workflow_run_id: otherRunId };
  const timestamp = "2026-12-01T09:00:00Z";
  const conversation = {
    id: conversationId,
    locale: "en",
    title: "Planning card fixtures",
    status: "ACTIVE",
    last_message_sequence: 1,
    last_event_sequence: 0,
    created_at: timestamp,
    updated_at: timestamp,
  };
  let prepared = false;
  await page.route("**/api/v1/ai/conversations", (route) =>
    route.fulfill({ json: { items: [conversation] } }),
  );
  const snapshotUrl = new RegExp(`/api/v1/ai/conversations/${conversationId}(?:[?].*)?$`);
  await page.route(snapshotUrl, (route) =>
    route.fulfill({ json: {
      conversation,
      messages: [{
        id: messageId,
        sequence: 1,
        role: "ASSISTANT",
        created_at: timestamp,
        content_blocks: [oldDraftBlock, adaptiveDraftBlock, otherDraftBlock, ...(prepared ? [adaptiveProposalBlock] : [])],
      }],
    } }),
  );
  await page.route(`**/api/v1/planning-drafts/${adaptiveDraft.draft_id}/versions/1`, (route) =>
    route.fulfill({ json: { ...adaptiveDraft, draft_version: 1, fingerprint: "c".repeat(64) } }),
  );
  await page.route(`**/api/v1/planning-drafts/${adaptiveDraft.draft_id}/versions/2`, (route) =>
    route.fulfill({ json: adaptiveDraft }),
  );
  await page.route(`**/api/v1/planning-drafts/${otherDraftId}/versions/2`, (route) =>
    route.fulfill({ json: {
      ...adaptiveDraft,
      draft_id: otherDraftId,
      workflow_run_id: otherRunId,
      fingerprint: "d".repeat(64),
    } }),
  );
  await page.route(`**/api/v1/proposals/${adaptiveProposal.proposal_id}/versions/3`, (route) =>
    route.fulfill({ json: adaptiveProposal }),
  );
  const messageUrl = `**/api/v1/ai/conversations/${conversationId}/messages`;
  await page.route(messageUrl, (route) => {
    if (route.request().postDataJSON().card_action.kind === "PLANNING_DRAFT_PREPARE") prepared = true;
    return route.fulfill({ status: 202, json: {
      conversation_id: conversationId,
      message_id: messageId,
      turn_id: "90555555-5555-4555-8555-555555555555",
      orchestration_run_id: "90666666-6666-4666-8666-666666666666",
      status: "QUEUED",
    } });
  });
  await page.goto(`/?conversation=${conversationId}`);

  const draft = page.locator(`.assistant-planning-draft[data-draft-id="${adaptiveDraft.draft_id}"][data-draft-version="2"]`);
  const oldDraft = page.locator(`.assistant-planning-draft[data-draft-id="${adaptiveDraft.draft_id}"][data-draft-version="1"]`);
  await expect(oldDraft.getByText(/Previous version/)).toBeVisible();
  await expect(oldDraft.getByRole("button", { name: "Prepare project creation" })).toHaveCount(0);
  await draft.getByLabel("Choose tasks explicitly").check();
  await draft.getByRole("checkbox", { name: "Publish course" }).check();
  const prepareRequest = page.waitForRequest(messageUrl);
  await draft.getByRole("button", { name: "Prepare project creation" }).click();
  const prepare = await prepareRequest;
  const binding = {
    schema_version: "2.0",
    workflow_run_id: adaptiveDraft.workflow_run_id,
    draft_id: adaptiveDraft.draft_id,
    draft_version: adaptiveDraft.draft_version,
    draft_fingerprint: adaptiveDraft.fingerprint,
  };
  expect(prepare.headers()["if-match"]).toBe('"2"');
  expect(prepare.postDataJSON().card_action).toEqual({
    ...binding,
    kind: "PLANNING_DRAFT_PREPARE",
    anchor_date: "2026-12-15",
    adaptive_scope: { horizon_days: 21, selected_item_ids: [selectedTaskId] },
  });

  const review = page.getByRole("region", { name: "Prepared planning review" });
  await expect(review.getByText("Publish course")).toBeVisible();
  await expect(review.getByText("Outside the preparation horizon")).toBeVisible();
  const proposal = page.locator(".assistant-planning-card");
  await proposal.getByRole("button", { name: "Open source draft to revise" }).click();
  const source = proposal.getByRole("region", { name: "Planning draft" });
  await expect(source).toHaveAttribute("data-draft-id", adaptiveDraft.draft_id);
  await expect(source).toHaveAttribute("data-draft-version", "2");
  await source.getByText("Revise draft", { exact: true }).click();
  await source.getByLabel("Item or criterion to revise").selectOption(selectedTaskId);
  await source.getByLabel("Field to change").selectOption("title");
  await source.getByLabel("Revision instruction").fill("Publish course with captions");
  const updateRequest = page.waitForRequest(messageUrl);
  await source.getByRole("button", { name: "Send revision" }).click();
  const update = await updateRequest;
  expect(update.headers()["if-match"]).toBe('"2"');
  expect(update.postDataJSON()).toMatchObject({
    message: "Publish course with captions",
    card_action: {
      ...binding,
      kind: "PLANNING_DRAFT_UPDATE",
      adaptive_edit: {
        target_ids: [selectedTaskId],
        operations: ["update_item"],
        field_masks: { [selectedTaskId]: ["title"] },
      },
    },
  });
});

test("structural planning reviews and creates the next task on the same Project after refresh", async ({ page }) => {
  const projectName = process.env.PROGRESSIVE_STRUCTURAL_PROJECT_NAME;
  test.skip(!projectName, "Requires the synthetic structural-outline seed");
  const login = await page.request.post("/api/v1/auth/login", {
    data: { email: "manager@example.test", password },
  });
  expect(login.ok()).toBeTruthy();
  await page.goto("/?view=projects");
  await page.getByRole("button", { name: "en", exact: true }).click();

  async function openPlanning() {
    await page.goto("/?view=projects");
    await page.getByRole("button").filter({
      has: page.getByRole("heading", { name: projectName!, exact: true }),
    }).click();
    await page.getByRole("tab", { name: "Plan", exact: true }).click();
    await page.getByRole("button", { name: "Review an outline change" }).click();
  }

  await openPlanning();
  await page.getByRole("combobox", { name: "Change", exact: true }).selectOption("create_unassigned_task");
  await page.getByRole("combobox", { name: "Outline item" }).selectOption({ label: "Verify release" });
  await page.getByRole("combobox", { name: "Project week" }).selectOption({ label: "Week 1" });
  await page.getByLabel("Estimated hours").fill("3");
  const [http] = await Promise.all([
    page.waitForResponse((response) =>
      response.request().method() === "POST" && response.url().endsWith("/structural-repairs/prepare"),
    ),
    page.getByRole("button", { name: "Prepare structural review" }).click(),
  ]);
  expect(http.ok()).toBeTruthy();
  const prepared = await http.json();
  const projectId = prepared.review.project_id;
  const itemId = prepared.review.write_set.new_tasks[0].item.id;
  await expect(page.getByText("“Verify release” is blocked by T2.")).toBeVisible();
  await expect(page.getByText("Team capacity for the new Tasks has not been verified.")).toBeVisible();

  const outlineUrl = `/api/v1/projects/${projectId}/planning-outline`;
  const before = (await (await page.request.get(outlineUrl)).json()).outline;
  expect(before.task_ids_by_plan_item[itemId]).toBeUndefined();

  await openPlanning();
  await page.getByRole("button", { name: "Review pending change for Verify release" }).click();
  await expect(page.getByText("Add prerequisite T2 → Verify release")).toBeVisible();
  await page.getByRole("button", { name: "Approve structural change" }).click();
  await expect(page.getByText("Structural change applied.")).toBeVisible();
  const after = (await (await page.request.get(outlineUrl)).json()).outline;
  expect(after.task_ids_by_plan_item).toEqual({
    ...before.task_ids_by_plan_item,
    [itemId]: expect.any(String),
  });

  await openPlanning();
  await expect(page.getByRole("button", { name: "Review pending change for Verify release" })).toHaveCount(0);
  await page.getByRole("button", { name: "Deliverable progress" }).click();
  await expect(page.getByText("Verify release · To do · Waiting on 1 prerequisite")).toBeVisible();
});
