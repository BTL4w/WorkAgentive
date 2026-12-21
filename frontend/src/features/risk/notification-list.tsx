"use client";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useTranslations } from "next-intl";
import { useRef, useState } from "react";
import { isDefinitiveMutationRejection } from "@/shared/api/client";
import { notifications, markRead } from "./api";
import { getTask } from "@/features/work/api";
import { RiskTime } from "./risk-time";
import styles from "./risk.module.css";

type Notice = Awaited<ReturnType<typeof notifications>>[number];
const pageSize = 4;

function TaskTitle({ taskId, scope }: { taskId: string; scope: string[] }) {
  const t = useTranslations("risk");
  const task = useQuery({
    queryKey: [...scope, "task", taskId],
    queryFn: () => getTask(taskId),
    retry: false,
    staleTime: 30000,
  });
  return <strong>{task.isError ? t("taskUnavailable") : (task.data?.title ?? t("loadingTask"))}</strong>;
}

export function NotificationList(props: {
  organizationId: string;
  actorMembershipId: string;
  onOpenTask?: (id: string) => void | Promise<void>;
}) {
  const t = useTranslations("risk");
  const client = useQueryClient();
  const scope = ["work", props.organizationId, props.actorMembershipId, "notifications"];
  const [page, setPage] = useState(0);
  const [unread, setUnread] = useState(false);
  const panel = useRef<HTMLDetailsElement>(null);
  const [open, setOpen] = useState(false);
  const query = useQuery({ queryKey: scope, queryFn: notifications, enabled: open, refetchInterval: 30000 });
  const pending = useRef<null | { id: string; key: string }>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(false);
  const [uncertain, setUncertain] = useState(false);
  async function read(id: string) {
    if (!pending.current) pending.current = { id, key: crypto.randomUUID() };
    setBusy(true);
    setError(false);
    try {
      await markRead(pending.current.id, pending.current.key);
      pending.current = null;
      await client.invalidateQueries({ queryKey: scope, exact: true });
    } catch (failure) {
      setError(true);
      if (isDefinitiveMutationRejection(failure)) pending.current = null;
    } finally {
      setBusy(false);
      setUncertain(Boolean(pending.current));
    }
  }
  const items = query.data ?? [];
  const unreadItems = items.filter((n) => !n.read);
  const grouped = new Map<string, Notice[]>();
  for (const n of unread ? unreadItems : items) {
    const key = n.task_id + ":" + n.kind;
    const group = grouped.get(key);
    if (group) group.push(n);
    else grouped.set(key, [n]);
  }
  const groups = Array.from(grouped.values());
  const pages = Math.ceil(groups.length / pageSize);
  const current = Math.max(0, Math.min(page, pages - 1));
  function mark(n: Notice) {
    return n.read ? (
      <span className={styles.muted}>{t("read")}</span>
    ) : (
      <button className={styles.link} disabled={busy || uncertain} onClick={() => void read(n.id)}>
        {t("markRead")}
      </button>
    );
  }
  async function openTask(id: string) {
    setError(false);
    try {
      await props.onOpenTask?.(id);
      if (panel.current) panel.current.open = false;
    } catch {
      setError(true);
    }
  }
  return (
    <details ref={panel} onToggle={(e) => setOpen(e.currentTarget.open)} className={styles.inbox}>
      <summary>
        <svg
          aria-hidden="true"
          width="18"
          height="18"
          viewBox="0 0 24 24"
          fill="none"
          stroke="currentColor"
          strokeWidth="1.8"
          strokeLinecap="round"
          strokeLinejoin="round"
        >
          <path d="M18 9a6 6 0 0 0-12 0c0 7-3 6-3 8h18c0-2-3-1-3-8M10 21h4" />
        </svg>
        {t("notifications")}
        {query.data && (
          <span className={styles.count}>{t("unreadCount", { count: unreadItems.length })}</span>
        )}
      </summary>
      {query.isPending && <p role="status">{t("loadingNotices")}</p>}
      {(query.isError || error) && (
        <p role="alert">
          {t("error")}{" "}
          <button className={styles.link} onClick={() => void query.refetch()}>
            {t("reload")}
          </button>
        </p>
      )}
      {uncertain && (
        <button className={styles.link} disabled={busy} onClick={() => void read(pending.current!.id)}>
          {t("retry")}
        </button>
      )}
      {items.length > 0 && (
        <div className={styles.toolbar}>
          {[false, true].map((value) => (
            <button
              key={String(value)}
              aria-pressed={value === unread}
              onClick={() => {
                setPage(0);
                setUnread(value);
              }}
            >
              {t(value ? "unread" : "all")}
            </button>
          ))}
        </div>
      )}
      {query.data && !groups.length && <p role="status">{t(unread ? "caughtUp" : "noNotifications")}</p>}
      {open && (
        <ul>
          {groups.slice(current * pageSize, (current + 1) * pageSize).map(([n, ...older]) => (
            <li className={styles.notice} key={n.task_id + n.kind}>
              <div className={styles.row}>
                <div className={styles.info}>
                  <TaskTitle scope={scope} taskId={n.task_id} />
                  <div className={styles.meta}>
                    <span data-kind={n.kind}>{t(`notificationKind.${n.kind}`)}</span>
                    <RiskTime value={n.created_at} />
                  </div>
                </div>
                <div className={styles.actions}>
                  {mark(n)}
                  {props.onOpenTask && (
                    <button className={styles.button} onClick={() => void openTask(n.task_id)}>
                      {t("openTask")} <span aria-hidden="true">↗</span>
                    </button>
                  )}
                </div>
              </div>
              {older.length > 0 && (
                <details className={styles.history}>
                  <summary>
                    {t("older", { count: older.length, unread: older.filter((item) => !item.read).length })}
                  </summary>
                  {older.map((item) => (
                    <div key={item.id} className={styles.row}>
                      <RiskTime value={item.created_at} />
                      {mark(item)}
                    </div>
                  ))}
                </details>
              )}
            </li>
          ))}
        </ul>
      )}
      {pages > 1 && (
        <div className={styles.pager}>
          <button aria-label={t("previous")} disabled={!current} onClick={() => setPage(current - 1)}>
            ←
          </button>
          <span role="status">{t("page", { page: current + 1, total: pages })}</span>
          <button
            aria-label={t("next")}
            disabled={current === pages - 1}
            onClick={() => setPage(current + 1)}
          >
            →
          </button>
        </div>
      )}
    </details>
  );
}
