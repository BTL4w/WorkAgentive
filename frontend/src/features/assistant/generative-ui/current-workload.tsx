import { currentBlocks, isChart } from "../workload-layout";
import { useWorkloadCharts, withFallback } from "./workload-charts";
import { useTranslations } from "next-intl";
import type { AssistantMessage } from "../contracts";
import { AssistantIcon } from "../assistant-icon";
import styles from "../blocks/workload-panel.module.css";
import { Panel, type PanelData } from "./registry";

type Snapshot = NonNullable<AssistantMessage["current_workload"]>;

export default function CurrentWorkloadPanel({ view, layout: requested }: {
  view: Snapshot;
  layout?: AssistantMessage["workload_layout"];
}) {
  const layout = requested?.root && requested.blocks.some(b => !currentBlocks.has(b)) ? undefined : requested;
  const t = useTranslations("assistant.currentWorkload");
  const load = useTranslations("assistant.teamComparison");
  const title = t("title", { week: view.week });
  const rows = view.rows.toSorted((a, b) => b.allocated - a.allocated);
  const charts = useWorkloadCharts(rows.map(r => ({
    label: r.member, hours: r.allocated, capacity: r.capacity, incomplete: r.unknown_efforts > 0,
  })), false);
  const blocks = layout?.blocks.filter(b => isChart(b) || b === "metrics" || b === "table" || b === "bars");
  // A single snapshot has no before/after pair. Show allocated hours once.
  const columns = [...new Set(layout?.columns.map(c =>
    c === "before" || c === "after" ? "allocated" : c))];
  const unknown = rows.some(r => r.unknown_efforts > 0);
  const total = rows.reduce((sum, r) => sum + r.allocated, 0);
  const overload = rows.reduce((sum, r) => sum + Math.max(0, r.allocated - (r.capacity ?? r.allocated)), 0);
  const hours = (n: number, partial = false) => partial ? t("atLeast", { hours: n }) : n + " h";
  const data: PanelData = {
    label: t("member"),
    barsTitle: blocks?.some((block, i) => block === "bars" &&
      (isChart(blocks[i - 1]) || isChart(blocks[i + 1]))) ? t("utilization") : undefined,
    columns: columns.map(c => t(c)),
    metrics: [
      [t("tasks"), String(view.project_tasks)],
      [t("allocated"), hours(total, unknown)],
      [t("overload"), unknown || rows.some(r => r.capacity === null) ? t("unknown") : hours(overload)],
    ],
    rows: rows.map(row => ({
      label: row.member,
      cells: columns.map(c => {
        if (c === "allocated") return { text: hours(row.allocated, row.unknown_efforts > 0) };
        if (row.capacity === null) return { text: t("unknown") };
        if (c === "capacity") return { text: hours(row.capacity) };
        if (row.unknown_efforts) return { text: t("unknown") };
        const spare = row.capacity - row.allocated;
        return { text: hours(spare), tone: spare < 0 ? "bad" : undefined };
      }),
    })),
    bars: rows.map(({ member, allocated, capacity, unknown_efforts }) => {
      const spare = capacity === null || unknown_efforts ? null : capacity - allocated;
      return {
        label: member,
        value: hours(allocated, unknown_efforts > 0) + " / " + (capacity === null ? "—" : hours(capacity)),
        percent: capacity === null ? null : capacity ? Math.min(100, 100 * allocated / capacity) : allocated ? 100 : 0,
        tone: spare === null || spare === 0 ? "warn" : spare < 0 ? "bad" : "good",
        note: spare === null ? t("unknown") : spare < 0 ? load("over", { hours: -spare })
          : capacity === 0 ? load("unavailable") : spare === 0 ? load("full") : load("spare", { hours: spare }),
      };
    }),
  };
  return <section className={styles.panel} aria-label={title}>
    <header className={styles.heading}><AssistantIcon name="evaluation" /><strong>{title}</strong></header>
    <div className={`${styles.body} ${styles.currentLoad}`}>
      <Panel root={layout?.root} data={data} slots={charts.slots} blocks={blocks?.length ? withFallback(blocks, charts) : ["metrics", "bars"]} />
      <p className={styles.note}>{t("scope")}</p>
    </div>
  </section>;
}
