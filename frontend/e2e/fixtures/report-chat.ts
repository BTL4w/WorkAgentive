// The browser and mock worker replay the same complete input/output pairs.
// A per-run project name keeps repeated runs independent on the shared E2E database.
export function reportChatCases(run: string) {
  return (["vi", "en"] as const).map((locale) => {
    const name = `Conference 2026 ${locale} ${run}`;
    const vi = locale === "vi";
    const previousWeek = vi
      ? `Tạo báo cáo tuần trước cho dự án "${name}"`
      : `Generate a report for last week for project "${name}"`;
    const status = vi ? `Trạng thái dự án "${name}" có gì cần chú ý?` : `Project status for "${name}"?`;
    return {
      locale,
      name,
      previousWeek,
      status,
      responses: {
        [previousWeek]: {
          operation: "PREPARE_REPORT",
          project_reference: name,
          kind: "WEEKLY",
          relative_period: "PREVIOUS",
          locale,
        },
        [status]: { operation: "EXPLAIN_STATUS", project_reference: name, locale },
      },
    };
  });
}
