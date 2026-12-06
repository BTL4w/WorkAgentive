import { focusManager } from "@tanstack/react-query";
import { act, fireEvent, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import HomePage from "@/app/page";
import LoginPage from "@/app/login/page";
import type { MeResponse } from "@/shared/api/contracts";
import { getMessages } from "@/shared/i18n/messages";
import { authError, jsonResponse, managerActor, renderWithAppProviders } from "@/test/render";

import type { CalendarException, CurrentOrganization, OrganizationSetupSnapshot } from "./contracts";

const navigation = vi.hoisted(() => ({ replace: vi.fn() }));
vi.mock("next/navigation", () => ({ useRouter: () => navigation }));

const currentPath = "/api/v1/organization/current";
const setupPath = `${currentPath}/setup`;
const timestamp = "2026-12-06T05:00:00Z";
const organization = {
  id: managerActor.membership.organization_id,
  name: "Demo Organization",
  slug: "demo-organization",
};
const workspace = { id: "44444444-4444-4444-8444-444444444444", name: "Demo Workspace" };
const serverException: CalendarException = {
  local_date: "2027-01-09", kind: "NON_WORKING", label: "Concurrent day off",
  working_hours_start: null, working_hours_end: null, break_start: null, break_end: null,
};
const pending: CurrentOrganization = {
  organization,
  workspace,
  timezone: null,
  setup_status: "PENDING",
  revision: 1,
};
const setup: OrganizationSetupSnapshot = {
  organization: {
    ...organization, industry: null, description: null, size_range: null, website: null,
    logo_url: null, status: "ACTIVE", created_at: timestamp, updated_at: timestamp,
  },
  workspace,
  localization: null,
  calendar: null,
  calendar_exceptions: [],
  holiday_calendar: null,
  holiday_catalog: [],
  supported_currencies: ["VND", "USD"],
  setup_status: "PENDING",
  setup_completed_at: null,
  settings_updated_at: timestamp,
  revision: 1,
};

function mockSession(
  role: MeResponse["membership"]["role"] = "ADMIN",
  status: CurrentOrganization["setup_status"] = "PENDING",
) {
  const actor = { ...managerActor, membership: { ...managerActor.membership, role } };
  let current = { ...pending, setup_status: status };
  let snapshot = { ...setup, setup_status: status };
  let conflict = false;
  let signedIn = true;
  let setupLoadFailure = false;
  let validationFailure = false;
  const writes: Record<string, unknown>[] = [];
  const fetch = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const path = String(input);
    if (path === "/api/v1/me") {
      return signedIn ? jsonResponse(actor) : jsonResponse(authError("AUTHENTICATION_REQUIRED"), 401);
    }
    if (path === "/api/v1/auth/login") {
      signedIn = true;
      return jsonResponse(actor);
    }
    if (path === "/api/v1/auth/logout") {
      signedIn = false;
      return new Response(null, { status: 204 });
    }
    if (path === "/api/v1/ai/conversations") return jsonResponse({ items: [] });
    if (path === currentPath) return jsonResponse(current);
    if (path === setupPath && init?.method === "PUT") {
      const payload = JSON.parse(String(init.body));
      writes.push(payload);
      if (conflict) {
        conflict = false;
        snapshot = {
          ...snapshot,
          revision: 2,
          workspace: { ...workspace, name: "Server Workspace" },
          organization: { ...snapshot.organization, description: "Concurrent profile change" },
          calendar_exceptions: [serverException],
        };
        const { error } = authError("ORGANIZATION_REVISION_CONFLICT");
        return jsonResponse({ error: { ...error, details: { current_revision: 2 } } }, 409);
      }
      if (validationFailure) {
        validationFailure = false;
        const { error } = authError("VALIDATION_FAILED");
        return jsonResponse({ error: {
          ...error,
          field_errors: [{ field: "calendar.working_hours_start", code: "VALUE_ERROR", message_key: "validation.invalid" }],
        } }, 422);
      }
      current = {
        ...current, setup_status: "COMPLETED", revision: snapshot.revision + 1,
        workspace: { ...workspace, name: payload.workspace_name },
      };
      return jsonResponse({
        ...snapshot,
        organization: { ...snapshot.organization, ...payload.profile },
        workspace: current.workspace,
        localization: payload.localization,
        calendar: {
          ...payload.calendar,
          break_duration_minutes: 60, standard_daily_minutes: 480, standard_daily_hours: 8,
        },
        calendar_exceptions: payload.calendar_exceptions,
        setup_status: current.setup_status,
        setup_completed_at: timestamp,
        revision: current.revision,
      });
    }
    if (path === setupPath) {
      if (setupLoadFailure) {
        setupLoadFailure = false;
        return jsonResponse(authError("INTERNAL_ERROR"), 500);
      }
      return jsonResponse(snapshot);
    }
    throw new Error(`Unexpected request: ${path}`);
  });
  vi.stubGlobal("fetch", fetch);
  return {
    fetch,
    writes,
    conflictOnNextSave: () => { conflict = true; },
    expireSession: () => { signedIn = false; },
    completeSetupElsewhere: () => {
      current = {
        ...current,
        setup_status: "COMPLETED",
        workspace: { ...workspace, name: "Completed elsewhere" },
        revision: 2,
      };
      snapshot = { ...snapshot, setup_status: "COMPLETED", revision: 2 };
    },
    failNextLoad: () => { setupLoadFailure = true; },
    failNextSaveValidation: () => { validationFailure = true; },
  };
}

