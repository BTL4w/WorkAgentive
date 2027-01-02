import { PanelBoundary } from "../generative-ui/boundary";
import { lazy, Fragment, type ReactNode } from "react";
import { useLocale, useTranslations } from "next-intl";
import type { WorkloadOption } from "../contracts";
import { isChart, type ChartKind, type WorkloadLayout } from "../workload-layout";
import styles from "./workload-panel.module.css";

type Plan = Pick<WorkloadOption, "loads">;

export function LoadBars({ loads }: Pick<Plan, "loads">) {
  const t = useTranslations("assistant.teamComparison");
  const w = useTranslations("assistant.weekMove");
  return <ul className={styles.loads} aria-label={t("loads")}>
    {loads.map(({ member, week, before, after, capacity }) => {
      const spare = capacity - after;
      const tone = spare < 0 ? "bad" : spare === 0 ? "warn" : "good";
      const percent = capacity ? Math.min(100, 100 * after / capacity) : after ? 100 : 0;
      const beforePercent = capacity ? Math.min(100, 100 * before / capacity) : before ? 100 : 0;
      return <li key={`${week}-${member}`}>
        <div><strong>{member}</strong> · {w("week", { week })}</div>
        <span>{before} → <b>{after}</b> / {capacity} h</span>
        <div className={styles.track} aria-hidden="true">
          {beforePercent > percent &&
            <div className={styles.trackGhost} style={{ width: `${beforePercent}%` }} />}
          {beforePercent < percent && beforePercent > 0 ? <>
            <div className={styles.trackBase} style={{ width: `${beforePercent}%` }} />
            <div data-tone={tone} className={styles.trackAdded}
              style={{ left: `${beforePercent}%`, width: `${percent - beforePercent}%` }} />
          </> : <div data-tone={tone} style={{ width: `${percent}%` }} />}
        </div>
        <small data-tone={tone}>{spare < 0 ? t("over", { hours: -spare })
          : capacity === 0 ? t("unavailable") : spare === 0 ? t("full") : t("spare", { hours: spare })}</small>
      </li>;
    })}
  </ul>;
}

type Slots = {
  comparison?: ReactNode;
  recommendation?: ReactNode;
  impactHeading?: ReactNode;
};

const Presentation = lazy(() => import("../generative-ui/workload-panel"));

export function WorkloadBlocks(props: Plan & Slots & { layout?: WorkloadLayout }) {
  const { layout, loads, comparison, recommendation } = props;
  const fallback = <LegacyBlocks {...props} />;
  if (process.env.NEXT_PUBLIC_GENERATIVE_UI_WORKLOAD !== "true" || !layout || !loads.length ||
      (layout.blocks.includes("recommendation") && !recommendation) ||
      (layout.blocks.includes("comparison") && !comparison)) return fallback;
  return <PanelBoundary fallback={fallback}>
    <Presentation {...props} layout={layout} />
  </PanelBoundary>;
}

function LegacyBlocks({ layout, loads, comparison, recommendation, impactHeading }: Plan & Slots & {
  layout?: WorkloadLayout;
}) {
  const t = useTranslations("assistant.teamComparison");
  const w = useTranslations("assistant.weekMove");
  const locale = useLocale();
  if (!layout || layout.blocks.some(isChart) || (layout.blocks.includes("recommendation") && !recommendation) ||
      (layout.blocks.includes("comparison") && !comparison)) {
    return <>{comparison}{impactHeading}<LoadBars loads={loads} /></>;
  }
  const byWeek = layout.group_by === "week";
  const rows = [...loads].sort((a, b) => {
    const weeks = a.week - b.week;
    const names = a.member.localeCompare(b.member, locale);
    return byWeek ? weeks || names : names || weeks;
  });
  const weeks = [...new Set(rows.map(row => row.week))].sort((a, b) => a - b);
  const excess = (key: "before" | "after") =>
    rows.reduce((sum, row) => sum + Math.max(0, row[key] - row.capacity), 0);
  const overloaded = (key: "before" | "after") =>
    new Set(rows.filter(row => row[key] > row.capacity).map(row => row.member)).size;
  const registry: Record<Exclude<WorkloadLayout["blocks"][number], ChartKind>, () => ReactNode> = {
    comparison: () => comparison,
    recommendation: () => recommendation,
    bars: () => <LoadBars loads={rows} />,
    metrics: () => <dl className={styles.metrics}>
      <div><dt>{t("overMembers")}</dt><dd>{overloaded("before")} → {overloaded("after")}</dd></div>
      <div><dt>{t("excessHours")}</dt><dd>{excess("before")} → {excess("after")} h</dd></div>
    </dl>,
    table: () => <div className={styles.scroller}>
      <table className={styles.hours} aria-label={t("loads")}>
        <thead><tr><th scope="col">{t("loads")}</th>
          {layout.columns.map(c => <th key={c} scope="col">{t(c === "spare" ? "spareColumn" : c)}</th>)}
        </tr></thead>
        <tbody>{rows.map(row => {
          const week = w("week", { week: row.week });
          return <tr key={row.week + ":" + row.member}>
            <th scope="row">{byWeek ? week + " · " + row.member : row.member + " · " + week}</th>
            {layout.columns.map(c => <td key={c} data-tone={c === "after" && row.after > row.capacity ? "bad" : undefined}>
              {c === "spare" ? row.capacity - row.after : row[c]} h
            </td>)}
          </tr>;
        })}</tbody>
      </table>
    </div>,
    timeline: () => <ol className={styles.timeline} aria-label={t("timeline")}>
      {weeks.map(week => <li key={week}><strong>{w("week", { week })}</strong>
        {rows.filter(row => row.week === week).map(row =>
          <div key={row.member}>{row.member} · {row.before} → {row.after} h</div>)}
      </li>)}
    </ol>,
  };
  const firstImpact = layout.blocks.findIndex(b => b !== "comparison" && b !== "recommendation");
  return <>
    {!layout.blocks.includes("comparison") && comparison}
    {layout.blocks.map((block, i) => <Fragment key={block}>
      {i === firstImpact && impactHeading}
      {!isChart(block) && registry[block]()}
    </Fragment>)}
  </>;
}
