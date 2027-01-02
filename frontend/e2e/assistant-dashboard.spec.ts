import { expect, test } from "@playwright/test";

test("weekly dashboard survives reload and fits desktop and mobile chat", async ({ page }) => {
  await page.goto("/login");
  await page.getByLabel("Email").fill("manager@example.test");
  await page.locator('input[type="password"]').fill("WorkDemo123!");
  await page.locator('input[type="password"]').press("Enter");
  await expect(page.getByLabel("Nhắn cho Trợ lý AI")).toBeVisible();

  const id = "11111111-1111-4111-8111-111111111111";
  const conversation = {
    id, title: "Tải tuần 1", locale: "vi", status: "ACTIVE",
    last_message_sequence: 1, last_event_sequence: 1,
    created_at: "2027-01-02T08:00:00Z", updated_at: "2027-01-02T08:00:00Z",
  };
  const message = {
    id: "11111111-1111-4111-8111-111111111112", sequence: 1, role: "ASSISTANT",
    created_at: conversation.created_at, content_blocks: [{ kind: "text", text: "Tuần 1" }],
    workload_layout: { blocks: ["metrics", "donut", "grouped", "table"], columns: ["before", "capacity", "spare"] },
    current_workload: { week: 1, project_tasks: 3, rows: [
      { member: "Minh", allocated: 48, capacity: 40, unknown_efforts: 0 },
      { member: "Lan", allocated: 32, capacity: 40, unknown_efforts: 0 },
    ] },
  };
  await page.route(url => url.pathname === "/api/v1/ai/conversations",
    route => route.fulfill({ json: { items: [conversation] } }));
  await page.route(url => url.pathname === `/api/v1/ai/conversations/${id}`,
    route => route.fulfill({ json: { conversation, messages: [message] } }));
  await page.goto(`/?view=assistant&conversation=${id}`);
  const panel = page.getByRole("region", { name: /Tải hiện tại/ });
  await expect(panel.getByRole("table")).toContainText("-8 h");
  await page.reload();
  for (const width of [1440, 390]) {
    await page.setViewportSize({ width, height: 900 });
    const figures = panel.locator("figure");
    await expect(figures).toHaveCount(2);
    await expect(figures.first()).toContainText("48 h · 60%");
    await expect.poll(() => figures.evaluateAll(items =>
      items[0].getBoundingClientRect().top === items[1].getBoundingClientRect().top
    )).toBe(width === 1440);
    const ring = await panel.locator("figure svg").boundingBox();
    expect(ring?.height).toBeGreaterThan(100);
    expect(await panel.evaluate(el => el.scrollWidth <= el.clientWidth)).toBe(true);
    expect(await figures.evaluateAll(items => items.every(el => el.scrollWidth <= el.clientWidth))).toBe(true);
  }
});
