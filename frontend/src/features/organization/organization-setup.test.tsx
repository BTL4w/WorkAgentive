import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { useSyncExternalStore, type ReactNode } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import OrganizationPage from "@/app/organization/page";
import HomePage from "@/app/page";
import type { MeResponse } from "@/shared/api/contracts";
import { authError, jsonResponse, managerActor, renderWithAppProviders } from "@/test/render";

import type { OrganizationSetupSnapshot, UpdateOrganizationSetup } from "./contracts";
import { OrganizationProfilePage } from "./organization-profile-page";
import { defaultHours, emptyException, rebaseSetupDraft, setupDraft, suggestedLocalization } from "./setup-draft";

const replace = vi.hoisted(() => vi.fn());
function subscribe(onChange: () => void) {
  window.addEventListener("popstate", onChange);
  return () => window.removeEventListener("popstate", onChange);
}
vi.mock("next/navigation", () => ({
  useRouter: () => ({ replace }),
  useSearchParams: () => new URLSearchParams(useSyncExternalStore(subscribe, () => location.search, () => "")),
}));
vi.mock("next/link", () => ({
  default: ({ href, children, ...props }: { href: string; children: ReactNode }) => (
    <a href={href} {...props} onClick={(event) => {
      event.preventDefault();
      window.history.pushState({}, "", href);
      window.dispatchEvent(new PopStateEvent("popstate"));
    }}>{children}</a>
  ),
}));

const currentPath = "/api/v1/organization/current";
const setupPath = `${currentPath}/setup`;
const date = "2026-12-06T05:00:00Z";
const organization = {
  id: managerActor.membership.organization_id,
  name: "Demo Organization",
  slug: "demo-organization",
  organization_type: null,
  industry: "Công nghệ",
  industries: ["Công nghệ"],
  business_activities: [],
  description: null,
  size_range: null,
  website: null,
  logo_url: null,
  status: "ACTIVE" as const,
  created_at: date,
  updated_at: date,
};
const initialSetup: OrganizationSetupSnapshot = {
  organization,
  workspace: { id: "44444444-4444-4444-8444-444444444444", name: "Demo Workspace" },
  localization: null,
  calendar: null,
  calendar_exceptions: [],
  holiday_catalog: [],
  holiday_calendar: null,
  supported_currencies: ["VND", "USD"],
  setup_status: "PENDING",
  setup_completed_at: null,
  settings_updated_at: date,
  revision: 1,
};

function mockSession(
  role: MeResponse["membership"]["role"] = "ADMIN",
  startingSnapshot = initialSetup,
) {
  const actor = { ...managerActor, membership: { ...managerActor.membership, role } };
  let snapshot = structuredClone(startingSnapshot);
  let conflictOnce = false;
  const writes: UpdateOrganizationSetup[] = [];
  const fetch = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const path = String(input);
    if (path === "/api/v1/me") return jsonResponse(actor);
    if (path === "/api/v1/ai/conversations") return jsonResponse({ items: [] });
    if (path === currentPath) {
      const { id, name, slug } = snapshot.organization;
      return jsonResponse({
        organization: { id, name, slug }, workspace: snapshot.workspace, timezone: snapshot.localization?.timezone ?? null,
        setup_status: snapshot.setup_status, revision: snapshot.revision,
      });
    }
    if (path !== setupPath) throw new Error(`Unexpected request: ${path}`);
    if (init?.method !== "PATCH") return jsonResponse(snapshot);
    const patch: UpdateOrganizationSetup = JSON.parse(String(init.body));
    writes.push(patch);
    if (conflictOnce) {
      conflictOnce = false;
      snapshot = {
        ...snapshot, revision: snapshot.revision + 1,
        organization: { ...snapshot.organization, industries: [...snapshot.organization.industries, "Nghiên cứu"] },
      };
      const { error } = authError("ORGANIZATION_REVISION_CONFLICT");
      return jsonResponse({ error: { ...error, details: { current_revision: snapshot.revision } } }, 409);
    }
    snapshot = {
      ...snapshot,
      organization: { ...snapshot.organization, ...patch.profile, name: patch.organization_name ?? snapshot.organization.name },
      workspace: { ...snapshot.workspace, name: patch.workspace_name ?? snapshot.workspace.name },
      localization: patch.localization ?? snapshot.localization,
      calendar: patch.calendar ? {
        ...patch.calendar, break_duration_minutes: 60, standard_daily_minutes: 480, standard_daily_hours: 8,
      } : snapshot.calendar,
      calendar_exceptions: patch.calendar_exceptions ?? snapshot.calendar_exceptions,
      setup_status: patch.localization && patch.calendar ? "COMPLETED" : snapshot.setup_status,
      revision: snapshot.revision + 1,
    };
    return jsonResponse(snapshot);
  });
  vi.stubGlobal("fetch", fetch);
  return { fetch, writes, conflictOnSave: () => { conflictOnce = true; } };
}

