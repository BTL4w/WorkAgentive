"use client";

import { useEffect, useState } from "react";
import { useLocale, useTranslations } from "next-intl";
import type { DecideWeekMove, WeekMove } from "../contracts";

export function WeekMoveCard({ card, decide }: { card: WeekMove; decide: DecideWeekMove }) {
  const t = useTranslations("assistant.weekMove");
  const locale = useLocale();
  const [receipt, setReceipt] = useState<WeekMove>();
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

  return <section className="week-move-card" aria-label={t("title")} aria-busy={busy}>
    <header><strong>{t("title")}</strong><span role="status">{t(status, { version: result.applied_version ?? 0 })}</span></header>
    <h4>{card.task}</h4>
    <p>{card.project}</p>
    <table>
      <caption>{t("hours")}</caption>
      <tbody>{(["source", "target"] as const).map(side =>
        <tr key={side}><th scope="row">{t("week", { week: card[`${side}_week`] })}</th>
          <td>{card[`${side}_before`]} → <strong>{card[`${side}_after`]}</strong> / {card[`${side}_capacity`]} h</td>
        </tr>)}</tbody>
    </table>
    {status === "PENDING" && <>
      <p>{card.due ? t("due", { date: card.due }) : t("unknown")}</p>
      <p>{t("expires", { time: new Date(card.expires_at).toLocaleString(locale, { dateStyle: "short", timeStyle: "short" }) })}</p>
      {failed ? <p role="alert">{t("error")}</p> :
        <footer>
          <button type="button" disabled={busy} onClick={() => void submit("APPROVE")}>{t("approve")}</button>
          <button type="button" disabled={busy} onClick={() => void submit("REJECT")}>{t("reject")}</button>
          <button type="button" disabled={busy} onClick={() => void submit("REVISE")}>{t("revise")}</button>
        </footer>}
    </>}
  </section>;
}
