import { OpenRiskTask } from "../../risk/open-task";
import { SourceFacts, SourceLabel } from "../../risk/source";
import { useContext, useState, useId, useRef } from "react";
import { useTranslations } from "next-intl";
import type { AssistantBlock } from "../contracts";
import styles from "./risk-block.module.css";

type Block = Extract<AssistantBlock, { kind: "risk" }>;
export function RiskBlock({ block }: { block: Block }) {
  const t = useTranslations("risk.chat");
  const data = block.content;
  const recommendations = [...new Set([...data.recommendations, ...data.explanation.recommendations])];
  const limitations = [...new Set([...data.limitations, ...data.explanation.limitations])];
  const sourceNamespace = useId();
  const details = useRef<HTMLDetailsElement>(null);
  const risk = useTranslations("risk");
  const openTask = useContext(OpenRiskTask);
  const [opening, setOpening] = useState(false),
    [error, setError] = useState(false);
  const task = data.permitted_sources.find((source) => source.kind === "TASK")?.values;
  const title = task?.title;
  const capacity = data.permitted_sources.find((source) => source.kind === "CAPACITY");
  const reasons = data.explanation.observation_explanations.filter(
    (item) => !item.observation_ids.some((id) => id.startsWith("fact:")),
  );
  const score = data.state === "READY" ? data.score : null;
  async function open() {
    setOpening(true);
    setError(false);
    try {
      await openTask?.(data.task_id);
    } catch {
      setError(true);
    } finally {
      setOpening(false);
    }
  }
  return (
    <section className={styles.card} aria-label={t("title")}>
      <header className={styles.header}>
        <div>
          <p className={styles.eyebrow}>{t("title")}</p>
          <h3>{typeof title === "string" ? title : t("title")}</h3>
          <p className={styles.scope}>{t(data.scope === "OWN_WORK" ? "ownScope" : "managerScope")}</p>
        </div>
        <div className={styles.score} data-band={score !== null ? data.band : "UNKNOWN"}>
          <strong>{score ?? t("unknown")}</strong>
          {score !== null ? <span>/100</span> : null}
          <span className={styles.band}>
            {score !== null && data.band ? t(`bands.${data.band}`) : t(`states.${data.state}`)}
          </span>
        </div>
      </header>
      <p className={styles.caption}>
        {[
          typeof task?.status === "string" && t.has(`values.${task.status}`)
            ? t(`values.${task.status}`)
            : null,
          typeof task?.due_date === "string" ? t("fields.due_date") + " · " + task.due_date : null,
        ]
          .filter(Boolean)
          .join(" · ")}
      </p>
      {typeof task?.evaluation_date === "string" && (
        <p className={styles.caption}>
          {risk("evaluatedAt")} · {task.evaluation_date}
        </p>
      )}
      {score !== null && <p className={styles.caption}>{risk("origin")}</p>}
      {openTask && (
        <button className="secondary-button mt-3" disabled={opening} onClick={open}>
          {risk("openTask")}
        </button>
      )}
      {error && <p role="alert">{risk("error")}</p>}
      {data.fallback && (
        <p className={styles.notice}>{t(score === null ? "fallbackFacts" : "fallback")}</p>
      )}
      {capacity && (
        <div className={styles.section}>
          <h4>{t("sourceTypes.CAPACITY")}</h4>
          <SourceFacts source={capacity} />
        </div>
      )}
      {score !== null && data.rationale && (
        <div className={styles.section}>
          <h4>{t("storedRationale")}</h4>
          <p className={styles.rationale}>{data.rationale}</p>
        </div>
      )}
      {reasons.length > 0 ? (
        <div className={styles.section}>
          <h4>{t("reasons")}</h4>
          {reasons.map((item, index) => (
            <div className={styles.reason} key={index}>
              <p>{item.text}</p>
              <div className={styles.references}>
                {item.source_ids.map((id) => (
                  <a
                    key={id}
                    onClick={() => {
                      if (details.current) details.current.open = true;
                    }}
                    href={`#risk-source-${sourceNamespace}-${encodeURIComponent(id)}`}
                  >
                    <SourceLabel source={data.permitted_sources.find((source) => source.id === id)} />
                  </a>
                ))}
              </div>
            </div>
          ))}
        </div>
      ) : null}
      {recommendations.length > 0 ? (
        <div className={styles.actions}>
          <h4>{t("actions")}</h4>
          <ul>
            {recommendations.map((item, index) => (
              <li key={index}>{item}</li>
            ))}
          </ul>
          <p>{t("advisory")}</p>
        </div>
      ) : null}
      {limitations.length > 0 ? (
        <div className={styles.section}>
          <h4>{t("limitations")}</h4>
          <ul>
            {limitations.map((item, index) => (
              <li key={index}>{t.has(`limitationCodes.${item}`) ? t(`limitationCodes.${item}`) : item}</li>
            ))}
          </ul>
        </div>
      ) : null}
      {data.explanation.replan_requested ? <p className={styles.notice}>{t("replan")}</p> : null}
      <details data-risk-sources={data.task_id} className={styles.sources} ref={details}>
        <summary>
          {t("sources")} <span>{data.permitted_sources.length}</span>
        </summary>
        <dl>
          {data.permitted_sources.map((source) => (
            <div key={source.id} id={`risk-source-${sourceNamespace}-${encodeURIComponent(source.id)}`}>
              <dt>
                <SourceLabel source={source} />
              </dt>
              <dd>
                <SourceFacts source={source} />
                <small>{source.id}</small>
              </dd>
            </div>
          ))}
        </dl>
      </details>
    </section>
  );
}
