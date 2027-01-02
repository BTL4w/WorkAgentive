import type { TaskView } from "../task-layout";
import type { PanelData } from "./registry";

export function taskData({ layout, rows }: TaskView, locale: string, t: (key: string) => string) {
  const dates = new Intl.DateTimeFormat(locale, { dateStyle: "medium", timeZone: "UTC" });
  const counts = { TO_DO: 0, IN_PROGRESS: 0, DONE: 0 };
  const due = new Map<string, number>();
  for (const row of rows) {
    counts[row.status]++;
    if (row.due_date) due.set(row.due_date, (due.get(row.due_date) ?? 0) + 1);
  }
  const shares = Object.entries(counts).filter(([, count]) => count > 0)
    .map(([status, value]) => ({ label: t(status), value }));
  const points = Array.from(due, ([date, value]) => ({
    time: Date.parse(date), label: dates.format(Date.parse(date)), value,
  }));
  const data: PanelData = {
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
    bars: shares.map(({ label, value }) => ({
      label, value: String(value), percent: value * 100 / rows.length,
    })),
  };
  return { data, shares, points };
}
