import { useEffect, useRef, type FormEvent } from "react";
import { useTranslations } from "next-intl";
import { AssistantIcon } from "./assistant-icon";

export function Composer({ value, disabled, autoFocus, focusSignal = 0, onChange, onSubmit }: {
  value: string;
  disabled: boolean;
  autoFocus: boolean;
  focusSignal?: number;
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
          if (event.key === "Enter" && !event.shiftKey) {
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
        <button aria-label={t("composer.send")} disabled={disabled || !value.trim()} type="submit">
          <AssistantIcon name="send" />
        </button>
      </div>
    </form>
  </div>;
}
