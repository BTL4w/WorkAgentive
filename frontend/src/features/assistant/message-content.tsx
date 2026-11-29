import { Fragment, type ReactNode } from "react";

import type { AssistantBlock } from "./contracts";
import { MarkdownContent } from "./markdown-content";

type ContentPart = {
  index: number;
  text: string;
  block?: AssistantBlock;
};

export function MessageContent({ blocks, markdown = true, preview = false, renderBlock }: {
  blocks: readonly { index: number; block: AssistantBlock }[];
  markdown?: boolean;
  preview?: boolean;
  renderBlock?: (block: AssistantBlock, index: number) => ReactNode;
}) {
  const parts: ContentPart[] = [];
  for (const { index, block } of blocks) {
    if (markdown && (block.kind === "text" || block.kind === "question")) {
      const text = block.kind === "text" ? block.text : block.question;
      const previous = parts.at(-1);
      if (previous && !previous.block) previous.text += `\n\n${text}`;
      else parts.push({ index, text });
    } else {
      parts.push({ index, block, text: "" });
    }
  }

  return parts.map((part) => {
    if (!part.block) {
      return <MarkdownContent key={part.index} text={part.text}
        isAnimating={preview} preview={preview} />;
    }
    return <Fragment key={part.index}>{renderBlock?.(part.block, part.index)}</Fragment>;
  });
}
