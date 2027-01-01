"use client";

import { useEffect, useState } from "react";
import { useLocale, useTranslations } from "next-intl";
import type { DecideReassignment, DecideWeekMove, Reassignment, WeekMove } from "../contracts";

type CardProps = { card: WeekMove; decide: DecideWeekMove } | { card: Reassignment; decide: DecideReassignment };

export function WeekMoveCard({ card, decide }: CardProps) {
  const transfer = "task_title" in card;
  const r = useTranslations("assistant.reassignment");
  const t = useTranslations("assistant.weekMove");
  const title = transfer ? r("title") : t("title");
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

  return <section className="week-move-card" aria-label={title} aria-busy={busy}>
    <header><strong>{title}</strong><span role="status">{transfer && status === "APPLIED" ? r("applied", { version: result.applied_version ?? 0 }) : t(status, { version: result.applied_version ?? 0 })}</span></header>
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
    {status === "PENDING" && <>
      <p>{card.due ? t("due", { date: card.due }) : t("unknown")}</p>
      {transfer && <>
        <p>{r("skills", { skills: card.skills.join(", ") })}</p>
        <p>{r("links", { count: card.open_links })}</p>
        {card.in_progress && <p>{r("handoff")}</p>}
      </>}
      <p>{(transfer ? r : t)("expires", { time: new Date(card.expires_at).toLocaleString(locale, { dateStyle: "short", timeStyle: "short" }) })}</p>
      {failed ? <p role="alert">{t("error")}</p> :
        <footer>
          <button type="button" disabled={busy} onClick={() => void submit("APPROVE")}>{t("approve")}</button>
          <button type="button" disabled={busy} onClick={() => void submit("REJECT")}>{t("reject")}</button>
          <button type="button" disabled={busy} onClick={() => void submit("REVISE")}>{t("revise")}</button>
        </footer>}
    </>}
  </section>;
}
