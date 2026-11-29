import { expect, test } from "@playwright/test";

for (const [index, locale] of (["vi", "en"] as const).entries()) {
  test(`${locale}: committed SSE replay preserves cursor and rendered messages`, async ({ page }) => {
    await page.addInitScript(language => localStorage.setItem("work-management-locale", language), locale);
    await page.goto("/login");
    await page.getByLabel("Email").fill(`bench-0-${index + 4}@example.test`);
    await page.getByLabel(locale === "vi" ? "Mật khẩu" : "Password").fill("RedisBenchmarkOnly-2026!");
    const loggedIn = page.waitForResponse(r => r.url().endsWith("/api/v1/auth/login"));
    await page.getByRole("button", { name: locale === "vi" ? "Đăng nhập" : "Sign in", exact: true }).click();
    expect((await loggedIn).status()).toBe(200);
    await page.goto("/?view=assistant");
    await page.getByRole("button", { name: locale === "vi" ? "Cuộc trò chuyện mới" : "New conversation", exact: true }).first().click();
    const composer = page.getByRole("textbox", { name: locale === "vi" ? "Nhắn cho Trợ lý AI" : "Message the AI Assistant" });
    const text = `SSE replay fixture ${locale} ${crypto.randomUUID()}`;
    await composer.fill(text);
    const accepted = page.waitForResponse(r => r.request().method() === "POST" && /\/conversations\/[^/]+\/messages$/.test(new URL(r.url()).pathname));
    await page.getByRole("button", { name: locale === "vi" ? "Gửi" : "Send", exact: true }).click();
    const response = await accepted;
    expect(response.status()).toBe(202);
    const path = new URL(response.url()).pathname.replace(/\/messages$/, "");
    const before = await (await page.request.get(path)).json();
    // Use the browser's authenticated streaming fetch, including Last-Event-ID.
    // Abort after one frame; reopening performs a read, with no new POST/job.
    const frames = await page.evaluate(async ({ path }) => {
      async function readAfter(cursor: number) {
        const controller = new AbortController();
        const timer = setTimeout(() => controller.abort(), 20_000);
        try {
          const response = await fetch(`${path}/events`, { headers: { "Last-Event-ID": String(cursor) }, signal: controller.signal });
          if (!response.ok || !response.body) throw new Error("SSE_READ_FAILED");
          const reader = response.body.getReader();
          let data = "";
          while (true) {
            const next = await reader.read().catch(error => { throw new Error(`SSE read diagnostic: ${response.headers.get("content-type")} bytes=${data.length} prefix=${JSON.stringify(data.slice(0, 160))}`, { cause: error }); });
            if (next.done) throw new Error("EXPECTED_PERSISTED_FRAME");
            data += new TextDecoder().decode(next.value);
            for (const frame of data.split("\n\n").slice(0, -1)) {
              if (frame.startsWith("id:")) return frame;
            }
          }
        } finally {
          clearTimeout(timer);
          controller.abort();
        }
      }
      return [await readAfter(0), await readAfter(0)];
    }, { path });
    expect(frames[0]).toBe(frames[1]);
    expect(frames[0]).toContain("event: assistant.turn.queued.v1");
    const after = await (await page.request.get(path)).json();
    expect(after).toEqual(before);
    expect(after.messages.map((message: { id: string }) => message.id)).toEqual(before.messages.map((message: { id: string }) => message.id));
    await expect(page.getByText(text, { exact: true })).toHaveCount(1);
    await page.reload();
    await expect(page.getByText(text, { exact: true })).toHaveCount(1);
  });
}

test("a canonical snapshot replaces the draft before a late durable SSE notification", async ({ page }) => {
  const ids = {
    conversation: "11111111-1111-4111-8111-111111111111",
    turn: "22222222-2222-4222-8222-222222222222",
    run: "33333333-3333-4333-8333-333333333333",
    attempt: "44444444-4444-4444-8444-444444444444",
    message: "55555555-5555-4555-8555-555555555555",
  };
  await page.addInitScript(() => {
    localStorage.setItem("work-management-locale", "en");
    class FixtureEvents extends EventTarget {
      onopen: (() => void) | null = null;
      onerror: (() => void) | null = null;

      constructor() {
        super();
        window.addEventListener("assistant-fixture-event", this.receive);
        window.addEventListener("assistant-fixture-poll", this.poll);
      }

      private receive = (event: Event) => {
        const { type, data } = (event as CustomEvent).detail;
        this.dispatchEvent(new MessageEvent(type, { lastEventId: "1", data }));
      };

      private poll = () => this.onopen?.();

      close() {
        window.removeEventListener("assistant-fixture-event", this.receive);
        window.removeEventListener("assistant-fixture-poll", this.poll);
      }
    }
    Object.defineProperty(window, "EventSource", { value: FixtureEvents });
  });
  await page.goto("/login");
  await page.getByLabel("Email").fill("bench-0-4@example.test");
  await page.getByLabel("Password").fill("RedisBenchmarkOnly-2026!");
  await page.getByRole("button", { name: "Sign in", exact: true }).click();
  await expect(page.getByRole("button", { name: "Sign out" })).toBeVisible();

  const timestamp = "2026-11-28T10:00:00Z";
  const conversation = {
    id: ids.conversation,
    title: "Preview fixture",
    locale: "en",
    status: "ACTIVE",
    last_message_sequence: 0,
    last_event_sequence: 0,
    created_at: timestamp,
    updated_at: timestamp,
  };
  const draft = {
    conversation_id: ids.conversation,
    turn_id: ids.turn,
    orchestration_run_id: ids.run,
    attempt_id: ids.attempt,
    offset: 0,
    block_index: 0,
    kind: "append",
    text: "Draft text",
  };
  let committed = false;
  await page.route((url) => url.pathname === "/api/v1/ai/conversations",
    (route) => route.fulfill({ json: { items: [conversation] } }));
  await page.route((url) => url.pathname === `/api/v1/ai/conversations/${ids.conversation}`,
    (route) => route.fulfill({ json: committed ? {
      conversation: { ...conversation, last_message_sequence: 1, last_event_sequence: 1 },
      messages: [{
        id: ids.message,
        sequence: 1,
        role: "ASSISTANT",
        content_blocks: [{ kind: "text", text: "**Verified reply**" }],
        created_at: timestamp,
      }],
      response_refs: [{ turn_id: ids.turn, orchestration_run_id: ids.run, message_id: ids.message }],
    } : { conversation, messages: [], response_refs: [] } }));
  await page.goto(`/?view=assistant&conversation=${ids.conversation}`);
  await expect(page.getByRole("heading", { name: "How can I help?" })).toBeVisible();
  await page.evaluate((data) => window.dispatchEvent(new CustomEvent("assistant-fixture-event", {
    detail: { type: "assistant.turn.delta.v1", data: JSON.stringify(data) },
  })), draft);
  await expect(page.getByText("Draft text")).toBeVisible();
  await expect(page.getByText("Draft · Verifying")).toBeVisible();

  committed = true;
  await page.evaluate(() => window.dispatchEvent(new Event("assistant-fixture-poll")));
  await expect(page.getByText("Verified reply")).toHaveCount(1);
  await expect(page.getByText("Draft text")).toHaveCount(0);
  await page.evaluate((data) => window.dispatchEvent(new CustomEvent("assistant-fixture-event", {
    detail: { type: "assistant.turn.delta.v1", data: JSON.stringify(data) },
  })), { ...draft, offset: 1, text: "Late fragment" });
  await expect(page.getByText("Late fragment")).toHaveCount(0);
});
