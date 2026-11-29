export function parseTimestampMs(iso: string | null | undefined): number | null {
  if (!iso) return null;
  const parsed = Date.parse(iso);
  return Number.isFinite(parsed) ? parsed : null;
}

export function computeDurationMs(
  startIso: string | null | undefined,
  endIso: string | null | undefined,
): number | null {
  const start = parseTimestampMs(startIso);
  const end = parseTimestampMs(endIso);
  if (start === null || end === null || end < start) return null;
  return end - start;
}

export function formatWorkedDuration(durationMs: number): string {
  const safeMs = Math.max(0, durationMs);
  const totalHundredths = Math.round(safeMs / 10);
  if (totalHundredths < 6000) {
    return `${(totalHundredths / 100).toFixed(2)}s`;
  }
  if (totalHundredths < 360_000) {
    const minutes = Math.floor(totalHundredths / 6000);
    const seconds = (totalHundredths % 6000) / 100;
    return `${minutes}m ${seconds.toFixed(2)}s`;
  }
  const hours = Math.floor(totalHundredths / 360_000);
  const minutes = Math.floor((totalHundredths % 360_000) / 6000);
  const seconds = (totalHundredths % 6000) / 100;
  return `${hours}h ${minutes}m ${seconds.toFixed(2)}s`;
}

export function formatMessageClock(iso: string | null | undefined, locale: string): string | null {
  const ms = parseTimestampMs(iso);
  if (ms === null) return null;
  return new Intl.DateTimeFormat(locale, {
    hour: "2-digit",
    minute: "2-digit",
    hour12: false,
  }).format(new Date(ms));
}

export function formatFullTimestamp(iso: string | null | undefined, locale: string): string | null {
  const ms = parseTimestampMs(iso);
  if (ms === null) return null;
  return new Intl.DateTimeFormat(locale, {
    dateStyle: "medium",
    timeStyle: "medium",
    hour12: false,
  }).format(new Date(ms));
}
