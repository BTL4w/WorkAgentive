import { useEffect, useId, useState } from "react";
import { useLocale, useTranslations } from "next-intl";
import { AssistantIcon } from "../assistant-icon";
import type { AssistantMessage, ReviewActions, WorkloadReview, TeamComparison, WorkloadOption, WorkloadView } from "../contracts";
import { SplitDetails, SplitParts } from "./split-details";
import styles from "./workload-panel.module.css";

type Plan = Pick<WorkloadOption, "changes" | "loads" | "splits" | "split_started"> &
  Partial<Pick<WorkloadOption, "method" | "overload_before" | "overload_after">>;
type Panel = {
  week: number;
  mode: TeamComparison["priority"] | "strategies" | "combined" | "batch" | "split";
  limited: boolean;
  options: Plan[];
  prepare?: (number: number) => void;
  busy: boolean;
  closed?: number;
};

export function WorkloadPanel({ message, actions }: {
  message: Pick<AssistantMessage, "workload_view" | "team_comparison" | "split_preview" | "workload_review"> & { id?: string };
  actions?: ReviewActions;
}) {
  const t = useTranslations("assistant.teamComparison");
  const [receipt, setReceipt] = useState<WorkloadReview>();
  const [busy, setBusy] = useState(false);
  const [failed, setFailed] = useState(false);
  const saved = message.workload_review;
  const card = saved && saved.id === receipt?.id && saved.status !== "PENDING" ? saved : receipt ?? saved;
  async function run(request: Promise<WorkloadReview>) {
    setBusy(true);
    setFailed(false);
    try {
      setReceipt(await request);
    } catch {
      setFailed(true);
    } finally {
      setBusy(false);
    }
  }
  const id = message.id;
  const prepare = actions && id ? (number: number) => void run(actions.prepare(id, number)) : undefined;
  return <>
    {card && <Review key={card.id} card={card} busy={busy}
      decide={actions ? action => void run(actions.decide(card.id, action)) : undefined} />}
    {card?.status !== "PENDING" && card?.status !== "APPLIED" &&
      <Simulation message={message} controls={{ prepare, busy, closed: card?.option }} />}
    {failed && <p role="alert">{t("unavailableReview")}</p>}
  </>;
}

function Review({ card, busy, decide }: {
  card: WorkloadReview;
  busy: boolean;
  decide?: (action: Parameters<ReviewActions["decide"]>[1]) => void;
}) {
  const t = useTranslations("assistant.teamComparison");
  const w = useTranslations("assistant.weekMove");
  const b = useTranslations("assistant.teamBalance");
  const locale = useLocale();
  const [expired, setExpired] = useState(false);
  useEffect(() => {
    if (card.status !== "PENDING") return;
    const timer = setTimeout(() => setExpired(true), Math.max(0, Date.parse(card.expires_at) - Date.now()));
    return () => clearTimeout(timer);
  }, [card.status, card.expires_at]);
  const status = expired && card.status === "PENDING" ? "EXPIRED" : card.status;
  const { plan, week } = card;
  const title = t("review", { number: card.option });
  return <section className={styles.panel} aria-label={title} aria-busy={busy}>
    <header className={styles.heading}>
      <AssistantIcon name="tasks" />
      <div><strong>{title}</strong><p>{card.project} · {w("week", { week })}</p></div>
      <span role="status" data-status={status}>{status === "APPLIED" ? t("applied") : w(status)}</span>
    </header>
    <div className={styles.body}>
      {"method" in plan ? <>
        <div className={styles.summary}>
          <strong>{t("loads")}</strong>
          <span data-tone={plan.overload_after ? "warn" : "good"}>
            {t("overload")} · {plan.overload_before} → {plan.overload_after} h
          </span>
        </div>
        <LoadBars loads={plan.loads} />
        <Changes changes={plan.changes} open />
        {plan.splits.map(split => <div key={split.task} className={styles.split}>
          {plan.split_started && <p>{t("started")}</p>}
          <SplitParts plan={{ ...split, week }} review />
        </div>)}
      </> : <SplitDetails plan={plan} />}
    </div>
    {status === "PENDING" && decide && <footer className={styles.actions}>
      <p>{b("expires", { time: new Date(card.expires_at).toLocaleString(locale, { dateStyle: "short", timeStyle: "short" }) })}</p>
      <button className={styles.reject} type="button" disabled={busy} onClick={() => decide("REJECT")}>{w("reject")}</button>
      <button type="button" disabled={busy} onClick={() => decide("REVISE")}>{w("revise")}</button>
      <button className={styles.primary} type="button" disabled={busy} onClick={() => decide("APPROVE")}>{b("approve")}</button>
    </footer>}
  </section>;
}

