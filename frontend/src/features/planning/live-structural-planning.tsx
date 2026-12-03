"use client";

import { useQuery } from "@tanstack/react-query";
import { useTranslations } from "next-intl";
import { useRef, useState, type FormEvent, type ReactNode } from "react";

import { decideApproval } from "@/features/ai-proposals/api";
import type { Task } from "@/features/work/contracts";
import { ApiError, isDefinitiveMutationRejection } from "@/shared/api/client";

import { listPendingStructuralRepairs, prepareStructuralRepair } from "./api";
import type {
  ApprovedPlanOutline,
  ProjectWeek,
  StructuralRepairInput,
  StructuralRepairPrepared,
  TaskDependency,
} from "./contracts";

type Props = {
  projectId: string;
  queryScope: readonly string[];
  outline: ApprovedPlanOutline;
  tasks: Task[];
  weeks: ProjectWeek[];
  dependencies: TaskDependency[];
  onChange: () => Promise<void>;
};

export function LiveStructuralPlanning(props: Props) {
  const t = useTranslations("planning.structure");
  const [open, setOpen] = useState(false);
  return (
    <section className="mt-4 space-y-4">
      <button className="secondary-button" type="button" aria-expanded={open} onClick={() => setOpen(!open)}>
        {t("title")}
      </button>
      {open && <StructuralForm {...props} />}
    </section>
  );
}

type ChangeKind = StructuralRepairInput["patch"][number]["kind"];
type Message = "approved" | "rejected" | "stale" | "failed" | "invalid" | "keepTask" | "outsideProjection" | "dependencyDateConflict" | "commitmentDateConflict";

