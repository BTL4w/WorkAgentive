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
  const data = taskData(view, useLocale(), t);
  return <section className={styles.panel} aria-label={t("title")}>
    <header className={styles.heading}>
      <AssistantIcon name="tasks" />
      <strong>{t("title")}</strong>
      <span>{t("scope", { count: view.rows.length })}</span>
    </header>
    <div className={card.body}>
      <Panel blocks={view.layout.blocks} data={data} />
      {view.limited && <p className={card.note}>{t("limited")}</p>}
      <details className={card.sources}>
        <summary>{t("original")}</summary>
        {children}
      </details>
    </div>
  </section>;
}
