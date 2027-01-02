import { useId, useState, type CSSProperties, type ReactNode } from "react";
import { useTranslations } from "next-intl";
import { leaves, type Container } from "../layout-tree";
import { PanelBoundary } from "./boundary";
import styles from "./layout.module.css";

type Props = { node: Container; render: (name: string) => ReactNode };

export function LayoutRenderer({ node, render }: Props) {
  const t = useTranslations("assistant.layout");
  const label = (item: Container | string) => leaves(item).map(name => t(name)).join(" · ");
  const children = node.children.map((child, index) => typeof child === "string"
    ? <PanelBoundary key={child} fallback={null}>{render(child)}</PanelBoundary>
    : <LayoutRenderer key={index} node={child} render={render} />);
  const tracks = node.type === "row"
    ? node.children.map((_, i) => `minmax(0, ${node.weights?.[i] ?? 1}fr)`).join(" ")
    : node.type === "grid" ? `repeat(${node.columns}, minmax(0, 1fr))` : undefined;
  const body = <div className={styles.group} data-layout={node.type}
    style={{ "--tracks": tracks ?? "minmax(0, 1fr)" } as CSSProperties}>{children}</div>;
  if (node.type === "tabs") return <Tabs labels={node.children.map(label)} title={t("views")} panels={children} />;
  if (node.type === "collapsible") return <details className={styles.details}>
    <summary>{label(node)}</summary>{body}
  </details>;
  if (node.type === "section") return <section aria-label={label(node)}>
    <h4 className={styles.heading}>{label(node)}</h4>{body}
  </section>;
  return <div className={styles.frame}>{body}</div>;
}

function Tabs({ labels, title, panels }: { labels: string[]; title: string; panels: ReactNode[] }) {
  const id = useId();
  const [selected, select] = useState(0);
  const active = selected < panels.length ? selected : 0;
  return <div data-layout="tabs">
    <div className={styles.tabs} role="tablist" aria-label={title}>
      {labels.map((label, i) => <button key={label} type="button" role="tab"
        id={`${id}-tab-${i}`} aria-controls={`${id}-panel-${i}`} aria-selected={active === i}
        tabIndex={active === i ? 0 : -1} onClick={() => select(i)} onKeyDown={event => {
          const n = labels.length;
          const next = { ArrowLeft: (i + n - 1) % n, ArrowRight: (i + 1) % n, Home: 0, End: n - 1 };
          if (!Object.hasOwn(next, event.key)) return;
          event.preventDefault();
          const index = next[event.key as keyof typeof next];
          select(index);
          document.getElementById(`${id}-tab-${index}`)?.focus();
        }}>{label}</button>)}
    </div>
    {panels.map((panel, i) => <div key={labels[i]} role="tabpanel" id={`${id}-panel-${i}`}
      aria-labelledby={`${id}-tab-${i}`} hidden={active !== i} tabIndex={0}>{panel}</div>)}
  </div>;
}
