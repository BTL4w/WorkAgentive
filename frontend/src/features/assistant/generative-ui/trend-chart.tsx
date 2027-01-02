import { area, line } from "d3-shape";
import styles from "./charts.module.css";

type Point = { time: number; label: string; value: number };

export function TrendChart({ title, points, filled, unit = "", unavailable }: {
  title: string;
  points: Point[];
  filled: boolean;
  unit?: string;
  unavailable: string;
}) {
  const rows = points.toSorted((a, b) => a.time - b.time);
  const first = rows[0];
  const last = rows.at(-1);
  if (!first || !last || first.time === last.time) {
    return <figure className={styles.figure}><figcaption>{title}</figcaption><p>{unavailable}</p></figure>;
  }
  const max = Math.max(1, ...rows.map(r => r.value));
  const x = (p: Point) => 14 + 292 * (p.time - first.time) / (last.time - first.time);
  const y = (p: Point) => 104 - 92 * p.value / max;
  return <figure className={styles.figure}>
    <figcaption>{title}</figcaption>
    <svg viewBox="0 0 320 114" className={styles.plot} aria-hidden="true">
      {[12, 58, 104].map(v => <path key={v} d={`M14 ${v}H306`} stroke="var(--border-strong)" />)}
      {filled && <path d={area<Point>().x(x).y0(104).y1(y)(rows) ?? undefined}
        fill="currentColor" fillOpacity=".16" />}
      <path d={line<Point>().x(x).y(y)(rows) ?? undefined} stroke="currentColor" strokeWidth="2" fill="none" />
      {rows.map(p => <circle key={p.time} cx={x(p)} cy={y(p)} r="3.5" fill="currentColor">
        <title>{p.label} · {p.value}{unit}</title>
      </circle>)}
    </svg>
    <ol className={styles.points}>{rows.map(p => <li key={p.time}>
      {p.label} <strong>{p.value}{unit}</strong>
    </li>)}</ol>
  </figure>;
}
