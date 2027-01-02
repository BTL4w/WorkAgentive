import { isChart, type ChartKind } from "../workload-layout";
import { Fragment, type ReactNode } from "react";
import styles from "../blocks/workload-panel.module.css";

type Cell = { text: string; status?: string; tone?: "bad" };
type Bar = {
  label: string;
  value: ReactNode;
  note?: string;
  percent: number | null;
  beforePercent?: number;
  tone?: "good" | "warn" | "bad";
};
export type PanelData = {
  label: string;
  columns: string[];
  rows: { label: string; cells: Cell[] }[];
  metrics: [string, string][];
  bars: Bar[];
};

function Table({ label, columns, rows }: PanelData) {
  return <div className={styles.scroller} tabIndex={0} role="region" aria-label={label}>
    <table className={styles.hours} aria-label={label}>
      <thead><tr><th scope="col">{label}</th>
        {columns.map(column => <th key={column} scope="col">{column}</th>)}
      </tr></thead>
      <tbody>{rows.map((row, i) => <tr key={i}>
        <th scope="row">{row.label}</th>
        {row.cells.map(({ text, status, tone }, j) => <td key={columns[j]} data-tone={tone}>
          {status ? <span data-status={status}>{text}</span> : text}
        </td>)}
      </tr>)}</tbody>
    </table>
  </div>;
}

function Metrics({ metrics }: PanelData) {
  return <dl className={styles.metrics}>{metrics.map(([key, value]) =>
    <div key={key}><dt>{key}</dt><dd>{value}</dd></div>)}</dl>;
}

function Bars({ label, bars }: PanelData) {
  return <ul className={styles.loads} aria-label={label}>
    {bars.map(({ label, value, note, tone, percent, beforePercent }, i) => <li key={i}>
      <div><strong>{label}</strong></div>
      <span>{value}</span>
      {percent !== null && <div className={styles.track} aria-hidden="true">
        {beforePercent !== undefined && beforePercent > percent &&
          <div className={styles.trackGhost} style={{ width: beforePercent + "%" }} />}
        {beforePercent !== undefined && beforePercent < percent && beforePercent > 0 ? <>
          <div className={styles.trackBase} style={{ width: beforePercent + "%" }} />
          <div data-tone={tone} className={styles.trackAdded}
            style={{ left: beforePercent + "%", width: (percent - beforePercent) + "%" }} />
        </> : <div data-tone={tone} style={{ width: percent + "%" }} />}
      </div>}
      {note && <small data-tone={tone}>{note}</small>}
    </li>)}
  </ul>;
}

const registry = { table: Table, metrics: Metrics, bars: Bars };
type Slot = ChartKind | "comparison" | "recommendation" | "timeline";

export function Panel({ blocks, data, slots = {}, impactHeading }: {
  blocks: (keyof typeof registry | Slot)[];
  data: PanelData;
  slots?: Partial<Record<Slot, ReactNode>>;
  impactHeading?: ReactNode;
}) {
  const firstImpact = blocks.findIndex(b => b !== "comparison" && b !== "recommendation");
  return blocks.map((block, i) => {
    const heading = i === firstImpact ? impactHeading : null;
    if (isChart(block) || block === "comparison" || block === "recommendation" || block === "timeline") {
      return <Fragment key={block}>{heading}{slots[block]}</Fragment>;
    }
    const Component = registry[block];
    return <Fragment key={block}>{heading}<Component {...data} /></Fragment>;
  });
}
