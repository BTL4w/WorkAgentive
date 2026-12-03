"use client";

import { useQuery } from "@tanstack/react-query";
import { useTranslations } from "next-intl";
import { useRef, useState, type FormEvent } from "react";

import { decideApproval } from "@/features/ai-proposals/api";
import type { Task } from "@/features/work/contracts";
import { ApiError } from "@/shared/api/client";

import { listPendingScheduleRepairs, prepareScheduleRepair, readDeliverableProgress } from "./api";
import type { ProjectWeek, ScheduleRepairPrepared } from "./contracts";

export function LiveProjectPlanning({ projectId, queryScope, tasks, weeks, onChange }: {
  projectId: string;
  queryScope: readonly string[];
  tasks: Task[];
  weeks: ProjectWeek[];
  onChange: () => Promise<void>;
}) {
  const t = useTranslations("planning.live");
  const [progressOpen, setProgressOpen] = useState(false);
  const [repairOpen, setRepairOpen] = useState(false);
  const progress = useQuery({
    queryKey: [...queryScope, "deliverable-progress"],
    queryFn: () => readDeliverableProgress(projectId),
    enabled: progressOpen,
  });
  const assessment = progress.data?.completion_assessment;
  const forecast = progress.data?.forecast;
  const outcomes = new Map(assessment?.criteria.map((item) => [item.criterion_id, item]));
  const remainingByDeliverable = new Map(assessment?.deliverables.map((item) => [
    item.deliverable_id, item.remaining_plan_item_ids.length,
  ]));

  function renderOutcome(criterion: {
    criterion_id: string;
    statement: string;
    status?: "ATTESTED" | "MISSING_EVIDENCE";
  }) {
    const outcome = outcomes.get(criterion.criterion_id);
    const label = outcome
      ? t(`outcome.${outcome.status}`)
      : criterion.status && t(`evidence.${criterion.status}`);
    return (
      <li key={criterion.criterion_id}>
        {criterion.statement}{label && ` · ${label}`}
        {outcome?.status === "MISSING" && outcome.verification && (
          <p>{t("verificationNeeded", { verification: outcome.verification })}</p>
        )}
      </li>
    );
  }

  const openWeeks = weeks.filter((week) => week.status !== "COMPLETED");
  const eligible = tasks.filter((task) => task.status !== "DONE" && openWeeks.some((week) => week.id === task.project_week_id));

  return (
    <section className="mt-6 space-y-4">
      <div className="flex flex-wrap gap-3">
        <button className="secondary-button" type="button" aria-expanded={progressOpen} onClick={() => setProgressOpen((open) => !open)}>{t("progress")}</button>
        <button className="secondary-button" type="button" aria-expanded={repairOpen} onClick={() => setRepairOpen((open) => !open)}>{t("reschedule")}</button>
      </div>
      {progressOpen && (
        <div role="region" aria-label={t("progress")}>
          {progress.isPending && <p role="status">{t("loading")}</p>}
          {progress.isError && <p role="alert">{t("failed")}</p>}
          {progress.data && !progress.data.outline_available && <p>{t("noOutline")}</p>}
          {assessment && <p className="font-semibold">{t(`completion.${assessment.status}`)}</p>}
          {forecast?.status === "UNKNOWN" && <p>{t("forecastUnknown")}</p>}
          {forecast?.status === "ESTIMATED" && forecast.earliest_date && forecast.latest_date && (
            <p>{t("forecastRange", { earliest: forecast.earliest_date, latest: forecast.latest_date })}</p>
          )}
          {progress.data?.deliverables.map((item) => (
            <article key={item.deliverable_id} className="rounded-xl border border-[var(--border)] p-4">
              <h4 className="font-semibold">{item.title}</h4>
              <p>{t(`requiredness.${item.requiredness}`)}{item.requiredness === "CONDITIONAL" && item.condition_met === null ? ` · ${t("conditionUnknown")}` : ""}</p>
              <p>{t("remaining", { count: remainingByDeliverable.get(item.deliverable_id) ?? item.remaining_plan_item_ids.length })}</p>
              <ul>
                {item.criteria.map(renderOutcome)}
                {assessment?.criteria
                  .filter((row) => row.deliverable_id === item.deliverable_id && row.work_item_id)
                  .map(({ criterion_id, statement }) => renderOutcome({ criterion_id, statement }))}
              </ul>
              <ul>{item.tasks.map((task) => <li key={task.task_id}>{task.title} · {t(`taskStatus.${task.status}`)}{task.open_blocker_ids.length > 0 && ` · ${t("blockers", { count: task.open_blocker_ids.length })}`}{task.blocking_predecessor_ids.length > 0 && ` · ${t("predecessors", { count: task.blocking_predecessor_ids.length })}`}<ul>{task.criteria.map((criterion) => <li key={criterion.criterion_id}>{criterion.statement} · {t(`evidence.${criterion.status}`)}</li>)}</ul></li>)}</ul>
            </article>
          ))}
          {progress.data && progress.data.success_criteria.length > 0 && <ul aria-label={t("successCriteria")}>{progress.data.success_criteria.map(renderOutcome)}</ul>}
        </div>
      )}
      {repairOpen && <ScheduleRepairForm projectId={projectId} queryScope={queryScope} tasks={eligible} allTasks={tasks} weeks={openWeeks} onChange={async () => {
        await onChange();
        if (progressOpen) await progress.refetch();
      }} />}
    </section>
  );
}