function Simulation({ message, controls }: {
  message: Pick<AssistantMessage, "workload_view" | "team_comparison" | "split_preview">;
  controls: Pick<Panel, "prepare" | "busy" | "closed">;
}) {
  const { workload_view: view, team_comparison: team, split_preview: split } = message;
  if (view?.kind === "deadline") return <DeadlineNotice view={view} />;
  if (view) return <PlanExplorer {...controls} mode={view.kind} week={view.week}
    limited={view.search_limited} options={view.options} />;
  if (team) return <PlanExplorer {...controls} mode={team.priority} week={team.week}
    limited={team.search_limited} options={team.options.map(option => ({
      ...option, splits: [], split_started: null,
    }))} />;
  if (split) return <PlanExplorer {...controls} mode="split" week={split.week} limited={false} options={[{
    splits: [split], changes: [], split_started: null,
    loads: split.loads.map(row => ({ ...row, week: split.week })),
  }]} />;
  return null;
}

function DeadlineNotice({ view }: { view: Extract<WorkloadView, { kind: "deadline" }> }) {
  const t = useTranslations("assistant.teamComparison");
  const format = new Intl.DateTimeFormat(useLocale(), { dateStyle: "medium", timeZone: "UTC" });
  return <section className={styles.panel} aria-label={t("blocked")}>
    <header className={styles.warning}><AssistantIcon name="warning" />{t("blocked")}</header>
    <div className={styles.dates}>
      <div>{t("latest", { week: view.week })}<time dateTime={view.latest_due}>
        {format.format(new Date(view.latest_due))}</time></div>
      <span aria-hidden="true">→</span>
      <div>{t("starts", { week: view.target_week })}<time dateTime={view.target_start}>
        {format.format(new Date(view.target_start))}</time></div>
    </div>
    <p className={styles.note}>{t("conflict", { count: view.task_count, week: view.target_week })}</p>
  </section>;
}

