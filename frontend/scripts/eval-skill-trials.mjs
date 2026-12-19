// The isolated test worker owns admission, spending, scheduling and reconciliation.
import { spawn } from "node:child_process";
import { createInterface } from "node:readline";

if (process.env.RUN_T17_DEMO !== "1" || process.argv.length !== 3) {
  throw new Error("Requires RUN_T17_DEMO=1 and a new measurements.jsonl path");
}
const { resolve } = await import("node:path");
const worker = spawn("uv", [
  "run", "--locked", "python", "-m", "tests.skill_trial_worker", resolve(process.argv[2]),
], { cwd: new URL("../../backend/", import.meta.url), stdio: ["pipe", "pipe", "inherit"] });
const done = new Promise((resolve, reject) => {
  worker.once("exit", resolve);
  worker.once("error", reject);
});
const origin = "http://127.0.0.1:3055";
async function login(browser) {
  const page = await browser.newPage({ baseURL: origin, serviceWorkers: "block" });
  await page.route("**/*", (route) => {
    const url = new URL(route.request().url());
    if (url.origin !== origin) return route.abort();
    // Never submit a trial to a different backend through a misconfigured UI proxy.
    if (url.pathname.startsWith("/api/v1/")) {
      url.port = "8055";
      return route.continue({ url: url.href });
    }
    return route.continue();
  });
  await page.goto("/login");
  await page.getByLabel("Email").fill("manager@example.test");
  await page.getByLabel("Mật khẩu").fill("WorkDemo123!");
  await page.getByRole("button", { name: "Đăng nhập" }).click();
  await page.getByRole("button", { name: "Đăng xuất" }).waitFor();
  return page;
}

let browser, page, previous;
try {
  for await (const line of createInterface({ input: worker.stdout })) {
    const { message, first } = JSON.parse(line);
    if (!browser) {
      const { chromium } = await import("@playwright/test");
      browser = await chromium.launch();
      page = await login(browser);
    }
    if (first) {
      await page.getByRole("navigation", { name: "Điều hướng chính" })
        .getByRole("button", { name: "Cuộc trò chuyện mới" }).click();
    } else {
      await page.goto(previous);
    }
    await page.getByLabel("Nhắn cho Trợ lý AI").fill(message);
    const [request] = await Promise.all([
      page.waitForRequest((r) => r.method() === "POST" && new URL(r.url()).pathname.endsWith("/messages")),
      page.getByRole("button", { name: "Gửi", exact: true }).click(),
    ]);
    const conversation = new URL(request.url()).pathname.split("/").at(-2);
    const key = request.headers()["idempotency-key"];
    // A lost HTTP acknowledgement never triggers another POST.
    const response = await request.response().catch(() => null);
    worker.stdin.write(JSON.stringify({ conversation, key, interrupted: response?.status() !== 202 }) + "\n");
    previous = new URL(page.url());
    previous.searchParams.set("conversation", conversation);
    previous = previous.href;
  }
  if ((await done) !== 0) throw new Error("Incomplete trial. Check saved jobs before any new batch.");
} finally {
  worker.stdin.end();
  await browser?.close();
}