async function fillSetup(exceptionDate?: string) {
  const dialog = within(await screen.findByRole("dialog"));
  fireEvent.change(await dialog.findByLabelText("Ngành hoạt động"), { target: { value: "Công nghệ" } });
  fireEvent.click(dialog.getByRole("button", { name: "Tiếp tục" }));
  fireEvent.change(dialog.getByLabelText("Tên Workspace"), { target: { value: "Delivery Workspace" } });
  fireEvent.click(dialog.getByRole("button", { name: "Tiếp tục" }));
  expect(dialog.getByRole("checkbox", { name: "Thứ Hai" })).toBeChecked();
  if (exceptionDate) {
    fireEvent.click(dialog.getByRole("button", { name: "Thêm ngày ngoại lệ" }));
    fireEvent.change(dialog.getByLabelText("Ngày", { exact: true }), { target: { value: exceptionDate } });
  }
  fireEvent.click(dialog.getByRole("button", { name: "Tiếp tục" }));
  return dialog;
}

describe("organization setup through the workspace", () => {
  beforeEach(() => {
    globalThis.history.replaceState({}, "", "/");
    localStorage.clear();
    navigation.replace.mockClear();
  });
  afterEach(() => {
    vi.unstubAllGlobals();
    focusManager.setFocused(undefined);
    localStorage.clear();
  });

  it("offers setup only to a pending admin", async () => {
    mockSession();
    const view = renderWithAppProviders(<HomePage />);
    expect(await screen.findByLabelText("Ngành hoạt động")).toBeVisible();
    view.unmount();

    for (const [role, status] of [["MANAGER", "PENDING"], ["EMPLOYEE", "PENDING"], ["ADMIN", "COMPLETED"]] as const) {
      localStorage.clear();
      const { fetch } = mockSession(role, status);
      const next = renderWithAppProviders(<HomePage />);
      expect(await screen.findByText("Demo Workspace")).toBeVisible();
      expect(screen.queryByRole("dialog")).toBeNull();
      expect(screen.queryByRole("button", { name: "Thiết lập tổ chức" }) !== null).toBe(role === "ADMIN");
      expect(fetch.mock.calls.some(([path]) => path === setupPath)).toBe(false);
      next.unmount();
    }
  });

  it("can dismiss and reopen setup, and clears the invitation after logout", async () => {
    mockSession();
    const first = renderWithAppProviders(<HomePage />);
    fireEvent.click(await screen.findByRole("button", { name: "Thiết lập sau" }));
    expect(screen.queryByRole("dialog")).toBeNull();
    first.unmount();

    const reloaded = renderWithAppProviders(<HomePage />);
    expect(await screen.findByText("Demo Workspace")).toBeVisible();
    expect(screen.queryByRole("dialog")).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Thiết lập tổ chức" }));
    expect(await screen.findByLabelText("Ngành hoạt động")).toBeVisible();
    fireEvent.click(screen.getByRole("button", { name: "Đóng" }));
    fireEvent.click(screen.getByRole("button", { name: "Đăng xuất" }));
    await waitFor(() => expect(navigation.replace).toHaveBeenCalledWith("/login"));
    expect(Object.keys(localStorage).some((key) => key.startsWith("organization-setup-offered:"))).toBe(false);
    reloaded.unmount();
  });

  it("offers setup again after a successful login following session expiry", async () => {
    const { expireSession } = mockSession();
    const first = renderWithAppProviders(<HomePage />);
    fireEvent.click(await screen.findByRole("button", { name: "Thiết lập sau" }));
    first.unmount();
    expireSession();

    const login = renderWithAppProviders(<LoginPage />);
    const labels = getMessages("vi").auth.login;
    fireEvent.change(await screen.findByLabelText(labels.password), { target: { value: "test-password" } });
    fireEvent.click(screen.getByRole("button", { name: labels.submit }));
    await waitFor(() => expect(navigation.replace).toHaveBeenCalledWith("/"));
    login.unmount();
    renderWithAppProviders(<HomePage />);
    expect(await screen.findByLabelText("Ngành hoạt động")).toBeVisible();
  });

  it("submits complete setup once and refreshes the workspace name", async () => {
    const { writes } = mockSession();
    renderWithAppProviders(<HomePage />);
    const dialog = await fillSetup();
    const save = dialog.getByRole("button", { name: "Lưu thiết lập" });
    fireEvent.click(save);
    fireEvent.click(save);

    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    expect(screen.getByText("Delivery Workspace")).toBeVisible();
    expect(writes).toEqual([{
      expected_revision: 1,
      profile: { industry: "Công nghệ", description: null, size_range: null, website: null, logo_url: null },
      workspace_name: "Delivery Workspace",
      localization: {
        timezone: "Asia/Ho_Chi_Minh", default_locale: "vi-VN", default_language: "vi",
        date_format: "DD/MM/YYYY", time_format: "24h", currency: "VND", week_starts_on: 1,
      },
      calendar: {
        working_days: [1, 2, 3, 4, 5], working_hours_start: "08:00", working_hours_end: "17:00",
        break_start: "12:00", break_end: "13:00", holiday_calendar_version_id: null,
      },
      calendar_exceptions: [],
    }]);
  });

  it("preserves edits on conflict and retries only after the admin confirms", async () => {
    const { writes, conflictOnNextSave } = mockSession();
    conflictOnNextSave();
    renderWithAppProviders(<HomePage />);
    const dialog = await fillSetup("2027-01-05");
    fireEvent.click(dialog.getByRole("button", { name: "Lưu thiết lập" }));
    expect(await dialog.findByText(/Phiên bản hiện tại là 2/)).toBeVisible();
    fireEvent.click(dialog.getByRole("button", { name: "Tải phiên bản mới" }));

    expect(await dialog.findByText("Server Workspace")).toBeVisible();
    expect(dialog.getByText("Delivery Workspace")).toBeVisible();
    expect(writes).toHaveLength(1);
    fireEvent.click(dialog.getByRole("button", { name: "Xác nhận và lưu" }));

    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    expect(screen.getByText("Delivery Workspace")).toBeVisible();
    expect(writes.map(({ expected_revision, workspace_name }) => ({ expected_revision, workspace_name }))).toEqual([
      { expected_revision: 1, workspace_name: "Delivery Workspace" },
      { expected_revision: 2, workspace_name: "Delivery Workspace" },
    ]);
    expect(writes[1].profile).toMatchObject({ industry: "Công nghệ", description: "Concurrent profile change" });
    expect(writes[1].calendar_exceptions).toMatchObject([{ local_date: "2027-01-05" }, serverException]);
  });

  it("keeps an invited draft open when a background refresh sees completed setup", async () => {
    const { completeSetupElsewhere } = mockSession();
    renderWithAppProviders(<HomePage />);
    const industry = await screen.findByLabelText("Ngành hoạt động");
    fireEvent.change(industry, { target: { value: "Công nghệ" } });
    act(() => {
      focusManager.setFocused(false);
      completeSetupElsewhere();
      focusManager.setFocused(true);
    });

    expect(await screen.findByText("Completed elsewhere")).toBeVisible();
    expect(screen.getByRole("dialog")).toBeVisible();
    expect(screen.getByLabelText("Ngành hoạt động")).toHaveValue("Công nghệ");
  });

  it("requires a valid work interval and both break times before review", async () => {
    mockSession();
    renderWithAppProviders(<HomePage />);
    const dialog = within(await screen.findByRole("dialog"));
    fireEvent.change(await dialog.findByLabelText("Ngành hoạt động"), { target: { value: "Công nghệ" } });
    fireEvent.click(dialog.getByRole("button", { name: "Tiếp tục" }));
    fireEvent.click(dialog.getByRole("button", { name: "Tiếp tục" }));
    fireEvent.change(dialog.getByLabelText("Kết thúc nghỉ"), { target: { value: "" } });
    fireEvent.click(dialog.getByRole("button", { name: "Tiếp tục" }));

    expect(dialog.getByLabelText("Kết thúc nghỉ")).toHaveAttribute("aria-invalid", "true");
    expect(dialog.queryByRole("button", { name: "Lưu thiết lập" })).toBeNull();
  });

  it("can retry loading setup, and shows a validation error on the affected field", async () => {
    const { failNextLoad, failNextSaveValidation } = mockSession();
    failNextLoad();
    failNextSaveValidation();
    renderWithAppProviders(<HomePage />);

    const dialog = within(await screen.findByRole("dialog"));
    expect(await dialog.findByText("Không tải được thiết lập tổ chức.")).toBeVisible();
    fireEvent.click(dialog.getByRole("button", { name: getMessages("vi").common.retry }));
    await fillSetup();
    fireEvent.click(dialog.getByRole("button", { name: "Lưu thiết lập" }));

    const field = await dialog.findByLabelText("Giờ bắt đầu");
    expect(field).toHaveAttribute("aria-invalid", "true");
    expect(field).toHaveAccessibleDescription("Kiểm tra giá trị của trường này.");
  });
});
