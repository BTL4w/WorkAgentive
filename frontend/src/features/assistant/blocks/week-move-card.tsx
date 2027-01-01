"use client";

import { useEffect, useState } from "react";
import { useLocale, useTranslations } from "next-intl";
import { SplitDetails } from "./split-details";
import type { DecideReassignment, DecideWeekMove, Reassignment, WeekMove } from "../contracts";

type CardProps = { card: WeekMove; decide: DecideWeekMove } | { card: Reassignment; decide: DecideReassignment };

export function WeekMoveCard({ card, decide }: CardProps) {
  const split = "parts" in card;
  const s = useTranslations("assistant.split");
  const team = "changes" in card;
  const balance = useTranslations("assistant.teamBalance");
  const transfer = "task_title" in card;
  const r = useTranslations("assistant.reassignment");
  const t = useTranslations("assistant.weekMove");
  const title = split ? s("title") : team ? balance("title") : transfer ? r("title") : t("title");
  const locale = useLocale();
  const [receipt, setReceipt] = useState<WeekMove | Reassignment>();
  const [busy, setBusy] = useState(false);
  const [failed, setFailed] = useState(false);
  const [expired, setExpired] = useState(false);
  useEffect(() => {
    const timer = setTimeout(() => setExpired(true), Math.max(0, Date.parse(card.expires_at) - Date.now()));
    return () => clearTimeout(timer);
  }, [card.expires_at]);
  const result = receipt ?? card;
  const status = result.status === "PENDING" && expired ? "EXPIRED" : result.status;

  async function submit(action: Parameters<DecideWeekMove>[1]) {
    setBusy(true);
    try {
      setReceipt(await decide(card.id, action));
    } catch {
      setFailed(true);
    } finally {
      setBusy(false);
    }
  }

  const statusLabel = status === "APPLIED" && "parts" in result ? s("applied", { count: result.parts.length }) : status === "APPLIED" && "changes" in result
    ? balance("applied", { count: result.changes.length })
    : transfer && status === "APPLIED" && "task_title" in result
      ? r("applied", { version: result.applied_version ?? 0 })
      : t(status, { version: "applied_version" in result ? result.applied_version ?? 0 : 0 });
  const time = new Date(card.expires_at).toLocaleString(locale, { dateStyle: "short", timeStyle: "short" });

  const changes = team ? <ol className="team-balance-changes">
    {card.changes.map(change => <li key={change.task}>
      <strong>{change.task} · {change.hours} h</strong>
      <div>{change.source_week === change.target_week
        ? `${change.source} → ${change.target}`
        : `${change.source} · ${t("week", { week: change.source_week })} → ${t("week", { week: change.target_week })}`}</div>
      <p>{change.due ? t("due", { date: change.due }) : t("unknown")}</p>
      {change.skills.length > 0 && <p>{r("skills", { skills: change.skills.join(", ") })}</p>}
      {change.open_links > 0 && <p>{r("links", { count: change.open_links })}</p>}
      {change.in_progress && <p>{balance("started")}</p>}
    </li>)}
  </ol> : null;

  return <section className="week-move-card" aria-label={title} aria-busy={busy}>
    <header><strong>{title}</strong><span role="status">{statusLabel}</span></header>
    {split ? <><p>{card.project}</p><SplitDetails plan={card} /></> : team ? <>
      <p>{card.project} · {t("week", { week: card.week })}</p>
      <div className="team-balance-summary">
        <strong>{balance("overload")}</strong>
        <span>{card.overload_before} → {card.overload_after} h</span>
      </div>
      {card.changes.length > 5 ? <details>
        <summary>{balance("expand", { count: card.changes.length })}</summary>
        {changes}
      </details> : changes}
      <table>
        <caption>{t("hours")}</caption>
        <tbody>{card.loads.map(load => <tr key={JSON.stringify([load.member, load.week])}>
          <th scope="row">{load.member} · {t("week", { week: load.week })}</th>
          <td>{load.before} → <strong>{load.after}</strong> / {load.capacity} h</td>
        </tr>)}</tbody>
      </table>
    </> : <>
      <h4>{transfer ? card.task_title : card.task}</h4>
      <p>{card.project}{transfer && ` · ${t("week", { week: card.week })} · ${card.hours} h`}</p>
      {transfer && <p>{card.source} → {card.target}</p>}
      <table>
        <caption>{t("hours")}</caption>
        <tbody>{(["source", "target"] as const).map(side =>
          <tr key={side}><th scope="row">{transfer ? card[side] : t("week", { week: card[`${side}_week`] })}</th>
            <td>{card[`${side}_before`]} → <strong>{card[`${side}_after`]}</strong> / {card[`${side}_capacity`]} h</td>
          </tr>)}</tbody>
      </table>
    </>}
    {status === "PENDING" && <>
      {team || split ? <p>{balance("expires", { time })}</p> : <>
        <p>{card.due ? t("due", { date: card.due }) : t("unknown")}</p>
        {transfer && <>
          <p>{r("skills", { skills: card.skills.join(", ") })}</p>
          <p>{r("links", { count: card.open_links })}</p>
          {card.in_progress && <p>{r("handoff")}</p>}
        </>}
        <p>{(transfer ? r : t)("expires", { time })}</p>
      </>}
      {failed ? <p role="alert">{t("error")}</p> :
        <footer>
          <button type="button" disabled={busy} onClick={() => void submit("APPROVE")}>{team || split ? balance("approve") : t("approve")}</button>
          <button type="button" disabled={busy} onClick={() => void submit("REJECT")}>{t("reject")}</button>
          <button type="button" disabled={busy} onClick={() => void submit("REVISE")}>{t("revise")}</button>
        </footer>}
    </>}
  </section>;
}