function StructuralForm({ projectId, queryScope, outline, tasks, weeks, dependencies, onChange }: Props) {
  const t = useTranslations("planning.structure");
  const [kind, setKind] = useState<ChangeKind>("refine_outline");
  const [prepared, setPrepared] = useState<StructuralRepairPrepared | null>(null);
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState<Message | null>(null);
  const [formVersion, setFormVersion] = useState(0);
  const attempt = useRef<{ signature: string; payload: StructuralRepairInput; key: string } | null>(null);
  const decision = useRef<{ action: "APPROVE" | "REJECT"; key: string } | null>(null);
  const pending = useQuery({
    queryKey: [...queryScope, "pending-structural-repairs"],
    queryFn: () => listPendingStructuralRepairs(projectId),
  });

  const deferred = new Set(outline.deferred_item_ids);
  const activeItems = outline.outline.work_items.filter((item) => outline.remaining_item_ids.includes(item.id) && !deferred.has(item.id));
  const parents = [...outline.outline.deliverables, ...activeItems.filter((item) => item.kind === "WORK_PACKAGE")];
  const openWeeks = weeks.filter((week) => week.status !== "COMPLETED");
  const eligibleSuccessors = tasks.filter((task) => task.status === "TO_DO" && (!task.project_week_id || openWeeks.some((week) => week.id === task.project_week_id)));
  const eligibleDependencyRemovals = dependencies.filter((edge) => eligibleSuccessors.some((task) => task.id === edge.successor_task_id));

  function taskTitle(taskId: string) {
    return tasks.find((task) => task.id === taskId)?.title ?? taskId;
  }

  function selectReview(value: StructuralRepairPrepared) {
    decision.current = null;
    setPrepared(value);
  }

  function buildPayload(values: Record<string, string>): StructuralRepairInput | null {
    const scope = { outline_item_ids: [] as string[], task_ids: [] as string[], week_ids: [] as string[] };
    const taskRef = (id: string) => ({ kind: "task" as const, id });
    switch (kind) {
      case "refine_outline": {
        if (!values.parent || !values.title.trim()) return null;
        const itemId = crypto.randomUUID();
        const criterion = values.criterion.trim();
        scope.outline_item_ids = [values.parent, itemId];
        return { scope, patch: [{
          kind, parent_id: values.parent, item_id: itemId, title: values.title.trim(),
          item_kind: values.itemKind === "WORK_PACKAGE" ? "WORK_PACKAGE" : "TASK",
          ...(criterion ? { acceptance_criterion: criterion, acceptance_criterion_id: crypto.randomUUID() } : {}),
        }] };
      }
      case "defer_outline": {
        if (!values.item) return null;
        const childrenByParent = new Map<string, string[]>();
        for (const { id, parent_id: parentId } of activeItems) {
          if (!parentId) continue;
          const children = childrenByParent.get(parentId) ?? [];
          children.push(id);
          childrenByParent.set(parentId, children);
        }
        const branch = new Set([values.item]);
        for (const id of branch) {
          for (const child of childrenByParent.get(id) ?? []) branch.add(child);
        }
        scope.outline_item_ids = [...branch];
        return { scope, patch: [{ kind, item_id: values.item }] };
      }
      case "create_unassigned_task": {
        if (!values.item || !values.week || !values.effort) return null;
        scope.outline_item_ids = [values.item];
        scope.week_ids = [values.week];
        const linkedTaskIds = outline.outline.dependencies.flatMap(({ predecessor_id, successor_id }) => {
          const other = successor_id === values.item ? predecessor_id : predecessor_id === values.item ? successor_id : null;
          return other && outline.task_ids_by_plan_item[other] ? [outline.task_ids_by_plan_item[other]] : [];
        });
        scope.task_ids = [...new Set(linkedTaskIds)];
        return { scope, patch: [{
          kind, item_id: values.item, project_week_id: values.week,
          estimated_effort_hours: Number(values.effort), ...(values.due ? { due_date: values.due } : {}),
        }] };
      }
      case "add_dependency":
      case "remove_dependency": {
        const edge = kind === "remove_dependency" ? eligibleDependencyRemovals.find((item) => item.id === values.edge) : null;
        const predecessor = edge?.predecessor_task_id ?? values.predecessor;
        const successor = edge?.successor_task_id ?? values.successor;
        if (!predecessor || !successor || predecessor === successor) return null;
        scope.task_ids = [predecessor, successor];
        return { scope, patch: [{ kind, predecessor: taskRef(predecessor), successor: taskRef(successor) }] };
      }
    }
  }

  async function prepare(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (busy) return;
    const fields = Object.fromEntries([...new FormData(event.currentTarget)].map(([name, value]) => [name, String(value)]));
    const signature = JSON.stringify([kind, fields]);
    if (attempt.current?.signature !== signature) {
      const payload = buildPayload(fields);
      if (!payload) { setMessage("invalid"); return; }
      attempt.current = { signature, payload, key: crypto.randomUUID() };
    }
    setBusy(true);
    setMessage(null);
    try {
      const { data } = await prepareStructuralRepair(projectId, attempt.current.payload, attempt.current.key);
      selectReview(data);
      attempt.current = null;
      void pending.refetch();
    } catch (error) {
      if (isDefinitiveMutationRejection(error)) attempt.current = null;
      const reason = error instanceof ApiError ? error.details.reason_code : undefined;
      setMessage(reason === "STRUCTURAL_KEEP_MATERIALIZED_TASK" ? "keepTask"
        : reason === "STRUCTURAL_PREREQUISITE_OUTSIDE_PROJECTION" ? "outsideProjection"
        : reason === "STRUCTURAL_DEPENDENCY_DATE_CONFLICT" ? "dependencyDateConflict"
        : reason === "STRUCTURAL_TASK_AFTER_DEADLINE" || reason === "STRUCTURAL_TASK_AFTER_MILESTONE" ? "commitmentDateConflict"
        : error instanceof ApiError && error.status === 422 ? "invalid" : "failed");
    } finally {
      setBusy(false);
    }
  }

  async function decide(action: "APPROVE" | "REJECT") {
    if (!prepared || busy) return;
    if (decision.current?.action !== action) decision.current = { action, key: crypto.randomUUID() };
    setBusy(true);
    setMessage(null);
    try {
      await decideApproval(prepared.approval_id, action, prepared.proposal_version, null, decision.current.key);
      setPrepared(null);
      setFormVersion((version) => version + 1);
      setMessage(action === "APPROVE" ? "approved" : "rejected");
      await Promise.all([pending.refetch(), onChange()]);
    } catch (error) {
      const stale = error instanceof ApiError && ["PROPOSAL_STALE", "APPROVAL_STATE_CONFLICT", "RESOURCE_VERSION_MISMATCH"].includes(error.code);
      setMessage(stale ? "stale" : "failed");
      if (stale) {
        setPrepared(null);
        await Promise.all([pending.refetch(), onChange()]);
      }
    } finally {
      setBusy(false);
    }
  }

  const option = (item: { id: string; title: string }) => <option key={item.id} value={item.id}>{item.title}</option>;
  const weekTitle = (id: string) => {
    const week = weeks.find((item) => item.id === id);
    return week ? t("weekNumber", { number: week.week_number }) : id;
  };

  return (
    <div className="space-y-4 rounded-xl border border-[var(--border)] p-4">
      {message && <p role={message === "approved" || message === "rejected" ? "status" : "alert"}>{t(message)}</p>}
      {prepared ? (
        <section aria-label={t("review")} className="space-y-4">
          <StructuralReview prepared={prepared} outline={outline} weekTitle={weekTitle} />
          <div className="flex flex-wrap gap-3">
            <button className="primary-button" type="button" disabled={busy} onClick={() => void decide("APPROVE")}>{t("approve")}</button>
            <button className="secondary-button" type="button" disabled={busy} onClick={() => void decide("REJECT")}>{t("reject")}</button>
            <button className="text-button" type="button" disabled={busy} onClick={() => setPrepared(null)}>{t("back")}</button>
          </div>
        </section>
      ) : (
        <>
          {pending.isError && <p role="alert">{t("pendingFailed")} <button className="text-button" type="button" onClick={() => void pending.refetch()}>{t("retry")}</button></p>}
          {!!pending.data?.length && (
            <div className="space-y-2">
              <h4 className="font-semibold">{t("pending")}</h4>
              {pending.data.map((value) => (
                <button className="text-button block" key={value.approval_id} type="button" onClick={() => selectReview(value)}>
                  {t("openReview", { summary: reviewSummary(value) })}
                </button>
              ))}
            </div>
          )}
          <form key={formVersion} onSubmit={prepare} className="space-y-3">
            <Field label={t("action")}>
              <select className="form-input" value={kind} onChange={(event) => setKind(event.target.value as ChangeKind)}>
                {(["refine_outline", "defer_outline", "create_unassigned_task", "add_dependency", "remove_dependency"] as const).map((action) => (
                  <option key={action} value={action}>{t(action)}</option>
                ))}
              </select>
            </Field>
            {kind === "refine_outline" && <>
              <Field label={t("parent")}><Select name="parent" placeholder={t("select")}>{parents.map(option)}</Select></Field>
              <Field label={t("itemKind")}><select className="form-input" name="itemKind"><option value="TASK">{t("TASK")}</option><option value="WORK_PACKAGE">{t("WORK_PACKAGE")}</option></select></Field>
              <Field label={t("itemTitle")}><input className="form-input" name="title" maxLength={200} required /></Field>
              <Field label={t("criterion")}><textarea className="form-input" name="criterion" maxLength={1000} /></Field>
            </>}
            {(kind === "defer_outline" || kind === "create_unassigned_task") && (
              <Field label={t("item")}>
                <Select key={kind} name="item" placeholder={t("select")}>
                  {activeItems.filter((item) => kind === "defer_outline" || item.kind === "TASK").map(option)}
                </Select>
              </Field>
            )}
            {kind === "defer_outline" && <p className="text-sm text-slate-600">{t("keepTask")}</p>}
            {kind === "create_unassigned_task" && <>
              <Field label={t("week")}><Select name="week" placeholder={t("select")}>{openWeeks.map((week) => option({ id: week.id, title: weekTitle(week.id) }))}</Select></Field>
              <Field label={t("effort")}><input className="form-input" name="effort" type="number" min={1} max={10000} required /></Field>
              <Field label={t("due")}><input className="form-input" name="due" type="date" /></Field>
            </>}
            {kind === "add_dependency" && <>
              <Field label={t("predecessor")}><Select name="predecessor" placeholder={t("select")}>{tasks.map(option)}</Select></Field>
              <Field label={t("successor")}><Select name="successor" placeholder={t("select")}>{eligibleSuccessors.map(option)}</Select></Field>
            </>}
            {kind === "remove_dependency" && (
              <Field label={t("dependency")}>
                <Select name="edge" placeholder={t("select")}>
                  {eligibleDependencyRemovals.map((edge) => option({ id: edge.id, title: `${taskTitle(edge.predecessor_task_id)} → ${taskTitle(edge.successor_task_id)}` }))}
                </Select>
              </Field>
            )}
            <button className="primary-button" type="submit" disabled={busy}>{t("prepare")}</button>
          </form>
        </>
      )}
    </div>
  );
}

