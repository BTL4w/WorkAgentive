import { expect, test, type Page } from "@playwright/test";

async function login(page: Page, role: "admin" | "manager") {
  await page.goto("/login");
  const account = page.getByRole("button", { name: new RegExp(role + "@example.test") });
  await expect(account).toBeVisible();
  await checkWidth(page);
  await account.click();
  const password = page.getByLabel("Mật khẩu", { exact: true });
  await expect(password).toBeFocused();
  await password.fill("WorkDemo123!");
  await page.getByRole("button", { name: "Đăng nhập" }).click();
  await expect(page.locator(".assistant-sidebar-toggle")).toBeVisible();
}

async function checkWidth(page: Page) {
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
  for (const panel of await page.locator(".assistant-workspace-content").all()) {
    expect(await panel.evaluate((el) => el.scrollWidth <= el.clientWidth)).toBe(true);
  }
}

test("mobile login and organization settings preserve the profile on cancel", async ({ page }) => {
  await page.setViewportSize({ width: 320, height: 800 });
  await login(page, "admin");
  await page.goto("/organization");
  const edit = page.getByRole("button", { name: "Chỉnh sửa hồ sơ" });
  await edit.click();
  const name = page.getByLabel("Tên tổ chức");
  await expect(name).toBeFocused();
  const original = await name.inputValue();
  await name.fill("Temporary name");
  await checkWidth(page);
  await page.getByRole("button", { name: "Hủy", exact: true }).click();
  await expect(edit).toBeFocused();
  await expect(page.getByRole("heading", { name: original })).toBeVisible();
  for (const section of ["Khu vực và ngôn ngữ", "Lịch làm việc", "Nâng cao"]) {
    const link = page.getByRole("link", { name: section, exact: true });
    await link.click();
    await expect(link).toHaveAttribute("aria-current", "page");
    await checkWidth(page);
  }
  await page.getByRole("button", { name: "en", exact: true }).click();
  await expect(page.locator("html")).toHaveAttribute("lang", "en");
  await checkWidth(page);
});

test("manager can navigate a narrow report without gaining organization edit access", async ({ page }) => {
  await login(page, "manager");
  const created = await page.request.post("/api/v1/projects", {
    headers: { "Idempotency-Key": crypto.randomUUID() },
    data: { name: "UI4 " + Date.now() },
  });
  expect(created.status()).toBe(201);
  const project = await created.json();
  await page.getByRole("button", { name: "Projects", exact: true }).click();
  await page.locator(".resource-card").filter({ hasText: project.name }).click();
  await page.setViewportSize({ width: 390, height: 844 });
  await page.getByRole("tab", { name: "Báo cáo", exact: true }).click();
  await page.getByRole("button", { name: "Tạo báo cáo", exact: true }).click();
  await page.getByRole("checkbox", { name: "Yêu cầu diễn giải bằng AI" }).uncheck();
  await page.getByRole("button", { name: "Tạo báo cáo số liệu" }).click();
  const article = page.getByRole("article", { name: "Chi tiết báo cáo" });
  await expect(article).toBeVisible();
  const history = page.locator("summary").filter({ hasText: "Lịch sử báo cáo" });
  await history.click();
  await page
    .getByRole("button", { name: /Báo cáo ngày ·/ })
    .first()
    .click();
  await expect(history).toBeFocused();
  await article.getByRole("button", { name: "Nguồn số liệu" }).click();
  await expect(article.getByRole("region", { name: "Nguồn số liệu" })).toBeInViewport();
  await checkWidth(page);

  const reports = await page.request.get(`/api/v1/reports?project_id=${project.id}`);
  const [report] = (await reports.json()).items;
  await page.goto(`/?project=${project.id}&report=${report.id}&version=${report.selected_version_id}`);
  await expect(article.getByText(report.selected_version_id, { exact: false })).toBeVisible();
  await expect(article.getByRole("button", { name: "Xuất bản chỉ số liệu" })).toHaveCount(0);
  await checkWidth(page);
  await page.goto("/organization");
  await expect(page.getByRole("alert").filter({ hasText: "Chỉ quản trị viên" })).toBeVisible();
  await expect(page.locator("form")).toHaveCount(0);
});
