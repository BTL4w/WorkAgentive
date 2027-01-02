import type { ReactNode } from "react";
import type { Container } from "../layout-tree";
import { PanelBoundary } from "./boundary";

type Props = { node: Container; render: (name: string) => ReactNode };

export function LayoutRenderer({ node, render }: Props) {
  return <div data-layout={node.type}>
    {node.children.map((child, index) => typeof child === "string"
      ? <PanelBoundary key={child} fallback={null}>{render(child)}</PanelBoundary>
      : <LayoutRenderer key={index} node={child} render={render} />)}
  </div>;
}
