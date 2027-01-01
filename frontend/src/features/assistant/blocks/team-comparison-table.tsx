import { useTranslations } from "next-intl";
import type { TeamComparison } from "../contracts";

export function TeamComparisonTable({ comparison }: { comparison: TeamComparison }) {
  const t = useTranslations("assistant.teamComparison");
  const w = useTranslations("assistant.weekMove");
  const title = t("title", { week: comparison.week });
  return <section className="team-comparison" aria-label={title}>
    <header><strong>{title}</strong> · {t(comparison.priority)}</header>
    <table aria-label={title}>
      <thead><tr>
        <th scope="col">{t("option")}</th><th scope="col">{t("overload")}</th>
        <th scope="col">{t("started")}</th><th scope="col">{t("links")}</th>
      </tr></thead>
      <tbody>{comparison.options.map(({ changes, loads, overload_before, overload_after }, index) =>
        <tr key={index}>
          <td>
            <details>
              <summary>
                <strong>#{index + 1}</strong> · {t("tasks", { count: changes.length })}
                {" · "}{changes.reduce((total, c) => total + c.hours, 0)} h
                {index === 0 && <small>{t("preferred")}</small>}
              </summary>
              <div className="team-comparison-detail">
                <ol>{changes.map(c => <li key={c.task}>
                  <strong>{c.task} · {c.hours} h</strong>
                  <div>{c.source_week === c.target_week ? `${c.source} → ${c.target}`
                    : `${c.source} · ${w("week", { week: c.source_week })} → ${w("week", { week: c.target_week })}`}</div>
                  <div>{c.due ? w("due", { date: c.due }) : w("unknown")}</div>
                  {c.in_progress && <div>{t("started")}</div>}
                  <div>{t("links")} · {c.open_links}</div>
                </li>)}</ol>
                <strong>{t("loads")}</strong>
                {loads.map(l => <div key={`${l.member}-${l.week}`}>
                  {l.member} · {w("week", { week: l.week })} · {l.before} → {l.after}/{l.capacity} h
                </div>)}
              </div>
            </details>
          </td>
          <td>{overload_before} → {overload_after} h</td>
          <td>{changes.filter(c => c.in_progress).length}</td>
          <td>{changes.reduce((sum, c) => sum + c.open_links, 0)}</td>
        </tr>)}</tbody>
    </table>
    {comparison.search_limited && <p>{t("limited")}</p>}
  </section>;
}
