"use client";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useLocale, useTranslations } from "next-intl";
import { useRef, useState } from "react";
import { admissionErrorMessage, isDefinitiveMutationRejection } from "@/shared/api/client";
import { SourceFacts, SourceLabel } from "./source";
import { currentRisk, refreshRisk, riskReviews, recordReview } from "./api";
import { confirmedWarningsSchema, type Review } from "./contracts";

import { RiskTime } from "./risk-time";
import styles from "./risk.module.css";

type Props = { taskId: string; organizationId: string; actorMembershipId: string };
export function RiskPanel(props: Props) {
  const locale = useLocale();
  const t = useTranslations("risk");
  const client = useQueryClient();
  const admissionText = useTranslations("common.error");
  const scope = ["work", props.organizationId, props.actorMembershipId, "risk", props.taskId];
  const query = useQuery({
    queryKey: scope,
    queryFn: () => currentRisk(props.taskId),
    refetchInterval: (q) => (q.state.data?.state === "PENDING" ? 2000 : 30000),
  });
  const result = query.data;
  const reviews = useQuery({
    queryKey: [...scope, "reviews", result?.id],
    queryFn: () => riskReviews(result!.id),
    enabled: Boolean(result && result.state !== "PENDING"),
  });
  const [reason, setReason] = useState("");
  const [disposition, setDisposition] = useState<Review["disposition"]>("NEEDS_FOLLOWUP");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const [uncertain, setUncertain] = useState(false);
  const pending = useRef<null | {
    key: string;
    action: "refresh" | "review";
    riskId?: string;
    body?: Pick<Review, "reason" | "disposition">;
  }>(null);
  const rejectedRefreshKey = useRef<string | null>(null);
  async function mutate(action: "refresh" | "review") {
    if (!pending.current)
      pending.current = {
        key: action === "refresh" ? (rejectedRefreshKey.current ?? crypto.randomUUID()) : crypto.randomUUID(),
        action,
        riskId: result?.id,
        body: { reason, disposition },
      };
    const request = pending.current;
    setBusy(true);
    setError(null);
    try {
      if (request.action === "refresh") {
        await refreshRisk(props.taskId, request.key);
        rejectedRefreshKey.current = null;
      } else await recordReview(request.riskId!, request.body!, request.key);
      pending.current = null;
      setReason("");
      await client.invalidateQueries({ queryKey: scope });
      await client.invalidateQueries({
        queryKey: ["work", props.organizationId, props.actorMembershipId, "notifications"],
      });
    } catch (failure) {
      setError(failure);
      if (request.action === "refresh" && admissionErrorMessage(failure, admissionText)) {
        rejectedRefreshKey.current = request.key;
        pending.current = null;
      } else if (isDefinitiveMutationRejection(failure)) pending.current = null;
    } finally {
      setBusy(false);
      setUncertain(Boolean(pending.current));
    }
  }
  const judgment = !query.isError && result?.state === "READY" ? result.judgment : null;
  const blocked = busy || uncertain;
  const task = result?.input_snapshot?.facts.find((f) => f.kind === "TASK")?.values;
  const due = typeof task?.due_date === "string" ? new Date(task.due_date) : null;
  const status = typeof task?.status === "string" ? task.status : null;
  return (
    <section className={styles.panel} aria-label={t("title")}>
      <header className={styles.row}>
        <h3>{t("title")}</h3>
        {query.isPending ? (
          <p role="status">{t("loading")}</p>
        ) : query.isError ? (
          <p role="alert">
            {t("error")}{" "}
            <button className={styles.link} onClick={() => void query.refetch()}>
              {t("reload")}
            </button>
          </p>
        ) : (
          <span className={styles.state} role="status">
            {t(result ? `state.${result.state}` : "state.NONE")}
          </span>
        )}
      </header>
      {judgment?.score != null && (
        <div className={styles.score} data-band={result?.band}>
          <div>
            <strong>{`${judgment.score} / 100`}</strong>
            {result?.band && <span>{t(`chat.bands.${result.band}`)}</span>}
          </div>
          <div className={styles.track} aria-hidden="true">
            <div style={{ width: `${Number(judgment.score)}%` }} />
          </div>
          <details>
            <summary>{t("priorityHint")}</summary>
            <p>{t("origin")}</p>
          </details>
        </div>
      )}
      {result && (
        <div className={styles.muted}>
          {t("evaluatedAt")} · <RiskTime value={result.evaluated_at} />
        </div>
      )}
      {judgment && task && (
        <dl className={styles.facts}>
          {due && Number.isFinite(due.getTime()) && (
            <div>
              <dt>{t("field.due_date")}</dt>
              <dd data-overdue={task.overdue === true}>
                {due.toLocaleDateString(locale, { timeZone: "UTC" })}
                {task.overdue === true && ` · ${t("field.overdue")}`}
              </dd>
            </div>
          )}
          {status && t.has(`chat.values.${status}`) && (
            <div>
              <dt>{t("field.status")}</dt>
              <dd>{t(`chat.values.${status}`)}</dd>
            </div>
          )}
          {typeof task.estimated_effort_hours === "number" && (
            <div>
              <dt>{t("field.estimated_effort_hours")}</dt>
              <dd>{task.estimated_effort_hours}</dd>
            </div>
          )}
        </dl>
      )}
      {result?.input_snapshot?.missing.length ? (
        <p className={styles.missing}>
          {t("missing")}: {result.input_snapshot.missing.map((kind) => t(`kind.${kind}`)).join(", ")}
        </p>
      ) : null}
      {judgment && (
        <div className={styles.analysis} key={result?.id}>
          {judgment.rationale.length > 240 ? (
            <details>
              <summary>{t("explanation")}</summary>
              <p>{judgment.rationale}</p>
            </details>
          ) : (
            <p>{judgment.rationale}</p>
          )}
          {judgment.observations.length > 0 && (
            <details open={judgment.observations.length === 1 && judgment.rationale.length <= 240}>
              <summary>
                {t("chat.reasons")} <span>{judgment.observations.length}</span>
              </summary>
              <ul>
                {judgment.observations.map((o, i) => (
                  <li key={i}>
                    {o.text}
                    {o.source_ids.map((id) => {
                      const source = result?.input_snapshot?.facts.find((f) => f.id === id);
                      return (
                        <details className={styles.source} key={id}>
                          <summary>
                            <SourceLabel source={source} />
                          </summary>
                          {source ? <SourceFacts source={source} /> : t("unknown")}
                          <details>
                            <summary>
                              <small>{id}</small>
                            </summary>
                            <pre>{JSON.stringify(source?.values, null, 2)}</pre>
                          </details>
                        </details>
                      );
                    })}
                  </li>
                ))}
              </ul>
            </details>
          )}
          {judgment.limitations.length > 0 && (
            <details>
              <summary>
                {t("chat.limitations")} <span>{judgment.limitations.length}</span>
              </summary>
              <ul>
                {judgment.limitations.map((text, i) => (
                  <li key={i}>{text}</li>
                ))}
              </ul>
            </details>
          )}
          {judgment.recommendations.length > 0 && (
            <section className={styles.advice}>
              <h4>{t("recommendations")}</h4>
              <ol>
                {judgment.recommendations.slice(0, 2).map((text, i) => (
                  <li key={i}>{text}</li>
                ))}
              </ol>
              {judgment.recommendations.length > 2 && (
                <details>
                  <summary>{t("moreActions", { count: judgment.recommendations.length - 2 })}</summary>
                  <ol start={3}>
                    {judgment.recommendations.slice(2).map((text, i) => (
                      <li key={i}>{text}</li>
                    ))}
                  </ol>
                </details>
              )}
              <p className={styles.muted}>{t("advisory")}</p>
            </section>
          )}
        </div>
      )}
      {result?.input_snapshot?.facts.some((f) => f.kind === "WARNING") && (
        <section aria-label={t("confirmedWarnings")}>
          <h4>{t("confirmedWarnings")}</h4>
          <p>{t("reportWarningScope")}</p>
          {result.input_snapshot.facts
            .filter((f) => f.kind === "WARNING")
            .map((fact) => {
              const parsed = confirmedWarningsSchema.safeParse(fact.values);
              return parsed.success ? (
                <article key={fact.id}>
                  <ul>
                    {parsed.data.warnings.map((warning) => (
                      <li key={warning.id}>
                        {t.has(`warningCode.${warning.code}`)
                          ? t(`warningCode.${warning.code}`)
                          : t("unknown")}
                      </li>
                    ))}
                  </ul>
                  <p>
                    {t("acknowledgedAt")}: <RiskTime value={parsed.data.acknowledged_at} />
                  </p>
                  <p>
                    {t("reportReference")}: {parsed.data.update_id ?? parsed.data.assessment_id}
                  </p>
                </article>
              ) : (
                <p key={fact.id}>{t("unknown")}</p>
              );
            })}
        </section>
      )}
      {result?.limitation && (
        <p>
          {t.has(`limitation.${result.limitation}`) ? t(`limitation.${result.limitation}`) : t("unknown")}
        </p>
      )}

      {Boolean(error) && <p role="alert">{admissionErrorMessage(error, admissionText) ?? t("error")}</p>}
      {uncertain && (
        <button className={styles.link} disabled={busy} onClick={() => void mutate(pending.current!.action)}>
          {t("retry")}
        </button>
      )}
      <button
        className={styles.button}
        type="button"
        disabled={blocked || result?.state === "PENDING"}
        onClick={() => void mutate("refresh")}
      >
        {t("refresh")}
      </button>
      {result && result.state !== "PENDING" && (
        <div className={styles.feedback}>
          <label>
            {t("disposition")}
            <select
              aria-label={t("disposition")}
              value={disposition}
              disabled={blocked}
              onChange={(e) => setDisposition(e.target.value as Review["disposition"])}
            >
              {(["NEEDS_FOLLOWUP", "ACCEPTED_EXPLANATION", "RESOLVED"] as const).map((value) => (
                <option key={value} value={value}>
                  {t(`dispositionValue.${value}`)}
                </option>
              ))}
            </select>
          </label>
          <label>
            {t("reason")}
            <textarea
              maxLength={2000}
              value={reason}
              disabled={blocked}
              onChange={(e) => setReason(e.target.value)}
            />
          </label>
          <button
            className="primary-button"
            type="button"
            disabled={blocked || !reason.trim()}
            onClick={() => void mutate("review")}
          >
            {t("recordReview")}
          </button>
          {reviews.isError && <p role="alert">{t("error")}</p>}
          <ul>
            {reviews.data?.map((review) => (
              <li key={review.id}>
                {t(`dispositionValue.${review.disposition}`)} · {review.reason} ·{" "}
                <RiskTime value={review.at} />
              </li>
            ))}
          </ul>
        </div>
      )}
    </section>
  );
}
