"use client";

import { useRef, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useLocale, useTranslations } from "next-intl";
import { listReports, getReport, getReportDefaults } from "./api";
import { ReportDetail } from "./report-detail";
import { ReportForm } from "./report-form";
import styles from "./reports.module.css";

export function ReportPanel({
  projectId,
  organizationId,
  actorMembershipId,
  initialReportId,
  referenceVersionId,
}: {
  initialReportId?: string;
  referenceVersionId?: string;
  projectId: string;
  organizationId: string;
  actorMembershipId: string;
}) {
  const t = useTranslations("reports");
  const locale = useLocale();
  const client = useQueryClient();
  const history = useRef<HTMLDetailsElement>(null);
  const createButton = useRef<HTMLButtonElement>(null);
  const [creating, setCreating] = useState(false);
  const [selected, setSelected] = useState(initialReportId ?? "");
  const [reference, setReference] = useState(referenceVersionId);
  const [page, setPage] = useState(1);
  const scope = ["work", organizationId, actorMembershipId, "reports", projectId];
  const reports = useQuery({
    queryKey: [...scope, "list", page],
    queryFn: () => listReports(projectId, page),
    placeholderData: (previous, query) =>
      scope.every((key, index) => query?.queryKey[index] === key) ? previous : undefined,
  });
  const defaults = useQuery({
    queryKey: [...scope, "defaults"],
    queryFn: () => getReportDefaults(projectId),
    enabled: creating,
  });
  const id = selected || reports.data?.items[0]?.id;
  const detail = useQuery({
    queryKey: reference ? [...scope, "detail", id, reference] : [...scope, "detail", id],
    enabled: Boolean(id),
    queryFn: () => getReport(id!, reference),
    refetchInterval: (query) =>
      ["QUEUED", "RUNNING"].includes(query.state.data?.generation_state ?? "") ? 2000 : false,
  });
  return (
    <section className={styles.panel} aria-label={t("title")}>
      <div className={styles.header}>
        <div>
          <p className={styles.eyebrow}>{t("eyebrow")}</p>
          <h2 className={styles.title}>{t("title")}</h2>
          <p className={styles.description}>{t("description")}</p>
        </div>
        <button
          className="primary-button"
          type="button"
          ref={createButton}
          aria-expanded={creating}
          disabled={creating}
          onClick={() => setCreating(true)}
        >
          {t("create")}
        </button>
      </div>
      {creating &&
        (defaults.isError ? (
          <p className="error-message" role="alert">
            {t("error")}{" "}
            <button className="text-button" onClick={() => void defaults.refetch()}>
              {t("retry")}
            </button>{" "}
            <button className="text-button" onClick={() => setCreating(false)}>
              {t("cancel")}
            </button>
          </p>
        ) : defaults.data ? (
          <ReportForm
            projectId={projectId}
            defaults={defaults.data}
            onCancel={() => {
              setCreating(false);
              requestAnimationFrame(() => createButton.current?.focus());
            }}
            onCreated={(data) => {
              client.setQueryData([...scope, "detail", data.report.id], data);
              setPage(1);
              setSelected(data.report.id);
              setReference(undefined);
              setCreating(false);
              void client.invalidateQueries({ queryKey: [...scope, "list"] });
            }}
          />
        ) : (
          <p role="status">{t("loading")}</p>
        ))}
      {Boolean(reports.data?.items.length) && (
        <details className={styles.history} ref={history}>
          <summary>
            {t("history")} · {reports.data?.total}
          </summary>
          <div className={styles.historyList}>
            {reports.data?.items.map((report) => (
              <button
                className={styles.historyItem}
                key={report.id}
                type="button"
                aria-pressed={id === report.id}
                onClick={() => {
                  setSelected(report.id);
                  setReference(undefined);
                  if (history.current) {
                    history.current.open = false;
                    history.current.querySelector("summary")?.focus();
                  }
                }}
              >
                <span>
                  {t(report.kind === "WEEKLY" ? "weekly" : "daily")} ·{" "}
                  {new Intl.DateTimeFormat(locale, { dateStyle: "medium", timeStyle: "short" }).format(
                    new Date(report.created_at),
                  )}
                </span>
                <span>{t("version", { version: report.version })}</span>
              </button>
            ))}
          </div>
          {(reports.data?.total ?? 0) > (reports.data?.page_size ?? 20) && (
            <div className={styles.actions}>
              <button
                className="secondary-button"
                disabled={reports.isPlaceholderData || page === 1}
                onClick={() => setPage(page - 1)}
              >
                {t("previous")}
              </button>
              <button
                className="secondary-button"
                disabled={
                  reports.isPlaceholderData ||
                  page * (reports.data?.page_size ?? 20) >= (reports.data?.total ?? 0)
                }
                onClick={() => setPage(page + 1)}
              >
                {t("next")}
              </button>
            </div>
          )}
        </details>
      )}
      {reference && (
        <button className="secondary-button" onClick={() => setReference(undefined)}>
          {t("openCurrentDraft")}
        </button>
      )}
      {reports.isError || detail.isError ? (
        <p className="error-message" role="alert">
          {t("error")}{" "}
          <button
            className="text-button"
            type="button"
            onClick={() => {
              void reports.refetch();
              if (id) void detail.refetch();
            }}
          >
            {t("retry")}
          </button>
        </p>
      ) : detail.data ? (
        <ReportDetail
          readOnly={Boolean(reference)}
          data={detail.data}
          organizationId={organizationId}
          actorMembershipId={actorMembershipId}
          onPublished={(data) => {
            client.setQueryData([...scope, "detail", data.report.id], data);
            void client.invalidateQueries({ queryKey: [...scope, "list"] });
          }}
          onStale={() => {
            void detail.refetch();
          }}
        />
      ) : reports.isPending || (id && detail.isPending) ? (
        <p role="status">{t("loading")}</p>
      ) : (
        <p className={styles.empty}>{t("empty")}</p>
      )}
    </section>
  );
}
