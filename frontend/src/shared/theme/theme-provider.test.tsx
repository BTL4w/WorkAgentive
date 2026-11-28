import { fireEvent, screen } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";

import { renderWithAppProviders } from "@/test/render";

import { THEME_STORAGE_KEY } from "./theme-provider";
import { ThemeToggle } from "./theme-toggle";

describe("ThemeProvider & ThemeToggle", () => {
  afterEach(() => {
    window.localStorage.clear();
    delete document.documentElement.dataset.theme;
  });

  it("defaults to dark theme and toggles cleanly to light with persistence", () => {
    renderWithAppProviders(<ThemeToggle />);

    expect(document.documentElement.dataset.theme).toBe("dark");
    const button = screen.getByRole("button", { name: "Chuyển sang giao diện sáng" });
    fireEvent.click(button);

    expect(document.documentElement.dataset.theme).toBe("light");
    expect(window.localStorage.getItem(THEME_STORAGE_KEY)).toBe("light");
    expect(screen.getByRole("button", { name: "Chuyển sang giao diện tối" })).toBeVisible();
  });
});