function selectSection(name: string) {
  fireEvent.click(within(screen.getByRole("navigation", { name: "Cài đặt tổ chức" })).getByRole("link", { name }));
}

describe("progressive organization profile", () => {
  beforeEach(() => {
    history.replaceState({}, "", "/organization");
    replace.mockReset();
  });
  afterEach(() => vi.unstubAllGlobals());

  it("leaves a pending admin in the workspace until they choose Organization Settings", async () => {
    mockSession();
    renderWithAppProviders(<HomePage />);
    expect(await screen.findByRole("link", { name: "Cài đặt tổ chức" })).toHaveAttribute("href", "/organization");
    expect(screen.queryByRole("dialog")).toBeNull();
  });

  it("keeps organization settings restricted to administrators", async () => {
    const { fetch } = mockSession("MANAGER");
    renderWithAppProviders(<OrganizationPage />);
    expect(await screen.findByText(/Chỉ quản trị viên/)).toBeVisible();
    expect(fetch.mock.calls.some(([path]) => path === setupPath)).toBe(false);
  });

  it("refreshes a previously cached profile when returning to the page", async () => {
    mockSession("ADMIN", {
      ...initialSetup, revision: 2, organization: { ...organization, name: "Updated from another session" },
    });
    const actor = { ...managerActor, membership: { ...managerActor.membership, role: "ADMIN" as const } };
    const queryClient = new QueryClient();
    queryClient.setQueryData(["organization", actor.membership.organization_id, actor.membership.id, "setup"], initialSetup);
    renderWithAppProviders(
      <QueryClientProvider client={queryClient}><OrganizationProfilePage actor={actor} /></QueryClientProvider>,
    );
    expect(await screen.findByRole("heading", { name: "Updated from another session" })).toBeVisible();
  });

  it("saves multiple industries and optional profile data without confirming proposed settings", async () => {
    const { writes } = mockSession();
    const first = renderWithAppProviders(<OrganizationPage />);
    fireEvent.click(await screen.findByRole("button", { name: "Chỉnh sửa hồ sơ" }));
    fireEvent.change(screen.getByLabelText("Tên tổ chức"), { target: { value: "UIT" } });
    fireEvent.change(screen.getByRole("combobox", { name: /Loại hình tổ chức/ }), { target: { value: "university" } });
    const industries = screen.getByRole("combobox", { name: /Lĩnh vực hoạt động/ });
    fireEvent.change(industries, { target: { value: "Giáo dục" } });
    fireEvent.keyDown(industries, { key: "ArrowDown" });
    fireEvent.keyDown(industries, { key: "Enter" });
    fireEvent.change(industries, { target: { value: "  CÔNG NGHỆ " } });
    fireEvent.keyDown(industries, { key: "Enter" });
    fireEvent.change(industries, { target: { value: "Nông nghiệp" } });
    fireEvent.keyDown(industries, { key: "Enter" });
    fireEvent.click(screen.getByRole("button", { name: "Xóa Nông nghiệp" }));
    const activities = screen.getByRole("combobox", { name: /Hoạt động chính/ });
    fireEvent.change(activities, { target: { value: "Hợp tác doanh nghiệp" } });
    fireEvent.keyDown(activities, { key: "Enter" });
    selectSection("Khu vực và ngôn ngữ");
    selectSection("Tổng quan");
    expect(screen.getByRole("button", { name: /Xóa Giáo dục/ })).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Lưu hồ sơ" }));
    expect(await screen.findByRole("heading", { name: "UIT" })).toBeVisible();
    expect(writes).toEqual([expect.objectContaining({
      organization_name: "UIT",
      profile: expect.objectContaining({
        organization_type: "university", industries: ["Công nghệ", "Giáo dục"],
        business_activities: ["Hợp tác doanh nghiệp"],
      }),
    })]);
    expect(writes[0]).not.toHaveProperty("localization");
    expect(writes[0]).not.toHaveProperty("calendar");
    first.unmount();
    renderWithAppProviders(<OrganizationPage />);
    expect(await screen.findByRole("heading", { name: "UIT" })).toBeVisible();
    expect(screen.getByText("Giáo dục")).toBeVisible();
    expect(screen.getByText("Hợp tác doanh nghiệp")).toBeVisible();
    expect(screen.getByText("Chưa xác nhận")).toBeVisible();
  });

  it("requires an explicit confirmation for the first schedule and saves subsequent sections independently", async () => {
    const { writes } = mockSession();
    renderWithAppProviders(<OrganizationPage />);
    fireEvent.click(await screen.findByRole("button", { name: "Chỉnh sửa hồ sơ" }));
    fireEvent.change(screen.getByLabelText("Tên tổ chức"), { target: { value: "Draft name" } });
    selectSection("Lịch làm việc");
    expect(screen.getByText(/Đây là lịch đề xuất/)).toBeVisible();
    expect(screen.getByRole("link", { name: "Kiểm tra khu vực và ngôn ngữ" })).toHaveAttribute("href", "/organization?section=region");
    fireEvent.click(screen.getByRole("checkbox", { name: "Thứ Bảy" }));
    expect(screen.getByText("48,0 h")).toBeVisible();
    expect(writes).toHaveLength(0);
    fireEvent.click(screen.getByRole("button", { name: "Xác nhận khu vực và lịch làm việc" }));
    await screen.findByRole("button", { name: "Lưu lịch làm việc" });
    expect(writes[0].localization?.timezone).toBeTruthy();
    expect(writes[0].calendar?.working_days).toContain(6);
    expect(writes[0]).not.toHaveProperty("organization_name");
    selectSection("Tổng quan");
    expect(screen.getByLabelText("Tên tổ chức")).toHaveValue("Draft name");
    selectSection("Khu vực và ngôn ngữ");
    fireEvent.click(screen.getByRole("button", { name: "Lưu khu vực và ngôn ngữ" }));
    await waitFor(() => expect(writes).toHaveLength(2));
    expect(writes[1]).not.toHaveProperty("calendar");
  });

  it("shows the saved website and logo on the profile overview", async () => {
    mockSession();
    const website = "https://example.test/";
    const logo = "https://example.test/logo.png";
    renderWithAppProviders(<OrganizationPage />);
    await screen.findByRole("heading", { name: organization.name });
    selectSection("Nâng cao");
    fireEvent.change(screen.getByLabelText("Website"), { target: { value: website } });
    fireEvent.change(screen.getByLabelText("URL logo"), { target: { value: logo } });
    fireEvent.click(screen.getByRole("button", { name: "Lưu cài đặt nâng cao" }));
    await screen.findByText("Đã lưu thay đổi.");
    selectSection("Tổng quan");
    expect(screen.getByRole("link", { name: website })).toHaveAttribute("href", website);
    expect(screen.getByAltText("")).toHaveAttribute("src", logo);
  });

  it("keeps incomplete calendar exceptions and independent schedule edits when rebasing", () => {
    const exception = { ...emptyException, ...defaultHours, kind: "WORKING" as const, local_date: "2026-12-08" };
    const base = setupDraft({ ...initialSetup, calendar_exceptions: [exception] },
      suggestedLocalization("vi", initialSetup.supported_currencies));
    const draft = {
      ...base,
      calendar: { ...base.calendar, working_days: [1, 2, 3, 4, 5, 7] },
      calendar_exceptions: [{ ...exception, label: "Local label" }, emptyException, { ...emptyException, label: "Next date" }],
    };
    const latest = {
      ...base,
      calendar: { ...base.calendar, working_days: [1, 2, 3, 4, 5, 6] },
      calendar_exceptions: [{ ...exception, working_hours_end: "18:00" }, { ...emptyException, local_date: "2026-12-18" }],
    };

    const rebased = rebaseSetupDraft(base, draft, latest);
    expect(rebased.calendar.working_days).toEqual([1, 2, 3, 4, 5, 6, 7]);
    expect(rebased.calendar_exceptions).toEqual([
      ...draft.calendar_exceptions.slice(1), { ...latest.calendar_exceptions[0], label: "Local label" }, latest.calendar_exceptions[1],
    ]);
  });

  it("reloads a conflicting revision and keeps both locally added and concurrently saved industries", async () => {
    const { writes, conflictOnSave } = mockSession();
    conflictOnSave();
    renderWithAppProviders(<OrganizationPage />);
    fireEvent.click(await screen.findByRole("button", { name: "Chỉnh sửa hồ sơ" }));
    const industries = screen.getByRole("combobox", { name: /Lĩnh vực hoạt động/ });
    fireEvent.change(industries, { target: { value: "Chuyển giao công nghệ" } });
    fireEvent.keyDown(industries, { key: "Enter" });
    fireEvent.click(screen.getByRole("button", { name: "Lưu hồ sơ" }));
    fireEvent.click(await screen.findByRole("button", { name: "Tải phiên bản mới" }));
    expect(await screen.findByRole("button", { name: /Xóa Nghiên cứu/ })).toBeVisible();
    expect(screen.getByRole("button", { name: /Xóa Chuyển giao công nghệ/ })).toBeVisible();
    expect(writes).toHaveLength(1);
    fireEvent.click(screen.getByRole("button", { name: "Lưu hồ sơ" }));
    await waitFor(() => expect(writes).toHaveLength(2));
    expect(writes[1].expected_revision).toBe(2);
    expect(writes[1].profile?.industries).toEqual(["Công nghệ", "Nghiên cứu", "Chuyển giao công nghệ"]);
  });
});
