import { useEffect, useId, useState } from "react";
import { useLocale, useTranslations } from "next-intl";
import { AssistantIcon } from "../assistant-icon";
import type {
  AssistantMessage,
  RankingReason,
  ReviewActions,
  TeamComparison,
  WorkloadOption,
  WorkloadReview,
  WorkloadView,
} from "../contracts";
import type { WorkloadLayout } from "../workload-layout";
import { LoadBars, WorkloadBlocks } from "./workload-blocks";
import { SplitDetails, SplitParts } from "./split-details";
import styles from "./workload-panel.module.css";

type Plan = Pick<WorkloadOption, "changes" | "loads" | "splits" | "split_started"> &
  Partial<Pick<WorkloadOption, "method" | "overload_before" | "overload_after">>;

type MultiOptionSource = {
  options: Plan[];
  rankingReason?: RankingReason;
};

type Panel = {
  layout?: WorkloadLayout;
  week: number;
  mode: TeamComparison["priority"] | "strategies" | "combined" | "batch" | "split";
  limited: boolean;
  options: Plan[];
  rankingReason?: RankingReason;
  prepare?: (number: number) => void;
  busy: boolean;
  closed?: number;
};

export function multiOptionComparison(
  message: Pick<
    AssistantMessage,
    "workload_view" | "team_comparison" | "workload_review"
  > & Partial<Pick<AssistantMessage, "reassignment" | "week_move">>,
): MultiOptionSource | null {
  if (message.reassignment || message.week_move) return null;
  if (message.workload_review?.status === "PENDING" || message.workload_review?.status === "APPLIED") {
    return null;
  }
  const view = message.workload_view;
  if (view && view.kind !== "deadline" && view.options.length > 1) {
    return { options: view.options, rankingReason: view.ranking_reason };
  }
  const team = message.team_comparison;
  if (team && team.options.length > 1) {
    return {
      options: team.options.map(option => ({ ...option, splits: [], split_started: null })),
      rankingReason: team.ranking_reason,
    };
  }
  return null;
}

export function WorkloadComparisonLead({ source }: { source: MultiOptionSource }) {
  const t = useTranslations("assistant.teamComparison");
  const { options, rankingReason } = source;
  const preferred = options[0];
  const preferredLabel = preferred.method ? t(preferred.method) : t("number", { number: 1 });
  const before = preferred.overload_before;
  const after = preferred.overload_after;
  const allSameOverload =
    before !== undefined &&
    after !== undefined &&
    options.every(o => o.overload_before === before && o.overload_after === after);

  let overview = "";
  if (allSameOverload && before > 0 && after === 0) {
    overview = t("leadAllCleared", { count: options.length, hours: before });
  } else if (allSameOverload && before !== undefined && after !== undefined) {
    overview = t("leadSameRelief", { count: options.length, before, after });
  } else if (before !== undefined && before > 0) {
    overview = t("leadVariedRelief", { count: options.length, before });
  }

  let recommendation: string;
  if (!rankingReason) {
    recommendation = t("leadRecommendPlain", { option: preferredLabel });
  } else if (rankingReason === "FEWER_CHANGES" && preferred.changes.length > 0) {
    const bestCount = preferred.changes.length;
    const otherCounts = new Set(options.slice(1).map(o => o.changes.length));
    const other = otherCounts.size === 1 ? [...otherCounts][0] : null;
    recommendation =
      other !== null && other > bestCount
        ? t("leadRecommendFewerChangesSame", { option: preferredLabel, best: bestCount, other })
        : t("leadRecommendFewerChanges", { option: preferredLabel, best: bestCount });
  } else if (rankingReason === "LOWER_OVERLOAD" && before !== undefined && after !== undefined) {
    recommendation = t("leadRecommendReason", {
      option: preferredLabel,
      reason: t("leadReason_LOWER_OVERLOAD", { before, after }),
    });
  } else {
    recommendation = t("leadRecommendReason", {
      option: preferredLabel,
      reason: t(`leadReason_${rankingReason}`),
    });
  }

  return (
    <p className={styles.lead}>
      {overview ? `${overview} ${recommendation}` : recommendation}
    </p>
  );
}

