import { arc, pie, type PieArcDatum } from "d3-shape";
import { useLocale } from "next-intl";
import styles from "./charts.module.css";

type Slice = { label: string; value: number };
const colors = ["var(--ink)", "var(--mint)", "#eb9941", "#a183e8", "#e16682", "#40b6ce"];

export function ShareChart({ title, rows, donut, unit = "", unavailable }: {
  title: string;
  rows: Slice[];
  donut: boolean;
  unit?: string;
  unavailable: string;
}) {
  const percent = new Intl.NumberFormat(useLocale(), { style: "percent", maximumFractionDigits: 1 });
  const total = rows.reduce((sum, row) => sum + row.value, 0);
  const compact = donut && rows.filter(row => row.value > 0).length === 1;
  const segments = pie<Slice>().sort(null).value(row => row.value)(rows);
  const path = arc<PieArcDatum<Slice>>().innerRadius(donut ? 50 : 0).outerRadius(73);
  return <figure className={styles.figure}>
    <figcaption>{title}</figcaption>
    {total > 0 ? <div className={styles.share} data-compact={compact || undefined}>
      <svg viewBox="-76 -76 152 152" aria-hidden="true">
        {segments.map((segment, i) => segment.value > 0 && <path key={i}
          d={path(segment) ?? undefined} fill={colors[i % colors.length]}
          stroke="var(--surface-2)" strokeWidth={2}>
          <title>{segment.data.label} · {segment.value}{unit}</title>
        </path>)}
        {donut && <text textAnchor="middle" dy=".35em">{total}{unit}</text>}
      </svg>
      <ol className={styles.legend}>
        {rows.map(({ label, value }, i) => <li key={i}>
          <i style={{ background: colors[i % colors.length] }} />{label}
          <span>{value}{unit} · {percent.format(value / total)}</span>
        </li>)}
      </ol>
    </div> : <p>{unavailable}</p>}
  </figure>;
}