function reviewSummary(value: StructuralRepairPrepared) {
  const { new_items, new_tasks, deferred_items, added_dependencies, removed_dependencies } = value.review.write_set;
  const names = new Map(value.review.read_set.tasks.map((task) => [task.task_id, task.title]));
  const edge = [...added_dependencies, ...removed_dependencies][0];
  return new_items[0]?.title ?? new_tasks[0]?.item.title ?? deferred_items[0]?.title
    ?? (edge ? `${names.get(edge.predecessor.id) ?? edge.predecessor.id} → ${names.get(edge.successor.id) ?? edge.successor.id}` : value.proposal_id);
}

function StructuralReview({ prepared, outline, weekTitle }: {
  prepared: StructuralRepairPrepared;
  outline: ApprovedPlanOutline;
  weekTitle: (id: string) => string;
}) {
  const t = useTranslations("planning.structure");
  const { write_set: changes, read_set: source, readiness, affected_deliverables: deliverables, findings } = prepared.review;
  const names = new Map([
    ...source.tasks.map((task) => [task.task_id, task.title] as const),
    ...[...outline.outline.deliverables, ...outline.outline.work_items, ...changes.new_items].map((item) => [item.id, item.title] as const),
  ]);
  const name = (id: string) => names.get(id) ?? id;
  const milestones = new Map(source.milestones.map((milestone) => [milestone.milestone_id, milestone]));
  const warningCodes = new Set(findings.map((finding) => finding.code));
  return (
    <>
      <h4 className="font-semibold">{t("review")}</h4>
      <p className="text-sm text-slate-600">{t("source", { version: source.outline_source.proposal_version, id: source.outline_source.proposal_id })}</p>
      <ul className="list-disc space-y-2 pl-5">
        {changes.new_items.map((item) => <li key={item.id}>{t("refined", { title: item.title, parent: name(item.parent_id), kind: t(item.kind) })}<ul>{item.acceptance_criteria.map((criterion) => <li key={criterion.id}>{criterion.statement}</li>)}</ul></li>)}
        {changes.deferred_items.map((item) => <li key={item.id}>{t("deferred", { title: item.title })}</li>)}
        {changes.new_tasks.map((task) => {
          const milestone = task.milestone_id ? milestones.get(task.milestone_id) : undefined;
          return (
            <li key={task.item.id}>
              {t("materialized", { title: task.item.title, week: weekTitle(task.project_week_id), hours: task.estimated_effort_hours, due: task.due_date ?? t("noDue") })}
              {milestone && <p>{milestone.target_date
                ? t("milestoneWithTarget", { name: milestone.name, date: milestone.target_date })
                : t("milestoneWithoutTarget", { name: milestone.name })}</p>}
              <ul>{task.item.acceptance_criteria.map((criterion) => <li key={criterion.id}>{criterion.statement}</li>)}</ul>
            </li>
          );
        })}
        {changes.added_dependencies.map((edge) => <li key={`+${edge.predecessor.id}:${edge.successor.id}`}>{t("edgeAdded", { left: name(edge.predecessor.id), right: name(edge.successor.id) })}</li>)}
        {changes.removed_dependencies.map((edge) => <li key={edge.dependency_id}>{t("edgeRemoved", { left: name(edge.predecessor.id), right: name(edge.successor.id) })}</li>)}
      </ul>
      {readiness.filter((item) => item.status === "BLOCKED").map((item) => <p key={item.item_id}>{t("blocked", { item: name(item.item_id), predecessors: item.blocking_predecessors.map(name).join(", ") })}</p>)}
      {[...warningCodes].map((code) => <p key={code}>{t(`findings.${code}`)}</p>)}
      {!!deliverables.length && <p>{t("deliverables", { titles: deliverables.map((item) => item.title).join(", ") })}</p>}
    </>
  );
}

function Field({ label, children }: { label: string; children: ReactNode }) {
  return <label className="block space-y-1 text-sm"><span className="font-medium">{label}</span>{children}</label>;
}

function Select({ name, placeholder, children }: { name: string; placeholder: string; children: ReactNode }) {
  return <select className="form-input" name={name} defaultValue="" required><option value="" disabled>{placeholder}</option>{children}</select>;
}
