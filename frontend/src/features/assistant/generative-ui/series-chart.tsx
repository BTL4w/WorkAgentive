import styles from "./charts.module.css";

const colors = ["var(--ink)", "var(--mint)", "#e76b57"];

export function SeriesChart({ title, series, rows, stacked, unit }: {
  title: string;
  series: string[];
  rows: { label: string; values: number[] }[];
  stacked: boolean;
  unit: string;
}) {
  const scale = Math.max(1, ...rows.map(({ values }) =>
    stacked ? values.reduce((sum, n) => sum + n, 0) : Math.max(...values)));
  return <figure className={styles.figure}>
    <figcaption>{title}</figcaption>
    <div className={styles.keys}>{series.map((name, i) => <span key={name}>
      <i style={{ background: colors[i] }} />{name}
    </span>)}</div>
    <ol className={styles.series}>{rows.map(({ label, values }, index) =>
      <li key={index}>
        <strong>{label}</strong>
        <div className={styles.values}>{values.map((n, i) =>
          <span key={i}><i style={{ background: colors[i] }} />
            <span className={styles.srOnly}>{series[i]} </span>{n}{unit}
          </span>)}</div>
        <div className={stacked ? styles.stack : styles.group} aria-hidden="true">
          {values.map((n, i) => <div key={i} title={series[i] + " · " + n + unit}
            style={{ background: colors[i], width: n / scale * 100 + "%" }} />)}
        </div>
      </li>)}</ol>
  </figure>;
}