function ScheduleRepairForm({ projectId, queryScope, tasks, allTasks, weeks, onChange }: {
  projectId: string;
  queryScope: readonly string[];
  tasks: Task[];
  allTasks: Task[];
  weeks: ProjectWeek[];
  onChange: () => Promise<void>;
}) {
  const t = useTranslations("planning.live");
  const [taskId, setTaskId] = useState("");
  const [weekId, setWeekId] = useState("");
  const [due, setDue] = useState("");
  const [effort, setEffort] = useState("");
  const [review, setReview] = useState<ScheduleRepairPrepared | null>(null);
  const [pending, setPending] = useState(false);
  const [message, setMessage] = useState<"approved" | "rejected" | "stale" | "failed" | null>(null);
  const attempt = useRef<{ input: string; key: string } | null>(null);
  const decisionAttempt = useRef<{ action: string; key: string } | null>(null);
  const pendingReviews = useQuery({ queryKey: [...queryScope, "pending-schedule-repairs"], queryFn: () => listPendingScheduleRepairs(projectId) });
  const task = tasks.find((item) => item.id === taskId);

  function selectTask(id: string) {
    const next = tasks.find((item) => item.id === id);
    setTaskId(id);
    setWeekId(next?.project_week_id ?? "");
    setDue(next?.due_date ?? "");
    setEffort(next?.estimated_effort_hours?.toString() ?? "");
    attempt.current = null;
  }

  async function prepare(event: FormEvent) {
    event.preventDefault();
    if (!task?.project_week_id || !weekId || pending) return;
    const input = {
      scope: { task_ids: [task.id], week_ids: [...new Set([task.project_week_id, weekId])] },
      patch: [{
        task_id: task.id,
        ...(weekId !== task.project_week_id ? { project_week_id: weekId } : {}),
        ...((due || null) !== task.due_date ? { due_date: due || null } : {}),
        ...(effort && Number(effort) !== task.estimated_effort_hours ? { estimated_effort_hours: Number(effort) } : {}),
      }],
    };
    const encoded = JSON.stringify(input);
    if (attempt.current?.input !== encoded) attempt.current = { input: encoded, key: crypto.randomUUID() };
    setPending(true);
    setMessage(null);
    try {
      const { data } = await prepareScheduleRepair(projectId, input, attempt.current.key);
      setReview(data);
      decisionAttempt.current = null;
      void pendingReviews.refetch();
    } catch {
      setMessage("failed");
    } finally {
      setPending(false);
    }
  }

  async function decide(action: "APPROVE" | "REJECT") {
    if (!review?.approval_id || !review.proposal_version || pending) return;
    if (decisionAttempt.current?.action !== action) decisionAttempt.current = { action, key: crypto.randomUUID() };
    setPending(true);
    setMessage(null);
    try {
      await decideApproval(review.approval_id, action, review.proposal_version, null, decisionAttempt.current.key);
      setMessage(action === "APPROVE" ? "approved" : "rejected");
      setReview(null);
      selectTask("");
      void pendingReviews.refetch();
      await onChange();
    } catch (error) {
      const stale = error instanceof ApiError && ["PROPOSAL_STALE", "APPROVAL_STATE_CONFLICT", "RESOURCE_VERSION_MISMATCH"].includes(error.code);
      if (stale) {
        setReview(null);
        selectTask("");
        void pendingReviews.refetch();
        await onChange();
      }
      setMessage(stale ? "stale" : "failed");
    } finally {
      setPending(false);
    }
  }

  function weekName(id: string | null) {
    const week = weeks.find((item) => item.id === id);
    return week ? t("weekNumber", { number: week.week_number }) : t("unknown");
  }

  const changed = task && (weekId !== task.project_week_id || (due || null) !== task.due_date || (effort !== "" && Number(effort) !== task.estimated_effort_hours));
  return (
    <div className="space-y-4 rounded-xl border border-[var(--border)] p-4">
      {message && <p role={message === "failed" || message === "stale" ? "alert" : "status"}>{t(message)}</p>}
      {review ? (
        <section aria-label={t("review")} className="space-y-3">
          <h4 className="font-semibold">{t("review")}</h4>
          {review.review.write_set.tasks.map((item) => (
            <div key={item.task_id}>
              <p className="font-medium">{item.title}</p>
              {item.before.project_week_id !== item.after.project_week_id && <p>{weekName(item.before.project_week_id)} → {weekName(item.after.project_week_id)}</p>}
              {item.before.due_date !== item.after.due_date && <p>{t("due")} · {item.before.due_date ?? t("unknown")} → {item.after.due_date ?? t("unknown")}</p>}
              {item.before.estimated_effort_hours !== item.after.estimated_effort_hours && <p>{t("effort")} · {item.before.estimated_effort_hours ?? t("unknown")} → {item.after.estimated_effort_hours ?? t("unknown")}</p>}
            </div>
          ))}
          <p>{t("affected", { count: review.review.affected_task_ids.length })}</p>
          {review.review.affected_deliverables.length > 0 && <ul aria-label={t("affectedDeliverables")}>{review.review.affected_deliverables.map((item) => <li key={item.deliverable_id}>{item.title}</li>)}</ul>}
          {review.review.dependency_impact.length > 0 && <ul aria-label={t("dependencies")}>{review.review.dependency_impact.map((edge) => {
            const predecessor = allTasks.find((item) => item.id === edge.predecessor_id)?.title ?? t("unknown");
            const successor = allTasks.find((item) => item.id === edge.successor_id)?.title ?? t("unknown");
            return <li key={`${edge.predecessor_id}:${edge.successor_id}`}>{predecessor} → {successor} · {t(`taskStatus.${edge.predecessor_status}`)}{edge.due_date_gap_days !== null && ` · ${t("dueGap", { days: edge.due_date_gap_days })}`}</li>;
          })}</ul>}
          {review.review.findings.map((finding, index) => <p key={`${finding.code}-${index}`}>{t.has(`findings.${finding.code}`) ? t(`findings.${finding.code}`) : finding.code}</p>)}
          {review.approval_id ? (
            <div className="flex gap-3">
              <button className="secondary-button" type="button" disabled={pending} onClick={() => void decide("REJECT")}>{t("reject")}</button>
              <button className="primary-button" type="button" disabled={pending} onClick={() => void decide("APPROVE")}>{t("approve")}</button>
            </div>
          ) : <button className="secondary-button" type="button" onClick={() => { setReview(null); attempt.current = null; }}>{t("edit")}</button>}
        </section>
      ) : (
        <>
        {pendingReviews.data && pendingReviews.data.length > 0 && (
          <ul aria-label={t("pendingReviews")}>{pendingReviews.data.map((item) => (
            <li key={item.proposal_id}><button className="text-button" type="button" onClick={() => { setReview(item); setMessage(null); decisionAttempt.current = null; }}>{t("openPending", { tasks: item.review.write_set.tasks.map((task) => task.title).join(", ") })}</button></li>
          ))}</ul>
        )}
        {pendingReviews.isError && <p role="status">{t("failed")}</p>}
        {tasks.length > 0 && <form className="space-y-3" onSubmit={(event) => void prepare(event)}>
          <label className="block">{t("task")}<select className="form-input" value={taskId} onChange={(event) => selectTask(event.target.value)}><option value="">{t("chooseTask")}</option>{tasks.map((item) => <option key={item.id} value={item.id}>{item.title}</option>)}</select></label>
          {task && <div className="grid gap-3 sm:grid-cols-3">
            <label>{t("week")}<select className="form-input" value={weekId} onChange={(event) => setWeekId(event.target.value)}>{weeks.map((week) => <option key={week.id} value={week.id}>{weekName(week.id)}</option>)}</select></label>
            <label>{t("due")}<input className="form-input" type="date" value={due} onChange={(event) => setDue(event.target.value)} /></label>
            <label>{t("effort")}<input className="form-input" type="number" min={1} max={10000} value={effort} onChange={(event) => setEffort(event.target.value)} /></label>
          </div>}
          <button className="primary-button" type="submit" disabled={!changed || pending}>{t("prepare")}</button>
        </form>}
        </>
      )}
    </div>
  );
}
