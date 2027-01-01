import { useTranslations } from "next-intl";
import type { SplitPreview } from "../contracts";

export function SplitParts({ plan, review = false }: { plan: Omit<SplitPreview, "loads">; review?: boolean }) {
  const t = useTranslations("assistant.split");
  const week = useTranslations("assistant.weekMove");
  return <>
    <h4><strong>{plan.task}</strong> · {plan.source}</h4>
    <p>{week("week", { week: plan.week })} · {week("due", { date: plan.due })}</p>
    <p>{t("hours", { total: plan.total, remaining: plan.remaining, count: plan.parts.length })}</p>
    <ol className="team-balance-changes">
      {plan.parts.map((part, i) => <li key={part.title}>
        <strong>{part.title} · {part.hours} h</strong>
        <div>{plan.owners[i]} · {part.skills.join(", ")}</div>
        <p>{part.deliverable}</p>
        {part.depends_on.length > 0 && <p>{t("after", { parts: part.depends_on.join(", ") })}</p>}
      </li>)}
    </ol>
    {(review || plan.external_links > 0) &&
      <p>{t(review ? "links" : "simulationLinks", { count: plan.external_links })}</p>}
  </>;
}

export function SplitDetails({ plan }: { plan: SplitPreview }) {
  const week = useTranslations("assistant.weekMove");
  return <>
    <SplitParts plan={plan} review />
    <table>
      <caption>{week("hours")}</caption>
      <tbody>{plan.loads.map(load => <tr key={load.member}>
        <th scope="row">{load.member}</th>
        <td>{load.before} → <strong>{load.after}</strong> / {load.capacity} h</td>
      </tr>)}</tbody>
    </table>
  </>;
}
