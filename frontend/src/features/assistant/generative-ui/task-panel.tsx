import { ShareChart } from "./share-chart";
import { TrendChart } from "./trend-chart";
import type { ReactNode } from "react";
import { useLocale, useTranslations } from "next-intl";
import { AssistantIcon } from "../assistant-icon";
import styles from "../blocks/workload-panel.module.css";
import type { TaskView } from "../task-layout";
import { Panel } from "./registry";
import { taskData } from "./tasks";
import card from "./tasks.module.css";

export default function TaskPanel({ view, children }: { view: TaskView; children: ReactNode }) {
  const t = useTranslations("assistant.taskView");
  const locale = useLocale();
  const { data, shares, points } = taskData(view, locale, t);
  const chart = useTranslations("assistant.charts");
  const share = (donut: boolean) => <ShareChart title={chart("status")} rows={shares}
    donut={donut} unavailable={chart("empty")} />;
  const trend = (filled: boolean) => <TrendChart title={chart("due")} points={points}
    filled={filled} unavailable={chart("fewDates")} />;
  return <section className={styles.panel} aria-label={t("title")}>
    <header className={styles.heading}>
      <AssistantIcon name="tasks" />
      <strong>{t("title")}</strong>
      <span>{t("scope", { count: view.rows.length })}</span>
    </header>
    <div className={card.body}>
      <Panel root={view.layout.root} blocks={view.layout.blocks} data={data} slots={{
        pie: share(false), donut: share(true), line: trend(false), area: trend(true),
      }} />
      {view.limited && <p className={card.note}>{t("limited")}</p>}
      <details className={card.sources}>
        <summary>{t("original")}</summary>
        {children}
      </details>
    </div>
  </section>;
}
