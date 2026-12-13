// Explicit, local-only evaluation. The demo API may make billable model calls.
import { readFile } from "node:fs/promises";
import { chromium } from "@playwright/test";

const prompts = JSON.parse(
  await readFile(new URL("../../ai/evaluations/t17/prompts.json", import.meta.url), "utf8"),
);
const selected = process.argv.slice(2);
if (!selected.length || selected.some((id) => !Object.hasOwn(prompts, id))) {
  throw new Error(`Select cases from: ${Object.keys(prompts).join(", ")}`);
}
if (process.env.RUN_T17_DEMO !== "1") {
  throw new Error("Set RUN_T17_DEMO=1 after checking the isolated demo and provider budget.");
}

async function waitForAnswer(page, previous, turn) {
  const deadline = Date.now() + 240_000;
  while (Date.now() < deadline) {
    await page.waitForTimeout(1500);
    const id = new URL(page.url()).searchParams.get("conversation");
    if (!id || (turn === 1 && id === previous)) continue;
    if (turn > 1 && id !== previous) throw new Error("Lost follow-up conversation");
    const response = await page.request.get(`/api/v1/ai/conversations/${encodeURIComponent(id)}`);
    if (!response.ok()) throw new Error(`Conversation read failed (${response.status()})`);
    const { messages } = await response.json();
    const replies = messages.filter((message) => message.role === "ASSISTANT");
    const reply = replies[turn - 1];
    if (reply?.content_blocks.some((block) => block.kind !== "activity")) {
      return { id, blocks: reply.content_blocks.map((block) => block.kind) };
    }
  }
  throw new Error("Timed out waiting for a saved answer. Check the job before rerunning.");
}

const browser = await chromium.launch();
try {
  const page = await browser.newPage({ baseURL: "http://127.0.0.1:3055" });
  await page.goto("/login");
  await page.getByLabel("Email").fill("manager@example.test");
  await page.getByLabel("Mật khẩu").fill("WorkDemo123!");
  await page.getByRole("button", { name: "Đăng nhập" }).click();
  await page.getByRole("button", { name: "Đăng xuất" }).waitFor();
  for (const caseId of selected) {
    let previous = new URL(page.url()).searchParams.get("conversation");
    await page.getByRole("navigation", { name: "Điều hướng chính" })
      .getByRole("button", { name: "Cuộc trò chuyện mới" }).click();
    for (const [index, prompt] of prompts[caseId].entries()) {
      await page.getByLabel("Nhắn cho Trợ lý AI").fill(prompt);
      await page.getByRole("button", { name: "Gửi", exact: true }).click();
      const turn = index + 1;
      const { id, blocks } = await waitForAnswer(page, previous, turn);
      console.log(JSON.stringify({ caseId, turn, conversation: id, blocks }));
      previous = id;
    }
  }
} finally {
  await browser.close();
}
