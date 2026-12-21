import { useEffect, useId, useRef, type FormEvent } from "react";
import { useFormatter, useTranslations } from "next-intl";
import { AssistantIcon } from "./assistant-icon";
import type { ContextUsage } from "./contracts";

const contextLimitFormatter = new Intl.NumberFormat("en", {
  notation: "compact",
  maximumFractionDigits: 1,
});

export function Composer({ value, disabled, autoFocus, focusSignal = 0, contextUsage, onChange, onSubmit }: {
  value: string;
  disabled: boolean;
  autoFocus: boolean;
  focusSignal?: number;
  contextUsage?: ContextUsage;
  onChange: (value: string) => void;
  onSubmit: () => void;
}) {
  const t = useTranslations("assistant");
  const inputRef = useRef<HTMLTextAreaElement>(null);
  useEffect(() => {
    if (autoFocus || focusSignal > 0) inputRef.current?.focus();
  }, [autoFocus, focusSignal]);
  function submit(event: FormEvent) {
    event.preventDefault();
    if (value.trim() && !disabled) onSubmit();
  }
  return <div className="assistant-composer-dock">
    <form className="assistant-composer" onSubmit={submit}>
      <label className="sr-only" htmlFor="assistant-message">{t("composer.label")}</label>
      <textarea
        ref={inputRef}
        id="assistant-message"
        maxLength={8000}
        placeholder={t("composer.placeholder")}
        rows={2}
        value={value}
        onChange={(event) => onChange(event.target.value)}
        onKeyDown={(event) => {
          if (event.key === "Enter" && !event.shiftKey && !event.nativeEvent.isComposing) {
            event.preventDefault();
            if (value.trim() && !disabled) onSubmit();
          }
        }}
      />
      <div className="assistant-composer-footer">
        <div className="assistant-composer-meta">
          <span className="assistant-composer-mode">
            <span className="assistant-composer-mode-dot" aria-hidden="true" />
            {t("composer.mode")}
          </span>
          <span className="assistant-composer-shortcut">{t("composer.shortcut")}</span>
        </div>
        <div className="assistant-composer-actions">
          <ContextWindow usage={contextUsage} />
          <button aria-label={t("composer.send")} disabled={disabled || !value.trim()} type="submit">
            <AssistantIcon name="send" />
          </button>
        </div>
      </div>
    </form>
  </div>;
}

function ContextWindow({ usage }: { usage?: ContextUsage }) {
  const t = useTranslations("assistant.contextWindow");
  const format = useFormatter();
  const tooltipId = useId();
  const total = usage ? usage.input_tokens + usage.output_tokens : undefined;
  const count = total === undefined ? t("unavailable") : t("total", { total });
  const capacity = usage?.context_window_tokens;
  const fraction = total === undefined || capacity === undefined ? undefined : total / capacity;
  const arc = Math.min(fraction ?? 0, 1);
  const tokenCount = (tokens?: number) => tokens === undefined ? "—" : format.number(tokens);
  const percentage = fraction === undefined ? "—" : format.number(fraction, {
    style: "percent",
    maximumFractionDigits: 2,
  });
  return <div className="assistant-context-window">
    <span className="assistant-context-window-ring" role="img" tabIndex={0}
      aria-label={t("label", { count })} aria-describedby={tooltipId}>
      <svg aria-hidden="true" width="24" height="24" viewBox="0 0 24 24" fill="none" strokeWidth="2">
        <circle className="assistant-context-window-track" cx="12" cy="12" r="11" />
        {arc > 0 && <circle className="assistant-context-window-progress" cx="12" cy="12" r="11"
          pathLength="1" transform="rotate(-90 12 12)" strokeDasharray={`${arc} 1`} />}
      </svg>
    </span>
    <div className="assistant-context-window-details" id={tooltipId} role="tooltip">
      <div className="assistant-context-window-heading">
        <span>Context usage</span>
        <strong>{percentage}</strong>
      </div>
      <div className="assistant-context-window-total">
        <strong>{tokenCount(total)}</strong>{" / "}
        {capacity === undefined ? "—" : contextLimitFormatter.format(capacity)} tokens
      </div>
      <div className="assistant-context-window-breakdown">
        <span>Input <strong>{tokenCount(usage?.input_tokens)}</strong></span>
        <span>Output <strong>{tokenCount(usage?.output_tokens)}</strong></span>
      </div>
    </div>
  </div>;
}
