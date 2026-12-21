import { useTranslations } from "next-intl";

import type { AssistantBlock } from "../contracts";

type Block = Extract<AssistantBlock, { kind: "safe_error" }>;

export function SafeErrorBlock({ block, onContinueManually }: { block: Block; onContinueManually?: () => void }) {
  const t = useTranslations("assistant");
  const risk = useTranslations("risk.chat");
  const isRiskUnavailable = block.code === "RISK_CONTEXT_UNAVAILABLE";
  const isOutputLimit = block.code === "TOOL_OUTPUT_LIMIT" || block.code === "HISTORY_LIMIT";
  const message = isRiskUnavailable
    ? risk("contextUnavailable")
    : t(isOutputLimit ? "error.outputLimit" : "error.safe");
  const showFallback = !isRiskUnavailable && !isOutputLimit && block.manual_fallback !== "WORK_VIEW";

  return <section className="assistant-block assistant-safe-error" role="alert">
    <h3>{t("error.title")}</h3><p>{message}</p>
    {showFallback && block.manual_fallback ? <p>{block.manual_fallback}</p> : null}
    {onContinueManually ? <button type="button" onClick={onContinueManually}>{t("error.manual")}</button> : null}
  </section>;
}
