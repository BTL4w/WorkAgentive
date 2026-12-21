import { expect, test } from "@playwright/test";

test("project views share real transitions, filters and the completion gate", async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 900 });
  await page.goto("/login");
  await page.getByLabel("Email").fill("manager@example.test");
  await page.getByLabel("Mật khẩu").fill("WorkDemo123!");
  await page.getByRole("button", { name: "Đăng nhập" }).click();
  const projects = page.getByRole("button", { name: "Projects", exact: true });
  await expect(projects).toBeVisible();
  async function create(path: string, data: Record<string, unknown>) {
    const response = await page.request.post("/api/v1/" + path, {
      headers: { "Idempotency-Key": crypto.randomUUID() },
      data,
    });
    expect(response.ok(), await response.text()).toBe(true);
    return response.json();
  }
  const name = "UI3 " + Date.now();
  const project = await create("projects", { name });
  const week = await create("projects/" + project.id + "/weeks", {
    week_number: 1,
    start_date: "2026-09-28",
    end_date: "2026-10-04",
    objective: "Review",
  });
  const input = { project_id: project.id, project_week_id: week.id, estimated_effort_hours: 8 };
  const first = await create("tasks", { ...input, title: "Prepare release", due_date: "2026-10-01" });
  const last = await create("tasks", { ...input, title: "Review release", due_date: "2026-10-02" });
  await create("task-dependencies", { predecessor_task_id: first.id, successor_task_id: last.id });
  await projects.click();
  await page.locator(".resource-card").filter({ hasText: name }).click();
  const button = (name: string) => page.getByRole("button", { name, exact: true });
  await expect(button("Chờ 1")).toBeVisible();
  await page
    .locator("article")
    .filter({ hasText: first.title })
    .dragTo(page.locator(".pv-board [data-status=IN_PROGRESS]"));
  await expect(page.locator(".pv-board [data-status=IN_PROGRESS]")).toContainText(first.title);
  await button("List").click();
  const search = page.getByRole("searchbox", { name: "Tìm việc…" });
  await search.fill("Prepare");
  await expect(page.locator(".pv-row:not(.pv-sort)")).toHaveCount(1);
  await page.locator(".pv-menu").selectOption("DONE");
  await expect(button("Hoàn tất")).toBeEnabled();
  const current = await (await page.request.get("/api/v1/tasks/" + first.id)).json();
  expect(current.status).toBe("IN_PROGRESS");
  expect(current.version).toBe(first.version + 1);
  await page.keyboard.press("Escape");
  await button("Dependency").click();
  await expect(page.locator(".pv-map .pv-node")).toHaveCount(2);
  await expect(page.locator(".pv-map path[marker-end]")).toHaveCount(1);
  await button("Timeline").click();
  await expect(page.locator(".pv-track")).toHaveCount(1);
  await expect(page.locator(".pv-track b")).toHaveAttribute("title", "2026-09-28 → 2026-10-01");
  await button("Board").click();
  await page.setViewportSize({ width: 390, height: 844 });
  await button("Doing · 1").click();
  const card = button(first.title);
  await card.click();
  await expect(page.locator(".work-detail")).toBeVisible();
  await expect(search).toBeHidden();
  await page.keyboard.press("Escape");
  await expect(card).toBeFocused();
  await expect(card).toBeInViewport();
  await expect(search).toHaveValue("Prepare");
  expect(
    await page.locator(".assistant-workspace-content").evaluate((el) => el.scrollWidth <= el.clientWidth),
  ).toBe(true);
});
