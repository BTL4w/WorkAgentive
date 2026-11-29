import { useTranslations } from "next-intl";
import { memo } from "react";
import { defaultRehypePlugins, Streamdown, type Components } from "streamdown";

const { sanitize, undoubleClobberPrefix } = defaultRehypePlugins;
const rehypePlugins = [sanitize, undoubleClobberPrefix];
const controls = { code: { copy: true, download: false }, table: false, mermaid: false } as const;

function safeHref(value: string | undefined): string | undefined {
  if (!value || /[\s\p{Cc}]/u.test(value) || !/^(?:https?:\/\/|mailto:.+)/i.test(value)) return;
  try {
    const url = new URL(value);
    if (url.protocol === "mailto:" || (url.hostname && !url.username && !url.password)) return value;
  } catch {
    return;
  }
}

const components: Components = {
  strong({ children }) {
    return <strong>{children}</strong>;
  },
  a({ href, children }) {
    const url = safeHref(href);
    return url
      ? <a href={url} target="_blank" rel="noopener noreferrer">{children}</a>
      : <span>{children}</span>;
  },
};

const previewComponents: Components = {
  ...components,
  a({ children }) {
    return <span>{children}</span>;
  },
};

export const MarkdownContent = memo(function MarkdownContent({
  text,
  isAnimating = false,
  preview = false,
}: {
  text: string;
  isAnimating?: boolean;
  preview?: boolean;
}) {
  const t = useTranslations("assistant.markdown");
  return <Streamdown
    className="assistant-markdown"
    mode="streaming"
    skipHtml
    disallowedElements={["img"]}
    rehypePlugins={rehypePlugins}
    components={preview ? previewComponents : components}
    controls={preview ? false : controls}
    translations={{ copyCode: t("copyCode"), copied: t("copied") }}
    isAnimating={isAnimating}
    parseIncompleteMarkdown={isAnimating}
  >{text}</Streamdown>;
});
