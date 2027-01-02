import type { TaskView } from "../task-layout";
import type { PanelData } from "./registry";

export function taskData({ layout, rows }: TaskView, locale: string, t: (key: string) => string): PanelData {
  const dates = new Intl.DateTimeFormat(locale, { dateStyle: "medium", timeZone: "UTC" });
  const counts = { TO_DO: 0, IN_PROGRESS: 0, DONE: 0 };
  for (const row of rows) counts[row.status]++;
  return {
    label: t("task"),
    columns: layout.columns.map(column => t(column)),
    rows: rows.map(row => ({
      label: row.title,
      cells: layout.columns.map(column => ({
        status: column === "status" ? row.status : undefined,
        text: column === "status" ? t(row.status) : row.due_date
          ? dates.format(new Date(row.due_date + "T00:00:00Z")) : t("noDue"),
      })),
    })),
    metrics: [
      [t("total"), String(rows.length)],
      [t("missing"), String(rows.filter(row => !row.due_date).length)],
    ],
    bars: Object.entries(counts).filter(([, count]) => count > 0).map(([status, count]) => ({
      label: t(status), value: String(count), percent: count * 100 / rows.length,
    })),
  };
}
