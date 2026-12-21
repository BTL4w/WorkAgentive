import { render, screen, fireEvent, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { afterEach, expect, it, vi } from "vitest";
import { AppLocaleProvider } from "@/shared/i18n/locale-provider";
import { RiskPanel } from "./risk-panel";

const id = "11111111-1111-4111-8111-111111111111";
const ready = { id, task_id: id, task_version: 1, state: "READY", evaluated_at: "2026-10-03T00:00:00Z", band: "HIGH", limitation: "", policy_version: "risk.ai.v1", model_ref: "mock", prompt_version: "risk-assessment.v1", schema_version: "risk-judgment.v1", input_snapshot: { task_id: id, task_version: 1, facts: [{ id: "task:1", kind: "TASK", values: { title: "Prepare shipment", overdue: true } }], missing: ["CAPACITY"] }, judgment: { score: "83", rationale: "Delivery needs review", observations: [{ text: "Deadline passed", source_ids: ["task:1"] }], limitations: ["Capacity unavailable"], recommendations: ["Discuss delivery date"] } };
afterEach(() => vi.unstubAllGlobals());
function mount() { render(<QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}><AppLocaleProvider initialLocale="en"><RiskPanel taskId={id} organizationId="org" actorMembershipId="member" /></AppLocaleProvider></QueryClientProvider>); }
it("shows the exact AI score, cited facts, advice and separate human disposition", async () => {
 const fetch = vi.fn(async (path: string, init?: RequestInit) => new Response(JSON.stringify(path.endsWith("/reviews") ? init?.method === "POST" ? { id, risk_id: id, actor_membership_id: id, at: ready.evaluated_at, disposition: "ACCEPTED_EXPLANATION", reason: "Supplier confirmed" } : [] : ready), { status: 200, headers: { "Content-Type": "application/json" } }));
 vi.stubGlobal("fetch", fetch); mount();
 expect(await screen.findByText("83 / 100")).toBeInTheDocument();
 expect(screen.getByText("Delivery needs review")).toBeInTheDocument();
 expect(screen.getByText("Discuss delivery date")).toBeInTheDocument();
 fireEvent.click(screen.getByText("Task · Prepare shipment"));
 expect(screen.getByText("task:1")).toBeVisible();
 fireEvent.change(screen.getByLabelText("Review reason"), { target: { value: "Supplier confirmed" } });
 fireEvent.change(screen.getByLabelText("Manager disposition"), { target: { value: "ACCEPTED_EXPLANATION" } });
 fireEvent.click(screen.getByRole("button", { name: "Record review" }));
 await waitFor(() => expect(fetch.mock.calls.some(call => call[1]?.method === "POST")).toBe(true));
 expect(screen.getByText("83 / 100")).toBeInTheDocument();
});
it("does not display a numeric score for unavailable or stale results", async () => {
 vi.stubGlobal("fetch", vi.fn(async () => new Response(JSON.stringify({ ...ready, state: "UNAVAILABLE", judgment: null, band: null, limitation: "MODEL_UNAVAILABLE" }), { status: 200, headers: { "Content-Type": "application/json" } })));
 mount(); expect(await screen.findByText("Assessment unavailable")).toBeInTheDocument();
 expect(screen.queryByText("83 / 100")).not.toBeInTheDocument();
});

it("keeps manual review usable after denied AI refresh and retains its retry key", async () => {
 const refreshKeys: string[] = [];
 let reviews = 0;
 vi.stubGlobal("fetch", vi.fn(async (path: string, init?: RequestInit) => {
  const response = (body: unknown, status = 200) => new Response(JSON.stringify(body), {status,headers:{"Content-Type":"application/json"}});
  if (path.endsWith("/refresh")) {
   refreshKeys.push(new Headers(init?.headers).get("Idempotency-Key")!);
   return refreshKeys.length === 1 ? response({error:{code:"AI_ADMISSION_UNAVAILABLE",message_key:"safe",request_id:"reference",details:{retry_after_seconds:5}}},503) : response({...ready,state:"PENDING",judgment:null},202);
  }
  if (path.endsWith("/reviews")) {
   if (init?.method === "POST") { reviews++; return response({id,risk_id:id,actor_membership_id:id,at:ready.evaluated_at,disposition:"NEEDS_FOLLOWUP",reason:"Discuss manually"}); }
   return response([]);
  }
  return response(ready);
 }));
 mount(); await screen.findByText("83 / 100");
 fireEvent.click(screen.getByRole("button",{name:"Refresh assessment"}));
 await screen.findByRole("alert");
 fireEvent.change(screen.getByLabelText("Review reason"),{target:{value:"Discuss manually"}});
 const review=screen.getByRole("button",{name:"Record review"});
 expect(review).toBeEnabled();
 fireEvent.click(review);
 await waitFor(()=>expect(reviews).toBe(1));
 const refresh=screen.getByRole("button",{name:"Refresh assessment"});
 await waitFor(()=>expect(refresh).toBeEnabled());
 fireEvent.click(refresh);
 await waitFor(()=>expect(refreshKeys).toHaveLength(2));
 expect(refreshKeys[1]).toBe(refreshKeys[0]);
});

it.each(["UNAVAILABLE", "READY"])("shows confirmed report warnings independently of %s model citations", async state => {
 const warning = { id: "warning:confirmed", kind: "WARNING", values: { assessment_id: id, update_id: id, acknowledged_at: ready.evaluated_at, warnings: [{ id, code: "LOW_SUPPORT" }] } };
 vi.stubGlobal("fetch", vi.fn(async (path: string) => new Response(JSON.stringify(path.endsWith("/reviews") ? [] : { ...ready, state, judgment: state === "READY" ? ready.judgment : null, band: state === "READY" ? ready.band : null, input_snapshot: { ...ready.input_snapshot, facts: [...ready.input_snapshot.facts, warning] } }), { status: 200, headers: { "Content-Type": "application/json" } })));
 mount();
 expect(await screen.findByText("Confirmed report warnings")).toBeVisible();
 expect(screen.getByText("Evidence support below 70/100")).toBeVisible();
 expect(screen.getByText("These warnings apply to the confirmed report, which may cover several tasks.")).toBeVisible();
});

it("renders the worker's new assessment version without losing the stored evidence", async () => {
 const result = { ...ready, prompt_version: "risk-assessment.v2" };
 vi.stubGlobal("fetch", vi.fn(async (path: string) =>
   new Response(JSON.stringify(path.endsWith("/reviews") ? [] : result), { status: 200, headers: { "Content-Type": "application/json" } })
 ));
 mount();
 expect(await screen.findByText("83 / 100")).toBeInTheDocument();
 expect(screen.getByText("Deadline passed")).toBeInTheDocument();
});

it("keeps missing data visible and lets readers expand long AI notes and remaining actions", async () => {
 const rationale = "Detailed explanation. ".repeat(16).trim();
 const judgment = {...ready.judgment, rationale, recommendations: ["First", "Second", "Third"]};
 vi.stubGlobal("fetch", vi.fn(async (path: string) =>
   Response.json(path.endsWith("/reviews") ? [] : { ...ready, judgment })
 ));
 mount();
 expect(await screen.findByText("83 / 100")).toBeVisible();
 expect(screen.getByText(/Missing context/i)).toBeVisible();
 expect(screen.getByText(rationale)).not.toBeVisible();
 fireEvent.click(screen.getByText("Why this score?"));
 expect(screen.getByText(rationale)).toBeVisible();
 expect(screen.getByText("Third")).not.toBeVisible();
 fireEvent.click(screen.getByText(/Show 1 more/));
 expect(screen.getByText("Third")).toBeVisible();
});
