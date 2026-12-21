import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { managerActor, renderWithAppProviders } from "@/test/render";
import type { Member } from "@/features/work/contracts";

import { PeopleCapacityPanel } from "./people-capacity-panel";

const organizationId = managerActor.membership.organization_id;
const managerId = managerActor.membership.id;
const employeeId = "44444444-4444-4444-8444-444444444444";
const skillId = "55555555-5555-4555-8555-555555555555";
const personSkillId = "66666666-6666-4666-8666-666666666666";
const taskId = "77777777-7777-4777-8777-777777777777";
const timestamp = "2026-08-24T10:00:00Z";

const skill = {
  id: skillId, organization_id: organizationId, name: "Product design", normalized_name: "product design",
  description: null, active: true, version: 1, created_at: timestamp, updated_at: timestamp,
};
const savedPersonSkill = {
  id: personSkillId, organization_id: organizationId, membership_id: employeeId, skill_id: skillId,
  level: 5, verified_by_membership_id: managerId, verified_at: timestamp, version: 1,
  created_at: timestamp, updated_at: timestamp, active: true, evidence: [{
    id: "88888888-8888-4888-8888-888888888888", organization_id: organizationId, person_skill_id: personSkillId,
    evidence_type: "MANAGER_NOTE", summary: "Delivered launch UI", source_resource_type: "manager_note",
    source_resource_id: managerId, occurred_at: timestamp, created_by_membership_id: managerId, created_at: timestamp,
  }],
};
const workEvidence = {
  id: "99999999-9999-4999-8999-999999999999", organization_id: organizationId, membership_id: employeeId,
  evidence_type: "COMPLETED_TASK", summary: "Completed onboarding task", source_resource_type: "task",
  source_resource_id: taskId, source_resource_version: 3, observed_at: timestamp,
  created_by_membership_id: managerId, created_at: timestamp,
};
const memberPage = {
  items: [
    { membership_id: managerId, display_name: "Demo Manager", role: "MANAGER", is_active: true },
    { membership_id: employeeId, display_name: "Demo Employee", role: "EMPLOYEE", is_active: true },
  ], page: 1, page_size: 100, total: 2,
};
const employeeActor = {
  membership_id: employeeId,
  display_name: "Demo Employee",
  role: "EMPLOYEE" as const,
  is_active: true,
};
const response = (body: unknown, status = 200, headers: Record<string, string> = {}) => new Response(JSON.stringify(body), {
  status, headers: { "Content-Type": "application/json", ...headers },
});

function renderPeopleCapacity(canManage = true, actor: Member = { membership_id: managerId, display_name: "Demo Manager", role: "MANAGER", is_active: true }) {
  return renderWithAppProviders(<PeopleCapacityPanel
    organizationId={organizationId}
    actorMembershipId={actor.membership_id}
    actorMember={actor}
    canManage={canManage}
  />);
}

function stubPeopleApi() {
  vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const path = String(input);
    if (path === "/api/v1/members?is_active=true&page=1&page_size=100") return response(memberPage);
    if (path === "/api/v1/skills") return response([skill]);
    if (path === `/api/v1/members/${managerId}/skills`) return response([]);
    if (path === `/api/v1/members/${employeeId}/skills`) return response([]);
    if (path === `/api/v1/members/${managerId}/work-evidence`) return response([]);
    if (path === `/api/v1/members/${employeeId}/work-evidence`) return response([workEvidence]);
    if (path.startsWith("/api/v1/capacity")) return response([]);
    if (path.startsWith("/api/v1/leave")) return response([]);
    if (path.startsWith("/api/v1/workload")) return response([{
      membership_id: managerId,
      project_week_id: "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa",
      effective_capacity_hours: 40,
      allocated_effort_hours: 12,
      residual_capacity_hours: 28,
      workload_ratio: "0.3",
    }]);
    if (path === `/api/v1/members/${employeeId}/skills/${skillId}` && init?.method === "PUT") return response(savedPersonSkill, 200, { ETag: '"1"' });
    throw new Error(`Unexpected request: ${path}`);
  }));
}

