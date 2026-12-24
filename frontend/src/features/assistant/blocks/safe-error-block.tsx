import { useTranslations } from "next-intl";

import type { AssistantBlock } from "../contracts";

type Block = Extract<AssistantBlock, { kind: "safe_error" }>;

export function SafeErrorBlock({ block, onContinueManually }: { block: Block; onContinueManually?: () => void }) {
  const t = useTranslations("assistant");
  const risk = useTranslations("risk.chat");
  function guidance() {
    switch (block.code) {
      case "RISK_CONTEXT_UNAVAILABLE": return risk("contextUnavailable");
      case "TOOL_OUTPUT_LIMIT":
      case "HISTORY_LIMIT": return t("error.outputLimit");
      case "BUDGET_EXHAUSTED": return t("error.budget");
      case "MODEL_INVALID_OUTPUT": return t("error.synthesis");
      case "MODEL_UNAVAILABLE": return t("error.unavailable");
      default: return t("error.safe");
    }
  }

  return <section className="assistant-block assistant-safe-error" role="alert">
    <h3>{t("error.title")}</h3><p>{guidance()}</p>
    {onContinueManually ? <button type="button" onClick={onContinueManually}>{t("error.manual")}</button> : null}
  </section>;
}
