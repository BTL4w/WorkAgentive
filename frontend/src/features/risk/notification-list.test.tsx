import { render, screen, fireEvent, within, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { expect, it, vi } from "vitest";
import { AppLocaleProvider } from "@/shared/i18n/locale-provider";
import { NotificationList } from "./notification-list";
import { markRead, notifications } from "./api";
import { getTask } from "@/features/work/api";

vi.mock("./api", () => ({ notifications: vi.fn(), markRead: vi.fn() }));
vi.mock("@/features/work/api", () => ({ getTask: vi.fn(async (id: string) => ({ title: "Task " + id })) }));

it("groups repeated alerts by task and kind, loads visible titles and marks only one alert read", async () => {
  const notices: Awaited<ReturnType<typeof notifications>> = Array.from({ length: 100 }, (_, i) => ({
    id: String(i),
    task_id: String(Math.floor(i / 3)),
    risk_id: String(i),
    created_at: "2026-12-21T11:05:53.055670Z",
    read: false,
    kind: i === 2 ? "SEVERE_BLOCKER" : "HIGH_RISK",
  }));
  vi.mocked(notifications).mockImplementation(async () => notices.slice());
  vi.mocked(markRead).mockImplementation(async (id) => {
    const i = Number(id);
    notices[i] = { ...notices[i], read: true };
    return notices[i];
  });
  const open = vi.fn();
  render(
    <QueryClientProvider client={new QueryClient()}>
      <AppLocaleProvider initialLocale="en">
        <NotificationList organizationId="org" actorMembershipId="member" onOpenTask={open} />
      </AppLocaleProvider>
    </QueryClientProvider>,
  );
  fireEvent.click(screen.getByText("Risk notifications"));
  await screen.findByText("100 unread");
  await waitFor(() => expect(screen.getAllByText("Task 0")).toHaveLength(2));
  expect(getTask).toHaveBeenCalledTimes(3);
  const rows = screen.getAllByRole("listitem");
  expect(rows).toHaveLength(4);
  expect(rows[0]).not.toHaveTextContent("T11:05");
  const first = within(rows[0]);
  fireEvent.click(first.getByText("1 earlier · 1 unread"));
  fireEvent.click(first.getAllByRole("button", { name: "Mark read" })[1]);
  await screen.findByText("99 unread");
  expect(markRead).toHaveBeenCalledWith("1", expect.any(String));
  expect(markRead).toHaveBeenCalledTimes(1);
  fireEvent.click(screen.getByRole("button", { name: "Unread" }));
  expect(screen.queryByText("1 earlier · 0 unread")).toBeNull();
  fireEvent.click(screen.getByRole("button", { name: "Next page" }));
  await screen.findAllByText("Task 3");
  fireEvent.click(screen.getAllByRole("button", { name: "Open task" })[0]);
  expect(open).toHaveBeenCalledWith("3");
});