export function WorkloadPanel({ message, actions, showLead = false }: {
  message: Pick<
    AssistantMessage,
    "workload_layout" | "workload_view" | "team_comparison" | "split_preview" | "workload_review"
  > & { id?: string };
  actions?: ReviewActions;
  showLead?: boolean;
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
  const showingSimulation = card?.status !== "PENDING" && card?.status !== "APPLIED";
  const leadSource = showLead && showingSimulation ? multiOptionComparison(message) : null;
  return <>
    {leadSource && <WorkloadComparisonLead source={leadSource} />}
    {card && <Review key={card.id} card={card} busy={busy}
      decide={actions ? action => void run(actions.decide(card.id, action)) : undefined} />}
    {showingSimulation &&
      <Simulation message={message} controls={{ prepare, busy, closed: card?.option, layout: message.workload_layout }} />}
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
      </> : <div className={styles.splitDetails}><SplitDetails plan={plan} /></div>}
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
  message: Pick<AssistantMessage, "workload_layout" | "workload_view" | "team_comparison" | "split_preview">;
  controls: Pick<Panel, "prepare" | "busy" | "closed" | "layout">;
}) {
  const { workload_view: view, team_comparison: team, split_preview: split } = message;
  if (view?.kind === "deadline") return <DeadlineNotice view={view} />;
  if (view) return <PlanExplorer {...controls} mode={view.kind} week={view.week}
    limited={view.search_limited} options={view.options} rankingReason={view.ranking_reason} />;
  if (team) return <PlanExplorer {...controls} mode={team.priority} week={team.week}
    limited={team.search_limited} rankingReason={team.ranking_reason} options={team.options.map(option => ({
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

function PlanExplorer({ layout, mode, week, limited, options, rankingReason, prepare, busy, closed }: Panel) {
  const t = useTranslations("assistant.teamComparison");
  const w = useTranslations("assistant.weekMove");
  const group = useId();
  const [selection, select] = useState(0);
  const index = options[selection] ? selection : 0;
  const active = options[index];
  const title = t("title", { week });
  const multi = options.length > 1;
  const label = (plan: Plan, i: number) =>
    plan.method ? t(plan.method) : t("number", { number: i + 1 });

  const allSameOverload =
    options[0].overload_before !== undefined &&
    options[0].overload_after !== undefined &&
    options.every(
      o => o.overload_before === options[0].overload_before && o.overload_after === options[0].overload_after,
    );

  const startedCounts = options.map(
    o => o.changes.filter(c => c.in_progress).length + Number(Boolean(o.split_started)),
  );
  const linkCounts = options.map(
    o =>
      o.changes.reduce((sum, c) => sum + c.open_links, 0) +
      o.splits.reduce(
        (sum, s) => sum + s.external_links + s.parts.reduce((n, p) => n + p.depends_on.length, 0),
        0,
      ),
  );
  const anyRisk = startedCounts.some(n => n > 0) || linkCounts.some(n => n > 0);

  // Tasks shared by every option; used only to surface factual differences between alternatives.
  const commonTasks = multi
    ? new Set(
      options[0].changes
        .map(c => c.task)
        .filter(name => options.every(o => o.changes.some(c => c.task === name))),
    )
    : new Set<string>();

  const targetOf = (c: Plan["changes"][number]) =>
    c.source_week !== c.target_week ? w("week", { week: c.target_week }) : c.target;

  const optionDifference = (option: Plan, i: number): string | null => {
    if (i === 0 && rankingReason) {
      return t(`reason_${rankingReason}`);
    }
    const uniqueTasks = option.changes
      .filter(c => !commonTasks.has(c.task))
      .toSorted((a, b) => b.hours - a.hours);
    if (uniqueTasks.length === 1) return uniqueTasks[0].task;
    if (uniqueTasks.length > 1) {
      return t("uniqueMore", { task: uniqueTasks[0].task, more: uniqueTasks.length - 1 });
    }
    if (
      option.splits.length > 0 &&
      options.some(o => !o.splits.length || o.splits[0]?.task !== option.splits[0].task)
    ) {
      return t("splitTask", { task: option.splits[0].task });
    }
    if (i > 0) {
      const movedDifferently = option.changes.find(c => {
        const baseline = options[0].changes.find(b => b.task === c.task);
        return baseline && targetOf(baseline) !== targetOf(c);
      });
      if (movedDifferently) return `→ ${targetOf(movedDifferently)}`;
    }
    return null;
  };

  const comparison = multi && (
    <div
      role="radiogroup"
      aria-label={t("compare")}
      className={styles.optionGrid}
      data-cols={options.length === 2 ? "2" : "3"}
    >
      {options.map((option, i) => {
        const selected = i === index;
        const preferred = i === 0;
        const started = startedCounts[i];
        const links = linkCounts[i];
        const hours = option.changes.length
          ? option.changes.reduce((sum, c) => sum + c.hours, 0)
          : option.splits.reduce((sum, s) => sum + s.remaining, 0);
        const scopeLabel = option.changes.length
          ? t("tasks", { count: option.changes.length })
          : t("parts", { count: option.splits[0]?.parts.length ?? 0 });
        const diff = optionDifference(option, i);

        return (
          <label
            key={i}
            className={styles.optionCard}
            data-selected={selected}
            data-preferred={preferred}
          >
            <input
              type="radio"
              className={styles.srRadio}
              name={group}
              checked={selected}
              aria-label={label(option, i)}
              onChange={() => select(i)}
            />
            <div className={styles.cardTop}>
              <span className={styles.cardLead}>
                <span className={styles.radioDot} aria-hidden="true" />
                <span className={styles.cardName}>{label(option, i)}</span>
              </span>
              {preferred ? (
                <span className={styles.preferredBadge}>
                  <span aria-hidden="true">★</span>
                  {t("preferred")}
                </span>
              ) : selected ? (
                <span className={styles.viewingBadge}>{t("viewing")}</span>
              ) : null}
            </div>

            {!allSameOverload && option.overload_after !== undefined ? (
              <div className={styles.cardMetrics}>
                <strong
                  className={styles.cardOverload}
                  data-tone={option.overload_after === 0 ? "good" : "bad"}
                >
                  {option.overload_after === 0
                    ? t("overloadCleared")
                    : t("overloadRemaining", { hours: option.overload_after })}
                </strong>
                <span className={styles.cardMeta}>
                  {scopeLabel} · {t("hoursLong", { hours })}
                </span>
              </div>
            ) : (
              <div className={styles.cardMetrics}>
                <strong className={styles.cardPrimary}>{scopeLabel}</strong>
                <span className={styles.cardMeta}>{t("hoursLong", { hours })}</span>
              </div>
            )}

            {anyRisk && (
              <div className={styles.cardRisks}>
                {started > 0 && <span data-tone="warn">{t("startedCount", { count: started })}</span>}
                {links > 0 && <span data-tone="warn">{t("linksCount", { count: links })}</span>}
                {started === 0 && links === 0 && <span data-tone="good">{t("noRisk")}</span>}
              </div>
            )}

            {diff && (
              <p
                className={styles.cardDiff}
                data-reason={preferred && Boolean(rankingReason)}
                title={diff}
              >
                {diff}
              </p>
            )}
          </label>
        );
      })}
    </div>
  );

  const preferred = options[0];
  const recommendation = multi && (
    <p className={styles.recommendation}>
      <span className={styles.recLead}>
        <span aria-hidden="true">★</span>
        <strong>{t("preferred")} · {label(preferred, 0)}</strong>
      </span>
      {rankingReason ? (
        <span className={styles.recDetail}>{t(`reason_${rankingReason}`)}</span>
      ) : !allSameOverload && preferred.overload_after !== undefined ? (
        <span className={styles.recDetail} data-tone={preferred.overload_after ? "warn" : "good"}>
          {t("overload")} · {preferred.overload_before} → {preferred.overload_after} h
        </span>
      ) : null}
    </p>
  );

  const headerOverload =
    !multi && active.overload_after !== undefined ? (
      <span className={styles.headerOutcome} data-tone={active.overload_after ? "warn" : "good"}>
        {t("overload")} · {active.overload_before} → {active.overload_after} h
      </span>
    ) : multi && allSameOverload ? (
      <span
        className={styles.headerOutcome}
        data-tone={options[0].overload_after ? "warn" : "good"}
      >
        {t("overload")} · {options[0].overload_before} → {options[0].overload_after} h
      </span>
    ) : multi && options[0].overload_before !== undefined ? (
      <span className={styles.headerOutcome}>
        {t("initialOverload", { hours: options[0].overload_before })}
      </span>
    ) : null;

  const impactHeading = (
    <div className={styles.impactHeader} aria-live="polite">
      <span>{multi ? `${t("memberImpact")} · ${label(active, index)}` : t("memberImpact")}</span>
      {multi && !allSameOverload && active.overload_after !== undefined && (
        <span data-tone={active.overload_after ? "warn" : "good"}>
          {t("overload")} · {active.overload_before} → {active.overload_after} h
        </span>
      )}
    </div>
  );

  return <section className={styles.panel} aria-label={title}>
    <header className={styles.heading}>
      <AssistantIcon name="evaluation" />
      <div className={styles.headingText}>
        <strong>{title}</strong>
        <span className={styles.modeTag}>{t(mode)}</span>
      </div>
      {headerOverload}
    </header>
    <div className={styles.body}>
      <WorkloadBlocks
        layout={layout}
        loads={active.loads}
        comparison={comparison}
        recommendation={recommendation}
        impactHeading={impactHeading}
      />
      <Changes key={index} changes={active.changes} />
      {active.splits.map(split => <details key={index + ":" + split.task} open={active.splits.length === 1}>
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
      <summary className={styles.changesSummary}>
        <span>{t(method)} · {t("tasks", { count: tasks.length })} · {tasks.reduce((sum, c) => sum + c.hours, 0)} h</span>
        {sharedRoute && <span className={styles.summaryRoute}>{route(first)}</span>}
      </summary>
      {!sameWeek && tasks.some(c => c.due && (!c.target_end || c.due < c.target_end)) && <p className={styles.facts} data-tone="warn">
        {t("verifyDay")}
      </p>}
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

export function SchedulePanel({ preview, onDraft, layout }: {
  layout?: WorkloadLayout;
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
          <WorkloadBlocks layout={layout} loads={loads} />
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
