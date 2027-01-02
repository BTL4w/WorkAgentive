import { lazy } from "react";
import { useTranslations } from "next-intl";

import type { AssistantBlock } from "../contracts";
import { PanelBoundary } from "../generative-ui/boundary";
import { MarkdownContent } from "../markdown-content";
import type { TaskView } from "../task-layout";

type Block = Extract<AssistantBlock, { kind: "work_evidence" }>;

const TaskPanel = lazy(() => import("../generative-ui/task-panel"));

export function WorkEvidenceBlock({ block, markdown = true, view }: {
  block: Block; markdown?: boolean; view?: TaskView;
}) {
  const t = useTranslations("assistant");
  const original = <section className="assistant-block assistant-evidence">
    <h3>{t("evidence.title")}</h3>
    {markdown ? <MarkdownContent text={block.summary} /> : <p>{block.summary}</p>}
    <ul>{block.evidence.map((item) => <li key={item.evidence_id}>
      <span>{item.resource_type}{item.version ? ` · v${item.version}` : ""}</span>
      <code>{item.resource_id}</code>
    </li>)}</ul>
  </section>;
  if (!view || !markdown) return original;
  return <PanelBoundary fallback={original}>
    <TaskPanel view={view}>{original}</TaskPanel>
  </PanelBoundary>;
}
