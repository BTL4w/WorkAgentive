import { fireEvent, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";

import { renderWithAppProviders } from "@/test/render";

import { MarkdownContent } from "./markdown-content";

afterEach(() => vi.unstubAllGlobals());

it("renders GFM and copies raw fenced code", () => {
  const writeText = vi.fn().mockResolvedValue(undefined);
  vi.stubGlobal("navigator", Object.create(navigator, { clipboard: { value: { writeText } } }));
  const { container } = renderWithAppProviders(<MarkdownContent
    text={"| Task | Hours |\n| --- | --- |\n| Review | 2 |\n\n- Review\n\n```sql\nselect 1;\n```"}
  />);
  expect(screen.getByRole("table")).toBeVisible();
  expect(screen.getByRole("list")).toBeVisible();
  expect(container.querySelector("pre code")).toHaveTextContent("select 1;");
  fireEvent.click(screen.getByRole("button", { name: "Sao chép mã" }));
  expect(writeText).toHaveBeenCalledWith("select 1;\n");
});

it("renders only allowed actionable links", () => {
  const { container } = renderWithAppProviders(<MarkdownContent text={[
    "[Secure](https://example.test) [HTTP](http://example.test) [Mail](mailto:team@example.test)",
    "[Script](javascript:alert%281%29) [Data](data:text/plain,x) [Relative](//example.test)",
    '<img src="https://example.test/tracker" onerror="alert(1)">',
    "![Tracker](https://example.test/tracker)",
  ].join("\n\n")} />);
  for (const [name, url] of [
    ["Secure", "https://example.test"],
    ["HTTP", "http://example.test"],
    ["Mail", "mailto:team@example.test"],
  ]) {
    const link = screen.getByRole("link", { name });
    expect(link).toHaveAttribute("href", url);
    expect(link).toHaveAttribute("target", "_blank");
    expect(link).toHaveAttribute("rel", "noopener noreferrer");
  }
  expect(screen.getAllByRole("link")).toHaveLength(3);
  expect(container.querySelector("img")).toBeNull();
});

it("heals unfinished bold and fences without activating an unfinished link", () => {
  const { container } = renderWithAppProviders(<>
    <MarkdownContent text="**Chào" isAnimating />
    <MarkdownContent text={"\x60\x60\x60sql\nselect 1;"} isAnimating />
    <MarkdownContent text="[x](https://exa" isAnimating />
  </>);
  expect(container.querySelector("strong")).toHaveTextContent("Chào");
  expect(container.querySelector("pre code")).toHaveTextContent("select 1;");
  expect(container.querySelector("a")).toBeNull();
});

it("leaves inline numbering unchanged for the Markdown parser", () => {
  renderWithAppProviders(<MarkdownContent text={
    "1. **Điều phối công việc:** hiểu mục tiêu. 2. Định vị dự án chưa rõ: tìm dự án. 3. Trả lời trực tiếp câu hỏi."
  } />);
  expect(screen.getAllByRole("listitem")).toHaveLength(1);
  expect(screen.getAllByRole("listitem")[0]).toHaveTextContent("2. Định vị dự án chưa rõ: tìm dự án. 3. Trả lời trực tiếp câu hỏi.");
});

it("preserves numbers in inline code, fenced code, and ordinary prose", () => {
  const { container } = renderWithAppProviders(<MarkdownContent text={[
    "1. Chạy `echo 2. test 3. done` rồi kiểm tra. 2. Hoàn tất. 3. Báo cáo.",
    "```text\n1. Giữ 2. nguyên 3. dòng\n```",
    "Phiên bản 1.2.3 ra mắt ngày 2. Tháng tới cập nhật.",
  ].join("\n\n")} />);
  expect(container.querySelector("pre code")?.textContent).toBe("1. Giữ 2. nguyên 3. dòng");
  expect(screen.getByText("echo 2. test 3. done")).toBeInTheDocument();
  expect(screen.getAllByRole("listitem")).toHaveLength(1);
  expect(screen.getByText("Phiên bản 1.2.3 ra mắt ngày 2. Tháng tới cập nhật.")).toBeInTheDocument();
});
