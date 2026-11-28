"use client";

import { useTranslations } from "next-intl";

import { useAppLocale } from "./locale-provider";

export function LocaleSwitcher({ inverse = false }: { inverse?: boolean }) {
  const t = useTranslations("common");
  const { locale, setLocale } = useAppLocale();

  return (
    <div
      aria-label={t("languageLabel")}
      className={`locale-switcher ${inverse ? "is-inverse" : ""}`.trim()}
      role="group"
    >
      {(["vi", "en"] as const).map((option) => (
        <button
          key={option}
          aria-pressed={locale === option}
          className="locale-switcher-btn"
          type="button"
          onClick={() => setLocale(option)}
        >
          {option}
        </button>
      ))}
    </div>
  );
}