describe("PeopleCapacityPanel", () => {
  afterEach(() => vi.unstubAllGlobals());

  it("filters both weekly workload and profiles while preserving the assignment list", async () => {
    stubPeopleApi();
    renderPeopleCapacity();
    await screen.findByText("12 / 40 giờ");
    const search = screen.getByRole("searchbox", { name: "Tìm theo tên thành viên" });
    fireEvent.change(search, { target: { value: "EMPLOYEE" } });
    expect(screen.getByText("Demo Employee")).toBeVisible();
    expect(screen.queryByText("Demo Manager")).not.toBeInTheDocument();
    expect(screen.queryByText("12 / 40 giờ")).not.toBeInTheDocument();
    fireEvent.change(search, { target: { value: "missing" } });
    expect(screen.getByText("Không tìm thấy thành viên phù hợp.")).toBeVisible();
    fireEvent.click(screen.getByRole("button", {name: "Thêm skill"}));
    expect(within(screen.getByLabelText("Thành viên")).getByText("Demo Manager")).toBeInTheDocument();
  });

  it("lets a Manager verify a level-5 skill with evidence", async () => {
    stubPeopleApi();
    renderPeopleCapacity();

    await screen.findByText("Demo Employee");
    fireEvent.click(screen.getByRole("button", { name: "Thêm skill" }));
    expect(screen.getByLabelText("Thành viên")).toHaveFocus();
    fireEvent.change(screen.getByLabelText("Thành viên"), { target: { value: employeeId } });
    fireEvent.change(screen.getByLabelText("Skill"), { target: { value: skillId } });
    fireEvent.change(screen.getByLabelText("Mức độ"), { target: { value: "5" } });
    fireEvent.change(screen.getByLabelText("Evidence"), { target: { value: "Delivered launch UI" } });
    fireEvent.click(screen.getByRole("button", { name: "Lưu skill" }));

    expect(await screen.findByText("Level 5")).toBeVisible();
    expect(screen.getByText("Verified by Demo Manager")).toBeVisible();
    expect(screen.getByRole("button", { name: "Thêm skill" })).toHaveFocus();
  });

  it("includes weekly capacity and derived workload in the people workspace", async () => {
    stubPeopleApi();
    renderPeopleCapacity();

    expect(await screen.findByRole("heading", { name: "Capacity & workload" })).toBeVisible();
    expect(await screen.findByText("12 / 40 giờ")).toBeVisible();
    expect(screen.getByText("30% capacity hiệu dụng đã được phân bổ.")).toBeVisible();
  });

  it("reuses frozen evidence and idempotency data when an upsert response is lost", async () => {
    const attempts: Array<{ idempotencyKey: string; occurredAt: string }> = [];
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const path = String(input);
      if (path === "/api/v1/members?is_active=true&page=1&page_size=100") return response(memberPage);
      if (path === "/api/v1/skills") return response([skill]);
      if (path === `/api/v1/members/${managerId}/skills`) return response([]);
      if (path === `/api/v1/members/${employeeId}/skills`) return response([]);
      if (path === `/api/v1/members/${managerId}/work-evidence`) return response([]);
      if (path === `/api/v1/members/${employeeId}/work-evidence`) return response([workEvidence]);
      if (path === `/api/v1/members/${employeeId}/skills/${skillId}` && init?.method === "PUT") {
        const headers = new Headers(init.headers);
        const body = JSON.parse(String(init.body)) as { evidence: Array<{ occurred_at: string }> };
        attempts.push({ idempotencyKey: headers.get("Idempotency-Key") ?? "", occurredAt: body.evidence[0]?.occurred_at ?? "" });
        if (attempts.length === 1) throw new TypeError("response lost after commit");
        return response(savedPersonSkill, 200, { ETag: '"1"', "Idempotency-Replayed": "true" });
      }
      throw new Error(`Unexpected request: ${path}`);
    }));
    renderPeopleCapacity();

    await screen.findByText("Demo Employee");
    fireEvent.click(screen.getByRole("button", { name: "Thêm skill" }));
    fireEvent.change(screen.getByLabelText("Thành viên"), { target: { value: employeeId } });
    fireEvent.change(screen.getByLabelText("Skill"), { target: { value: skillId } });
    fireEvent.change(screen.getByLabelText("Evidence"), { target: { value: "Frozen evidence" } });
    fireEvent.click(screen.getByRole("button", { name: "Lưu skill" }));
    await screen.findByText("Không thể hoàn tất thay đổi kỹ năng.");
    fireEvent.click(screen.getByRole("button", { name: "Lưu skill" }));

    expect(await screen.findByText("Level 5")).toBeVisible();
    expect(attempts).toHaveLength(2);
    expect(attempts[1]).toEqual(attempts[0]);
  });

  it("reuses the delete idempotency key after a lost response", async () => {
    const deleteKeys: string[] = [];
    const existing = { ...savedPersonSkill, level: 3, evidence: [] };
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const path = String(input);
      if (path === "/api/v1/members?is_active=true&page=1&page_size=100") return response(memberPage);
      if (path === "/api/v1/skills") return response([skill]);
      if (path === `/api/v1/members/${managerId}/skills`) return response([]);
      if (path === `/api/v1/members/${employeeId}/skills`) return response([existing]);
      if (path === `/api/v1/members/${managerId}/work-evidence`) return response([]);
      if (path === `/api/v1/members/${employeeId}/work-evidence`) return response([]);
      if (path === `/api/v1/members/${employeeId}/skills/${skillId}` && init?.method === "DELETE") {
        deleteKeys.push(new Headers(init.headers).get("Idempotency-Key") ?? "");
        if (deleteKeys.length === 1) throw new TypeError("response lost after delete");
        return response({ ...existing, active: false, version: 2 }, 200, { ETag: '"2"', "Idempotency-Replayed": "true" });
      }
      throw new Error(`Unexpected request: ${path}`);
    }));
    renderPeopleCapacity();

    await screen.findByText("Level 3");
    fireEvent.click(screen.getByRole("button", { name: "Xóa Product design của Demo Employee" }));
    await screen.findByText("Không thể hoàn tất thay đổi kỹ năng.");
    fireEvent.click(screen.getByRole("button", { name: "Xóa Product design của Demo Employee" }));

    await waitFor(() => expect(screen.queryByText("Level 3")).not.toBeInTheDocument());
    expect(deleteKeys).toHaveLength(2);
    expect(deleteKeys[1]).toBe(deleteKeys[0]);
  });

  it("closes the skill editor with Escape and restores focus to its trigger", async () => {
    stubPeopleApi();
    renderPeopleCapacity();

    await screen.findByText("Demo Employee");
    const addButton = screen.getByRole("button", { name: "Thêm skill" });
    fireEvent.click(addButton);
    expect(await screen.findByRole("dialog", { name: "Thêm kỹ năng đã xác minh" })).toBeVisible();

    fireEvent.keyDown(document, { key: "Escape" });

    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
    expect(addButton).toHaveFocus();
  });

  it("wraps Tab and Shift+Tab focus within the skill editor", async () => {
    stubPeopleApi();
    renderPeopleCapacity();

    await screen.findByText("Demo Employee");
    fireEvent.click(screen.getByRole("button", { name: "Thêm skill" }));
    await screen.findByRole("dialog", { name: "Thêm kỹ năng đã xác minh" });
    const memberField = screen.getByLabelText("Thành viên");
    const saveButton = screen.getByRole("button", { name: "Lưu skill" });
    saveButton.focus();

    fireEvent.keyDown(document, { key: "Tab" });
    expect(memberField).toHaveFocus();
    fireEvent.keyDown(document, { key: "Tab", shiftKey: true });
    expect(saveButton).toHaveFocus();
  });

  it("keeps focus in the dialog while every save control is disabled", async () => {
    let resolveMutation: (result: Response) => void = () => undefined;
    const mutation = new Promise<Response>((resolve) => { resolveMutation = resolve; });
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const path = String(input);
      if (path === "/api/v1/members?is_active=true&page=1&page_size=100") return response(memberPage);
      if (path === "/api/v1/skills") return response([skill]);
      if (path === `/api/v1/members/${managerId}/skills`) return response([]);
      if (path === `/api/v1/members/${employeeId}/skills`) return response([]);
      if (path === `/api/v1/members/${managerId}/work-evidence`) return response([]);
      if (path === `/api/v1/members/${employeeId}/work-evidence`) return response([workEvidence]);
      if (path === `/api/v1/members/${employeeId}/skills/${skillId}` && init?.method === "PUT") return mutation;
      throw new Error(`Unexpected request: ${path}`);
    }));
    renderPeopleCapacity();

    await screen.findByText("Demo Employee");
    fireEvent.click(screen.getByRole("button", { name: "Thêm skill" }));
    fireEvent.change(screen.getByLabelText("Thành viên"), { target: { value: employeeId } });
    fireEvent.change(screen.getByLabelText("Skill"), { target: { value: skillId } });
    fireEvent.click(screen.getByRole("button", { name: "Lưu skill" }));
    await waitFor(() => expect(screen.getByRole("button", { name: "Đang lưu…" })).toBeDisabled());

    const dialog = screen.getByRole("dialog", { name: "Thêm kỹ năng đã xác minh" });
    fireEvent.keyDown(document, { key: "Tab" });
    expect(dialog).toHaveFocus();
    fireEvent.keyDown(document, { key: "Tab", shiftKey: true });
    expect(dialog).toHaveFocus();

    resolveMutation(response(savedPersonSkill, 200, { ETag: '"1"' }));
    expect(await screen.findByText("Level 5")).toBeVisible();
  });

  it("shows versioned work-outcome provenance without a global score", async () => {
    stubPeopleApi();
    renderPeopleCapacity();

    expect(await screen.findByText("Completed onboarding task")).toBeVisible();
    expect(screen.getByText(new RegExp(taskId))).toHaveTextContent(timestamp);
    expect(screen.getByText(new RegExp(taskId))).toHaveTextContent(managerId);
    expect(screen.queryByText(/score/i)).not.toBeInTheDocument();
  });

  it("keeps the Employee view read-only", async () => {
    stubPeopleApi();
    renderPeopleCapacity(false);

    expect(await screen.findByText("Demo Manager")).toBeVisible();
    expect(screen.queryByRole("button", { name: "Thêm skill" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Sửa|Xóa/ })).not.toBeInTheDocument();
  });

  it("loads only the authenticated Employee skill record without calling the Manager-only member list", async () => {
    const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
      const path = String(input);
      if (path === "/api/v1/skills") return response([skill]);
      if (path === `/api/v1/members/${employeeId}/skills`) return response([{ ...savedPersonSkill, membership_id: employeeId }]);
      if (path === `/api/v1/members/${employeeId}/work-evidence`) return response([workEvidence]);
      throw new Error(`Employee must not request: ${path}`);
    });
    vi.stubGlobal("fetch", fetchMock);

    renderPeopleCapacity(false, employeeActor);

    expect(await screen.findByRole("heading", { name: "Demo Employee" })).toBeVisible();
    expect(screen.getByText("Completed onboarding task")).toBeVisible();
    expect(screen.getByText(`Verified by Thành viên ${managerId}`)).toBeVisible();
    expect(screen.getByText(new RegExp(taskId))).toHaveTextContent(managerId);
    expect(fetchMock.mock.calls.map(([input]) => String(input))).not.toContain("/api/v1/members?is_active=true&page=1&page_size=100");
  });

  it("shows an empty verified-skill state when only a tombstone is returned", async () => {
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
      const path = String(input);
      if (path === "/api/v1/members?is_active=true&page=1&page_size=100") return response(memberPage);
      if (path === "/api/v1/skills") return response([skill]);
      if (path === `/api/v1/members/${managerId}/skills`) return response([]);
      if (path === `/api/v1/members/${employeeId}/skills`) return response([{ ...savedPersonSkill, active: false, version: 2 }]);
      if (path === `/api/v1/members/${managerId}/work-evidence`) return response([]);
      if (path === `/api/v1/members/${employeeId}/work-evidence`) return response([]);
      throw new Error(`Unexpected request: ${path}`);
    }));

    renderPeopleCapacity();

    const employeeCard = (await screen.findByRole("heading", { name: "Demo Employee" })).closest("article");
    expect(employeeCard).not.toBeNull();
    expect(within(employeeCard!).getByText("Chưa có kỹ năng đã xác minh.")).toBeVisible();
    expect(within(employeeCard!).queryByRole("button", { name: "Sửa" })).not.toBeInTheDocument();
  });

  it("disables adding when the organization has no active skill catalog", async () => {
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
      const path = String(input);
      if (path === "/api/v1/members?is_active=true&page=1&page_size=100") return response(memberPage);
      if (path === "/api/v1/skills") return response([{ ...skill, active: false }]);
      if (path.endsWith("/skills") || path.endsWith("/work-evidence")) return response([]);
      throw new Error(`Unexpected request: ${path}`);
    }));

    renderPeopleCapacity();

    await screen.findByText("Demo Employee");
    expect(screen.getByRole("button", { name: "Thêm skill" })).toBeDisabled();
  });

  it("disables adding a skill when there are no people to assign it to", async () => {
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
      const path = String(input);
      if (path === "/api/v1/members?is_active=true&page=1&page_size=100") return response({ ...memberPage, items: [], total: 0 });
      if (path === "/api/v1/skills") return response([skill]);
      throw new Error(`Unexpected request: ${path}`);
    }));

    renderPeopleCapacity();

    expect(await screen.findByText("Chưa có thành viên đang hoạt động.")).toBeVisible();
    expect(screen.getByRole("button", { name: "Thêm skill" })).toBeDisabled();
  });

  it("rehydrates an edit with the fresh version after a stale rejection while preserving the draft", async () => {
    const existing = { ...savedPersonSkill, level: 3, version: 1, evidence: [] };
    const fresh = { ...existing, level: 4, version: 2 };
    const mutations: Array<{ ifMatch: string; idempotencyKey: string; payload: unknown }> = [];
    let skillReads = 0;
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const path = String(input);
      if (path === "/api/v1/members?is_active=true&page=1&page_size=100") return response(memberPage);
      if (path === "/api/v1/skills") return response([skill]);
      if (path === `/api/v1/members/${managerId}/skills`) return response([]);
      if (path === `/api/v1/members/${employeeId}/skills`) {
        skillReads += 1;
        return response(skillReads === 1 ? [existing] : [fresh]);
      }
      if (path === `/api/v1/members/${managerId}/work-evidence`) return response([]);
      if (path === `/api/v1/members/${employeeId}/work-evidence`) return response([]);
      if (path === `/api/v1/members/${employeeId}/skills/${skillId}` && init?.method === "PUT") {
        const headers = new Headers(init.headers);
        mutations.push({
          ifMatch: headers.get("If-Match") ?? "",
          idempotencyKey: headers.get("Idempotency-Key") ?? "",
          payload: JSON.parse(String(init.body)),
        });
        if (mutations.length === 1) return response({ error: {
          code: "RESOURCE_VERSION_MISMATCH", message_key: "people.error.stale", request_id: "request-stale", field_errors: [], details: {},
        } }, 409);
        return response({ ...fresh, level: 5 }, 200, { ETag: '"3"' });
      }
      throw new Error(`Unexpected request: ${path}`);
    }));

    renderPeopleCapacity();
    await screen.findByText("Level 3");
    fireEvent.click(screen.getByRole("button", { name: "Sửa Product design của Demo Employee" }));
    expect(await screen.findByRole("dialog", { name: "Sửa kỹ năng đã xác minh" })).toBeVisible();
    const skillSelect = screen.getByLabelText("Skill");
    expect(skillSelect).toBeDisabled();
    expect(screen.getByLabelText("Mức độ")).toHaveFocus();
    fireEvent.change(screen.getByLabelText("Mức độ"), { target: { value: "5" } });
    fireEvent.change(screen.getByLabelText("Evidence"), { target: { value: "Retain this draft" } });
    fireEvent.click(screen.getByRole("button", { name: "Lưu skill" }));

    await waitFor(() => expect(screen.getByText(/Dữ liệu kỹ năng đã thay đổi/)).toBeVisible());
    expect(screen.getByLabelText("Mức độ")).toHaveValue("5");
    expect(screen.getByLabelText("Evidence")).toHaveValue("Retain this draft");
    fireEvent.click(screen.getByRole("button", { name: "Lưu skill" }));
    await screen.findByText("Level 5");
    expect(mutations.map((mutation) => mutation.ifMatch)).toEqual(['"1"', '"2"']);
    expect(mutations.every((mutation) => mutation.idempotencyKey.length > 0)).toBe(true);
    expect(mutations[1]?.payload).toMatchObject({
      skill_id: skillId,
      level: 5,
      evidence: [{
        evidence_type: "MANAGER_NOTE",
        summary: "Retain this draft",
        source_resource_type: "manager_note",
        source_resource_id: managerId,
      }],
    });
  });

  it("maps API field errors to the related editor field", async () => {
    stubPeopleApi();
    const fetchMock = globalThis.fetch as ReturnType<typeof vi.fn>;
    fetchMock.mockImplementation(async (input: RequestInfo | URL, init?: RequestInit) => {
      const path = String(input);
      if (path === "/api/v1/members?is_active=true&page=1&page_size=100") return response(memberPage);
      if (path === "/api/v1/skills") return response([skill]);
      if (path === `/api/v1/members/${managerId}/skills`) return response([]);
      if (path === `/api/v1/members/${employeeId}/skills`) return response([]);
      if (path === `/api/v1/members/${managerId}/work-evidence`) return response([]);
      if (path === `/api/v1/members/${employeeId}/work-evidence`) return response([workEvidence]);
      if (path === `/api/v1/members/${employeeId}/skills/${skillId}` && init?.method === "PUT") return response({ error: {
        code: "VALIDATION_FAILED", message_key: "common.error.validation", request_id: "request-invalid",
        field_errors: [{ field: "level", code: "invalid_level", message_key: "people.error.level" }], details: {},
      } }, 422);
      throw new Error(`Unexpected request: ${path}`);
    });
    renderPeopleCapacity();
    await screen.findByText("Demo Employee");
    fireEvent.click(screen.getByRole("button", { name: "Thêm skill" }));
    fireEvent.change(screen.getByLabelText("Thành viên"), { target: { value: employeeId } });
    fireEvent.change(screen.getByLabelText("Skill"), { target: { value: skillId } });
    fireEvent.click(screen.getByRole("button", { name: "Lưu skill" }));

    expect(await screen.findByText("Mức độ phải từ 1 đến 5.")).toBeVisible();
    expect(screen.getByLabelText("Mức độ")).toHaveAttribute("aria-describedby", "people-skill-level-error");
  });

  it("maps local payload validation errors to the evidence field", async () => {
    stubPeopleApi();
    renderPeopleCapacity();

    await screen.findByText("Demo Employee");
    fireEvent.click(screen.getByRole("button", { name: "Thêm skill" }));
    fireEvent.change(screen.getByLabelText("Thành viên"), { target: { value: employeeId } });
    fireEvent.change(screen.getByLabelText("Skill"), { target: { value: skillId } });
    fireEvent.change(screen.getByLabelText("Evidence"), { target: { value: "x".repeat(2_001) } });
    fireEvent.click(screen.getByRole("button", { name: "Lưu skill" }));

    expect(await screen.findByText("Một hoặc nhiều trường không hợp lệ.")).toBeVisible();
    expect(screen.getByLabelText("Evidence")).toHaveAttribute("aria-describedby", "people-skill-evidence-error");
  });
});
