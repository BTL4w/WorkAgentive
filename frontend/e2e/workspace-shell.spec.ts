import { expect, test } from "@playwright/test";

test("mobile navigation closes after selection and desktop keeps its own width", async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto("/login");
  await page.getByLabel("Email").fill("manager@example.test");
  await page.getByLabel("Mật khẩu").fill("WorkDemo123!");
  await page.getByRole("button", { name: "Đăng nhập" }).click();

  const toggle = page.getByRole("button", { name: "Ẩn hoặc hiện danh sách cuộc trò chuyện" });
  const projects = page.getByRole("button", { name: "Projects", exact: true });
  await expect(toggle).toHaveAttribute("aria-expanded", "false");
  await expect(page.getByLabel("Nhắn cho Trợ lý AI")).toBeVisible();
  await expect(page.getByLabel("Nhắn cho Trợ lý AI")).not.toBeFocused();
  await expect(page.getByRole("heading", { name: "Tôi có thể giúp gì cho bạn?" })).toBeInViewport();
  await toggle.click();
  await projects.click();
  await expect(toggle).toHaveAttribute("aria-expanded", "false");
  await expect(toggle).toBeFocused();
  await expect(page.locator(".assistant-workspace-content")).toBeVisible();
  await page.getByRole("button", { name: "Chuyển sang giao diện sáng" }).click();
  await expect(page.locator("html")).toHaveAttribute("data-theme", "light");

  await page.setViewportSize({ width: 1440, height: 900 });
  await expect(toggle).toHaveAttribute("aria-expanded", "true");
  await expect(projects).toHaveAttribute("aria-current", "page");
  await toggle.click();
  await expect(toggle).toHaveAttribute("aria-expanded", "false");
  await page.setViewportSize({ width: 320, height: 640 });
  await expect(projects).toBeHidden();
  await toggle.click();
  await page.getByRole("button", { name: "Cuộc trò chuyện mới" }).click();
  await expect(toggle).toHaveAttribute("aria-expanded", "false");
  await expect(page.getByLabel("Nhắn cho Trợ lý AI")).toBeVisible();
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBe(320);
  await page.setViewportSize({ width: 1280, height: 720 });
  await expect(projects).toBeVisible();
  await expect(toggle).toHaveAttribute("aria-expanded", "false");
});
