import { expect, test } from "@playwright/test";

test.use({ actionTimeout: 10_000 });

test("Assistant Markdown stays within the transcript and respects paused scrolling", async ({ page }) => {
  await page.setViewportSize({ width: 420, height: 760 });
  await page.goto("/login");
  await page.getByLabel("Email").fill("employee@example.test");
  await page.getByLabel("Mật khẩu").fill("WorkDemo123!");
  await page.getByRole("button", { name: "Đăng nhập" }).click();
  await expect(page.getByLabel("Nhắn cho Trợ lý AI")).toBeVisible();

  const id = "11111111-1111-4111-8111-111111111111";
  const conversation = {
    id,
    title: "Markdown UI kiểm thử",
    locale: "vi",
    status: "ACTIVE",
    last_message_sequence: 24,
    last_event_sequence: 24,
    created_at: "2026-11-28T10:00:00Z",
    updated_at: "2026-11-28T10:00:00Z",
  };
  const columns = Array.from({ length: 10 }, (_, index) => `Column ${index + 1}`);
  const wideTable = [
    `| ${columns.join(" | ")} |`,
    `| ${columns.map(() => "---").join(" | ")} |`,
    `| ${columns.map(() => "Data with multiple words").join(" | ")} |`,
  ].join("\n");
  const message = (sequence: number, text: string) => ({
    id: `10000000-0000-4000-8000-${String(sequence).padStart(12, "0")}`,
    sequence,
    role: "ASSISTANT",
    content_blocks: [{ kind: "text", text }],
    created_at: conversation.created_at,
  });
  const history = Array.from({ length: 23 }, (_, index) => message(
    index + 1, `## Phản hồi ${index + 1}\n\nMột đoạn văn để kiểm tra cuộn tin nhắn.`,
  ));
  history.push(message(24, wideTable + "\n\n```js\n" + "const longLine = 1; ".repeat(50) + "\n```"));

  await page.addInitScript(() => {
    let durable: EventListener | undefined;
    class FixtureEventSource extends EventTarget {
      onopen: (() => void) | null = null;
      onerror: (() => void) | null = null;

      addEventListener(type: string, listener: EventListenerOrEventListenerObject | null) {
        super.addEventListener(type, listener);
        if (type === "assistant.turn.response.v1" && typeof listener === "function") durable = listener;
      }

      close() {
        durable = undefined;
      }
    }
    Object.defineProperty(window, "EventSource", { value: FixtureEventSource });
    window.addEventListener("assistant-fixture-response", () => {
      durable?.(new MessageEvent("assistant.turn.response.v1", { lastEventId: "25" }));
    });
  });
  await page.route((url) => url.pathname === "/api/v1/ai/conversations",
    (route) => route.fulfill({ json: { items: [conversation] } }));
  let latest = false;
  await page.route((url) => url.pathname === `/api/v1/ai/conversations/${id}`, (route) => route.fulfill({
    json: {
      conversation: latest ? { ...conversation, last_message_sequence: 25, last_event_sequence: 25 } : conversation,
      messages: latest ? [...history, message(25, "## Kết quả mới\n\n" + "Nội dung. ".repeat(220))] : history,
    },
  }));
  await page.goto(`/?view=assistant&conversation=${id}`);
  await expect(page.getByRole("button", { name: "Ẩn hoặc hiện danh sách cuộc trò chuyện" })).toHaveAttribute("aria-expanded", "false");
  const viewport = page.locator(".assistant-transcript");
  const table = viewport.getByRole("table");
  await expect(table).toBeVisible();
  const widths = await table.evaluate((node) => {
    const scrollContainer = node.parentElement!;
    return { client: scrollContainer.clientWidth, scroll: scrollContainer.scrollWidth };
  });
  expect(widths.scroll).toBeGreaterThan(widths.client);
  const code = viewport.locator("pre").first();
  await expect(code).toBeVisible();
  expect(await code.evaluate((el) => el.scrollWidth > el.clientWidth)).toBe(true);
  expect(await viewport.evaluate((el) => el.scrollWidth)).toBe(await viewport.evaluate((el) => el.clientWidth));
  const background = await table.evaluate((node) => getComputedStyle(node.parentElement!).backgroundColor);
  await page.getByRole("button", { name: "Chuyển sang giao diện sáng" }).click();
  await expect(page.locator("html")).toHaveAttribute("data-theme", "light");
  expect(await table.evaluate((node) => getComputedStyle(node.parentElement!).backgroundColor)).not.toBe(background);

  await viewport.evaluate((el) => { el.scrollTop -= 200; });
  const jump = page.getByRole("button", { name: "Về cuối cuộc trò chuyện" });
  await expect(jump).toBeVisible();
  const paused = await viewport.evaluate((el) => el.scrollTop);
  latest = true;
  await page.evaluate(() => window.dispatchEvent(new Event("assistant-fixture-response")));
  await page.getByRole("textbox", { name: "Nhắn cho Trợ lý AI" }).fill("Tiếp tục soạn");
  await expect(viewport.getByRole("heading", { name: "Kết quả mới" })).toBeAttached();
  await expect.poll(() => viewport.evaluate((el) => el.scrollTop)).toBe(paused);
  const toggle = page.locator(".assistant-sidebar-toggle");
  await toggle.click();
  await page.getByRole("button", { name: "Projects", exact: true }).click();
  await expect(page.locator(".assistant-workspace-content")).toBeVisible();
  await toggle.click();
  await page.getByRole("button", { name: conversation.title }).click();
  await expect(jump).toBeVisible();
  await expect.poll(() => viewport.evaluate((el) => el.scrollTop)).toBe(paused);
  await jump.click();
  await expect.poll(() => viewport.evaluate((el) =>
    Math.abs(el.scrollHeight - el.clientHeight - el.scrollTop))).toBeLessThan(2);
  await expect(jump).toHaveCount(0);
  await expect(page.getByRole("textbox", { name: "Nhắn cho Trợ lý AI" })).toHaveValue("Tiếp tục soạn");
});
