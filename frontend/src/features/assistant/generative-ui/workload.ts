import type { WorkloadOption } from "../contracts";
import type { WorkloadLayout } from "../workload-layout";
import type { PanelData } from "./registry";

export function workload(layout: WorkloadLayout, loads: WorkloadOption["loads"], locale: string,
  t: (key: string, values?: Record<string, number>) => string, week: (n: number) => string) {
  const byWeek = layout.group_by === "week";
  const rows = [...loads].sort((a, b) => {
    const weeks = a.week - b.week;
    const names = a.member.localeCompare(b.member, locale);
    return byWeek ? weeks || names : names || weeks;
  });
  const excess = (key: "before" | "after") =>
    rows.reduce((sum, row) => sum + Math.max(0, row[key] - row.capacity), 0);
  const overloaded = (key: "before" | "after") =>
    new Set(rows.filter(row => row[key] > row.capacity).map(row => row.member)).size;
  const data: PanelData = {
    label: t("loads"),
    columns: layout.columns.map(c => t(c === "spare" ? "spareColumn" : c)),
    rows: rows.map(row => ({
      label: (byWeek ? [week(row.week), row.member] : [row.member, week(row.week)]).join(" · "),
      cells: layout.columns.map(c => ({
        text: (c === "spare" ? row.capacity - row.after : row[c]) + " h",
        tone: c === "after" && row.after > row.capacity ? "bad" : undefined,
      })),
    })),
    metrics: [
      [t("overMembers"), overloaded("before") + " → " + overloaded("after")],
      [t("excessHours"), excess("before") + " → " + excess("after") + " h"],
    ],
    bars: rows.map(row => {
      const { member, before, after, capacity } = row;
      const spare = capacity - after;
      const percent = capacity ? Math.min(100, 100 * after / capacity) : after ? 100 : 0;
      const beforePercent = capacity ? Math.min(100, 100 * before / capacity) : before ? 100 : 0;
      return {
        label: member + " · " + week(row.week),
        value: `${before} → ${after} / ${capacity} h`,
        tone: spare < 0 ? "bad" : spare === 0 ? "warn" : "good",
        percent,
        beforePercent,
        note: spare < 0 ? t("over", { hours: -spare }) : !capacity ? t("unavailable")
          : spare === 0 ? t("full") : t("spare", { hours: spare }),
      };
    }),
  };
  return { data, rows };
}