function PlanExplorer({ mode, week, limited, options, prepare, busy, closed }: Panel) {
  const t = useTranslations("assistant.teamComparison");
  const group = useId();
  const [selection, select] = useState(0);
  const index = options[selection] ? selection : 0;
  const active = options[index];
  const title = t("title", { week });
  const label = (plan: Plan, i: number) =>
    plan.method ? t(plan.method) : t("number", { number: i + 1 });
  return <section className={styles.panel} aria-label={title}>
    <header className={styles.heading}>
      <AssistantIcon name="evaluation" /><strong>{title}</strong>
      <span>{t(mode)}</span>
    </header>
    {options.length > 1 && <table className={styles.table} aria-label={t("compare")}>
      <thead><tr>
        <th scope="col">{t("option")}</th><th scope="col">{t("overload")}</th>
        <th scope="col">{t("started")}</th><th scope="col">{t("links")}</th>
      </tr></thead>
      <tbody>{options.map((option, i) => {
        const { changes, splits } = option;
        const started = changes.filter(c => c.in_progress).length + Number(option.split_started);
        const links = changes.reduce((sum, c) => sum + c.open_links, 0) +
          splits.reduce((sum, s) => sum + s.external_links +
            s.parts.reduce((n, p) => n + p.depends_on.length, 0), 0);
        return <tr key={i} data-selected={i === index}>
          <th scope="row">
            <label>
              <input type="radio" name={group} checked={i === index}
                aria-label={label(option, i)} onChange={() => select(i)} />
              <span>{option.method ? label(option, i) : `#${i + 1}`}
                {i === 0 && <small>{t("preferred")}</small>}
                <span className={styles.count}>{changes.length
                  ? <>{t("tasks", { count: changes.length })} · {changes.reduce((sum, c) => sum + c.hours, 0)} h</>
                  : t("parts", { count: splits[0].parts.length })}</span>
              </span>
            </label>
          </th>
          <td>{option.overload_before} → {option.overload_after} h</td>
          <td>{started}</td><td>{links}</td>
        </tr>;
      })}</tbody>
    </table>}
    <div key={index} className={styles.body}>
      <div className={styles.summary} aria-live="polite">
        <strong>{options.length > 1 || mode === "strategies" ? label(active, index) : t("loads")}</strong>
        {active.overload_after !== undefined && <span data-tone={active.overload_after ? "warn" : "good"}>
          {t("overload")} · {active.overload_before} → {active.overload_after} h
        </span>}
      </div>
      <LoadBars loads={active.loads} />
      <Changes changes={active.changes} />
      {active.splits.map(split => <details key={split.task} open={active.splits.length === 1}>
        <summary>{t("split")} · {split.task} · {t("parts", { count: split.parts.length })}</summary>
        <div className={styles.split}>
          {active.split_started && <p>{t("started")}</p>}
          <SplitParts plan={{ ...split, week }} />
        </div>
      </details>)}
    </div>
    {(limited || (prepare && closed !== index + 1)) && <footer className={styles.actions}>
      {limited && <p>{t("limited")}</p>}
      {prepare && closed !== index + 1 && <button className={styles.primary} type="button"
        disabled={busy} onClick={() => prepare(index + 1)}>{t("prepare", { number: index + 1 })}</button>}
    </footer>}
  </section>;
}

function LoadBars({ loads }: Pick<Plan, "loads">) {
  const t = useTranslations("assistant.teamComparison");
  const w = useTranslations("assistant.weekMove");
  return <ul className={styles.loads} aria-label={t("loads")}>
    {loads.map(({ member, week, before, after, capacity }) => {
      const spare = capacity - after;
      const tone = spare < 0 ? "bad" : spare === 0 ? "warn" : "good";
      return <li key={`${week}-${member}`}>
        <div><strong>{member}</strong> · {w("week", { week })}</div>
        <span>{before} → <b>{after}</b> / {capacity} h</span>
        <div className={styles.track} aria-hidden="true">
          <div data-tone={tone} style={{ width: `${capacity ? Math.min(100, 100 * after / capacity) : after ? 100 : 0}%` }} />
        </div>
        <small data-tone={tone}>{spare < 0 ? t("over", { hours: -spare })
          : capacity === 0 ? t("unavailable") : spare === 0 ? t("full") : t("spare", { hours: spare })}</small>
      </li>;
    })}
  </ul>;
}

