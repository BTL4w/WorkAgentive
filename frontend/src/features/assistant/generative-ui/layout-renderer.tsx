import styles from "./layout.module.css";
import type { CSSProperties, ReactNode } from "react";
import type { Container } from "../layout-tree";
import { PanelBoundary } from "./boundary";

type Props = { node: Container; render: (name: string) => ReactNode };

export function LayoutRenderer({ node, render }: Props) {
  const tracks = node.type === "row"
    ? node.children.map((_, i) => `minmax(0, ${node.weights?.[i] ?? 1}fr)`).join(" ")
    : node.type === "grid" ? `repeat(${node.columns}, minmax(0, 1fr))` : undefined;
  return <div className={styles.frame}>
    <div className={styles.group} data-layout={node.type}
      style={{ "--tracks": tracks ?? "minmax(0, 1fr)" } as CSSProperties}>
    {node.children.map((child, index) => typeof child === "string"
      ? <PanelBoundary key={child} fallback={null}>{render(child)}</PanelBoundary>
      : <LayoutRenderer key={index} node={child} render={render} />)}
    </div>
  </div>;
}
