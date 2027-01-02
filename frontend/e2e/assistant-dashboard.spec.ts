import { expect, test } from "@playwright/test";

for (const variant of ["grouped", "bars", "weighted"]) {
  const weighted = variant === "weighted";
  const chart = weighted ? "grouped" : variant;
  test(`weekly dashboard with ${variant} fits desktop and mobile after reload`, async ({ page }) => {
    const single = chart === "bars";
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
      workload_layout: {
        ...(weighted && { version: "2", root: { type: "column", children: [
          "metrics", { type: "row", weights: [1, 2], children: ["donut", chart] }, "table",
        ] } }),
        blocks: ["metrics", "donut", chart, "table"], columns: ["before", "capacity", "spare"] },
      current_workload: { week: 1, project_tasks: 3, rows: [
        { member: "Minh", allocated: 48, capacity: 40, unknown_efforts: 0 },
        { member: "Lan", allocated: single ? 0 : 32, capacity: 40, unknown_efforts: 0 },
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
      await expect(figures.first()).toContainText(single ? "48 h · 100%" : "48 h · 60%");
      if (single) {
        await expect(figures.first()).toContainText("0 h · 0%");
        await expect(figures.last()).toContainText("Vượt 8 h");
      }
      await expect.poll(() => figures.evaluateAll(items =>
        items[0].getBoundingClientRect().top === items[1].getBoundingClientRect().top
      )).toBe(width === 1440);
      if (weighted && width === 1440) {
        const ratio = await figures.evaluateAll(items => items[1].clientWidth / items[0].clientWidth);
        expect(ratio).toBeGreaterThan(1.9);
        expect(ratio).toBeLessThan(2.1);
      }
      const ring = await panel.locator("figure svg").boundingBox();
      expect(ring?.height).toBeGreaterThan(80);
      if (single) expect(ring?.height).toBeLessThan(110);
      else expect(ring?.height).toBeGreaterThan(140);
      expect(await panel.evaluate(el => el.scrollWidth <= el.clientWidth)).toBe(true);
      expect(await figures.evaluateAll(items => items.every(el => el.scrollWidth <= el.clientWidth))).toBe(true);
    }
  });
}