function Changes({ changes, open }: Pick<Plan, "changes"> & { open?: boolean }) {
  const t = useTranslations("assistant.teamComparison");
  const w = useTranslations("assistant.weekMove");
  const format = new Intl.DateTimeFormat(useLocale(), { dateStyle: "medium", timeZone: "UTC" });
  return <>{(["transfers", "schedule"] as const).map(method => {
    const sameWeek = method === "transfers";
    const tasks = changes.filter(c => (c.source_week === c.target_week) === sameWeek);
    if (!tasks.length) return null;
    const route = (c: typeof tasks[number]) => sameWeek ? `${c.source} → ${c.target}` :
      `${c.source} · ${w("week", { week: c.source_week })} → ${w("week", { week: c.target_week })}`;
    const facts = (c: typeof tasks[number]) => [
      c.due ? w("due", { date: format.format(new Date(c.due)) }) : w("unknown"),
      ...c.skills, c.open_links ? `${t("links")} · ${c.open_links}` : null,
    ].filter(Boolean).join(" · ");
    const first = tasks[0];
    const sharedRoute = tasks.every(c => c.source === first.source && c.target === first.target &&
      c.source_week === first.source_week && c.target_week === first.target_week);
    const sharedFacts = tasks.every(c => c.due === first.due && c.open_links === first.open_links &&
      c.skills.length === first.skills.length && c.skills.every((skill, i) => skill === first.skills[i]));
    return <details key={method} open={open}>
      <summary>{t(method)} · {t("tasks", { count: tasks.length })} · {tasks.reduce((sum, c) => sum + c.hours, 0)} h</summary>
      {!sameWeek && tasks.some(c => c.due && (!c.target_end || c.due < c.target_end)) && <p className={styles.facts} data-tone="warn">
        {t("verifyDay")}
      </p>}
      {sharedRoute && <div className={styles.route}><AssistantIcon name={sameWeek ? "assign" : "evaluation"} />{route(first)}</div>}
      {sharedFacts && <p className={styles.facts}>{facts(first)}</p>}
      <ol className={styles.changes}>{tasks.map(c => <li key={c.task}>
        <strong>{c.task}</strong><b>{c.hours} h</b>
        {!sharedRoute && <div>{route(c)}</div>}
        {!sharedFacts && <div>{facts(c)}</div>}
        {c.in_progress && <span data-tone="warn">{t("started")}</span>}
      </li>)}</ol>
    </details>;
  })}</>;
}

const deadlineLabels = {
  UNKNOWN: "deadlineUnknown", WITHIN_WEEK: "deadlineWithin", CLEAR: "deadlineClear",
  LATE: "deadlineLate", AFTER_WEEK: "deadlineAfter",
} as const;

export function SchedulePanel({ preview, onDraft }: {
  preview: NonNullable<AssistantMessage["schedule_preview"]>;
  onDraft?: (text: string) => void;
}) {
  const t = useTranslations("assistant.teamComparison");
  const locale = useLocale();
  const format = new Intl.DateTimeFormat(locale, { dateStyle: "medium", timeZone: "UTC" });
  return <section className={styles.panel} aria-label={t("moveTitle")}>
    <header className={styles.heading}><AssistantIcon name="evaluation" /><strong>{t("moveTitle")}</strong></header>
    <div className={styles.body}>
      {preview.trials.map(({ loads, tasks, review_week: week }, index) => {
        const excess = (key: "before" | "after") =>
          loads.reduce((sum, l) => sum + Math.max(0, l[key] - l.capacity), 0);
        const source = loads.find(l => l.before > l.after)?.week;
        return <details key={index} open={index === 0}>
          <summary>{tasks.map(task => task.title).join(" + ")} · {t("overload")} {excess("before")} → {excess("after")} h</summary>
          <LoadBars loads={loads} />
          {tasks.map(({ title, check }, i) => {
            const risk = check.blocks || check.blocked_by || check.uncertain_links;
            return <p key={i} className={styles.facts} data-tone={risk || check.deadline !== "CLEAR" ? "warn" : "good"}>
              {tasks.length > 1 && <strong>{title} · </strong>}
              {check.due && <time dateTime={check.due}>{format.format(new Date(check.due))} · </time>}
              {t(deadlineLabels[check.deadline])} · {t(risk ? "linksRisk" : "linksClear")}
            </p>;
          })}
          {onDraft && week && source && tasks.length === 1 && <footer className={styles.actions}>
            <button type="button" className={styles.primary}
              onClick={() => onDraft(t("moveRequest", { task: tasks[0].title, source, week }))}>
              {t("moveDraft")}
            </button>
          </footer>}
        </details>;
      })}
    </div>
    {preview.limited && <p className={styles.note}>{t("limited")}</p>}
  </section>;
}
