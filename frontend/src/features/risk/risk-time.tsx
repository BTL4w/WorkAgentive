import { useLocale } from "next-intl";

export function RiskTime({ value }: { value: string }) {
  const locale = useLocale();
  const date = new Date(value);
  return (
    <time dateTime={value} title={date.toLocaleString(locale, { timeZoneName: "short" })}>
      {date.toLocaleString(locale, {
        hour: "2-digit",
        minute: "2-digit",
        day: "2-digit",
        month: "2-digit",
        year: "numeric",
      })}
    </time>
  );
}
