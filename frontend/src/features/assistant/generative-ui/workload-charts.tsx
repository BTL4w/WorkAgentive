import { useTranslations } from "next-intl";
import { ShareChart } from "./share-chart";
import { TrendChart } from "./trend-chart";
import { SeriesChart } from "./series-chart";
import type { WorkloadLayout } from "../workload-layout";
import styles from "./charts.module.css";

type Row = {
  label: string;
  hours: number;
  capacity: number | null;
  incomplete?: boolean;
  before?: number;
  week?: number;
};

export function useWorkloadCharts(rows: Row[], simulation: boolean) {
  const t = useTranslations("assistant.charts");
  const w = useTranslations("assistant.weekMove");
  const missing = rows.some(r => r.incomplete);
  const unknownCapacity = rows.some(r => r.capacity === null);
  const shares = rows.map(r => ({ label: r.label, value: r.hours })).sort((a, b) => b.value - a.value);
  // Bound the color key while preserving every hour in the denominator.
  if (shares.length > 6) {
    const remaining = shares.splice(5);
    shares.push({ label: t("other", { count: remaining.length }), value: remaining.reduce((n, r) => n + r.value, 0) });
  }
  const byWeek = new Map<number, number>();
  for (const r of rows) {
    if (r.week !== undefined) byWeek.set(r.week, (byWeek.get(r.week) ?? 0) + r.hours);
  }
  const points = Array.from(byWeek, ([time, value]) => ({
    time, label: w("week", { week: time }), value,
  }));
  const unavailable = <figure className={styles.figure}><p>{t("missing")}</p></figure>;
  const share = (donut: boolean) => missing ? unavailable :
    <ShareChart title={t(simulation ? "afterShare" : "share")} rows={shares}
      unit=" h" donut={donut} unavailable={t("empty")} />;
  const trend = (filled: boolean) => !simulation
    ? <figure className={styles.figure}><p>{t("fewWeeks")}</p></figure>
    : <TrendChart title={t("weekly")} points={points}
    unit=" h" filled={filled} unavailable={t("fewWeeks")} />;
  const slots = {
    pie: share(false), donut: share(true),
    line: trend(false), area: trend(true),
    grouped: missing || (!simulation && unknownCapacity) ? unavailable :
      <SeriesChart title={t(simulation ? "comparePlan" : "compare")} unit=" h" stacked={false}
        series={simulation ? [t("before"), t("after")] : [t("allocated"), t("capacity")]}
        rows={rows.map(r => ({ label: r.label, values: simulation
          ? [r.before!, r.hours] : [r.hours, r.capacity!] }))} />,
    stacked: missing || unknownCapacity ? unavailable :
      <SeriesChart title={t(simulation ? "afterUse" : "use")} unit=" h" stacked
        series={[t("within"), t("spare"), t("excess")]}
        rows={rows.map(({ label, hours, capacity }) => ({
          label, values: [Math.min(hours, capacity!), Math.max(0, capacity! - hours), Math.max(0, hours - capacity!)],
        }))} />,
  };
  return { slots, missing, unknownCapacity, weeks: points.length, hasShare: !missing && shares.some(r => r.value > 0) };
}

export function withFallback(blocks: WorkloadLayout["blocks"], charts: ReturnType<typeof useWorkloadCharts>) {
  const insufficient = blocks.some(b => {
    if (b === "line" || b === "area") return charts.weeks < 2;
    if (b === "pie" || b === "donut") return !charts.hasShare;
    return (b === "grouped" || b === "stacked") && (charts.missing || charts.unknownCapacity);
  });
  return insufficient && !blocks.includes("bars") && !blocks.includes("table")
    ? [...blocks, "bars" as const] : blocks;
}
