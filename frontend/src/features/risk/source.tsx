import { useTranslations } from "next-intl";
const capacityFields = new Set(["available_hours", "known_remaining_hours", "unknown_tasks", "overload", "remaining_working_days"]);
type Source = { kind: string; values: Record<string, unknown> };

export function SourceLabel({ source }: { source?: Source }) {
  const t = useTranslations("risk.chat");
  const label =
    source && t.has(`sourceTypes.${source.kind}`) ? t(`sourceTypes.${source.kind}`) : t("sources");
  const title = source?.values.title;
  return (
    <>
      {label}
      {typeof title === "string" ? " · " + title : ""}
    </>
  );
}

export function SourceFacts({ source }: { source: Source }) {
  const t = useTranslations("risk.chat");
  const fieldLabel = useTranslations("risk.field");
  const isCapacityField = (key: string) => source.kind === "CAPACITY" && capacityFields.has(key);
  return (
    <>
      {Object.entries(source.values)
        .filter(([field]) => field !== "title" && (isCapacityField(field) || t.has(`fields.${field}`)))
        .map(([field, value]) => (
          <p key={field}>
            <span>{isCapacityField(field) ? fieldLabel(field) : t(`fields.${field}`)}: </span>
            {value === null
              ? t("unknown")
              : typeof value === "boolean"
                ? t(value ? "yes" : "no")
                : Array.isArray(value)
                  ? t("warningCount", { count: value.length })
                  : typeof value === "string" && t.has(`values.${value}`)
                    ? t(`values.${value}`)
                    : typeof value === "object"
                      ? t("unknown")
                      : String(value)}
          </p>
        ))}
    </>
  );
}
