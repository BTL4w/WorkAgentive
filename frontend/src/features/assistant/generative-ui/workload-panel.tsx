import { useWorkloadCharts, withFallback } from "./workload-charts";
import { useLocale, useTranslations } from "next-intl";
import type { ComponentProps } from "react";
import type { WorkloadBlocks } from "../blocks/workload-blocks";
import styles from "../blocks/workload-panel.module.css";
import { Panel } from "./registry";
import { workload } from "./workload";
import type { WorkloadLayout } from "../workload-layout";

export default function WorkloadPresentation({ layout, loads, comparison, recommendation, impactHeading }:
  ComponentProps<typeof WorkloadBlocks> & { layout: WorkloadLayout }) {
  const w = useTranslations("assistant.weekMove");
  const { data, rows } = workload(layout, loads, useLocale(), useTranslations("assistant.teamComparison"),
    week => w("week", { week }));
  const t = useTranslations("assistant.teamComparison");
  const charts = useWorkloadCharts(rows.map((row, i) => ({
    label: data.rows[i].label, hours: row.after, capacity: row.capacity, before: row.before, week: row.week,
  })), true);
  const weeks = [...new Set(rows.map(row => row.week))].sort((a, b) => a - b);
  const timeline = layout.blocks.includes("timeline") &&
    <ol className={styles.timeline} aria-label={t("timeline")}>
      {weeks.map(week => <li key={week}><strong>{w("week", { week })}</strong>
        {rows.filter(row => row.week === week).map(row =>
          <div key={row.member}>{row.member} · {row.before} → {row.after} h</div>)}
      </li>)}
    </ol>;
  return <>
    {!layout.blocks.includes("comparison") && comparison}
    <Panel root={layout?.root} data={data} blocks={withFallback(layout.blocks, charts)} slots={{ ...charts.slots, comparison, recommendation, timeline }}
      impactHeading={impactHeading} />
  </>;
}
