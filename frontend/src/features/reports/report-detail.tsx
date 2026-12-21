import { useId } from "react";
import { useLocale, useTranslations } from "next-intl";
import type { ReportResult } from "./contracts";
import { ReviewOutcomes } from "../feedback/review-outcomes";
import { FeedbackForm } from "../feedback/feedback-form";
import { NarrativeView } from "./narrative-view";
import { PublicationHistory } from "./publication-history";
import { SourceList } from "./source-list";
import { MetricGrid } from "./metric-grid";
import styles from "./reports.module.css";

export function ReportDetail({
  data,
  readOnly = false,
  organizationId,
  actorMembershipId,
  onPublished,
  onStale,
}: {
  readOnly?: boolean;
  onPublished: (data: ReportResult) => void;
  onStale: () => void;
  data: ReportResult;
  organizationId: string;
  actorMembershipId: string;
}) {
  const t = useTranslations("reports");
  const locale = useLocale();
  const prefix = useId();
  const destinations = ["figures", "sourcesTitle", "narrativeTitle", "publications"] as const;
  const zone = data.snapshot.period.timezone;
  const format = (at: string) =>
    new Intl.DateTimeFormat(locale, { dateStyle: "medium", timeStyle: "short", timeZone: zone }).format(
      new Date(at),
    );
  return (
    <article className={styles.detail} aria-label={t("detail")}>
      <div className={styles.header}>
        <div>
          <h3 className={styles.title}>
            {t(data.report.kind === "WEEKLY" ? "weekly" : "daily")} · {data.snapshot.period.local_start}
          </h3>
          <p className={styles.description}>{t("captureExplanation")}</p>
        </div>
        <span className={styles.badge}>
          {t(data.selected_version.narrative ? "withNarrative" : "metricsOnly")}
        </span>
      </div>
      <div className={styles.meta}>
        <span>
          {t("captured", { at: format(data.snapshot.captured_at) })} · {zone}
        </span>
        <span>{t("version", { version: data.report.version })}</span>
        {data.snapshot.period.partial_period && <span>{t("partialPeriod")}</span>}
      </div>
      <p className={styles.description}>
        {t("periodBounds", { start: data.snapshot.period.local_start, end: data.snapshot.period.local_end })}
      </p>
      <p className={styles.description}>
        {t("observedThrough", { at: format(data.snapshot.period.observed_through) })}
      </p>
      <details className={styles.technical} open={readOnly}>
        <summary>{t("technical")}</summary>
        <p className={styles.description}>
          {t("utcBounds", { start: data.snapshot.period.start_utc, end: data.snapshot.period.end_utc })}
        </p>
        <p className={styles.sourceId}>{t("referencedVersion", { version: data.selected_version.id })}</p>
      </details>
      <nav className={styles.jump} aria-label={t("jump")}>
        {destinations.map((key) => (
          <button
            key={key}
            type="button"
            onClick={() => {
              const section = document.getElementById(prefix + key);
              section?.focus({ preventScroll: true });
              section?.scrollIntoView({ block: "start" });
            }}
          >
            {t(key)}
          </button>
        ))}
      </nav>
      <div tabIndex={-1} className={styles.destination} id={prefix + "figures"}>
        <MetricGrid snapshot={data.snapshot} />
      </div>
      <div tabIndex={-1} className={styles.destination} id={prefix + "sourcesTitle"}>
        <SourceList
          key={data.report.id}
          reportId={data.report.id}
          organizationId={organizationId}
          actorMembershipId={actorMembershipId}
        />
      </div>
      <div tabIndex={-1} className={styles.destination} id={prefix + "narrativeTitle"}>
        <NarrativeView
          readOnly={readOnly}
          key={`narrative:${data.report.id}:${data.report.version}`}
          data={data}
          onUpdated={onPublished}
          onStale={onStale}
        />
      </div>
      <div tabIndex={-1} className={styles.destination} id={prefix + "publications"}>
        <PublicationHistory
          readOnly={readOnly}
          key={`publication:${data.report.id}:${data.report.version}`}
          data={data}
          onPublished={onPublished}
          onStale={onStale}
        />
      </div>
      <ReviewOutcomes
        feedback={data.feedback ?? []}
        outcomes={data.feedback_outcomes ?? []}
        rates={data.review_rates ?? null}
      />
      {!readOnly && data.selected_version.narrative && (
        <FeedbackForm
          key={data.selected_version.id}
          reportId={data.report.id}
          versionId={data.selected_version.id}
        />
      )}
    </article>
  );
}
