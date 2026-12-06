import type { CalendarException, OrganizationSetupSnapshot, SaveOrganizationSetup } from "./contracts";

export const weekdays = [1, 2, 3, 4, 5, 6, 7] as const;

export const defaultHours = {
  working_hours_start: "08:00",
  working_hours_end: "17:00",
  break_start: "12:00",
  break_end: "13:00",
};

export const emptyException: CalendarException = {
  local_date: "",
  kind: "NON_WORKING",
  label: null,
  working_hours_start: null,
  working_hours_end: null,
  break_start: null,
  break_end: null,
};

export function setupDraft(snapshot: OrganizationSetupSnapshot): SaveOrganizationSetup {
  const { organization, workspace, localization, calendar, calendar_exceptions, revision } = snapshot;
  return {
    expected_revision: revision,
    profile: {
      industry: organization.industry ?? "",
      description: organization.description,
      size_range: organization.size_range,
      website: organization.website,
      logo_url: organization.logo_url,
    },
    workspace_name: workspace.name,
    localization: localization ?? {
      timezone: "Asia/Ho_Chi_Minh",
      default_locale: "vi-VN",
      default_language: "vi",
      date_format: "DD/MM/YYYY",
      time_format: "24h",
      currency: snapshot.supported_currencies.includes("VND") ? "VND" : snapshot.supported_currencies[0],
      week_starts_on: 1,
    },
    calendar: calendar ? {
      working_days: calendar.working_days,
      working_hours_start: calendar.working_hours_start,
      working_hours_end: calendar.working_hours_end,
      break_start: calendar.break_start,
      break_end: calendar.break_end,
      holiday_calendar_version_id: calendar.holiday_calendar_version_id,
    } : {
      working_days: [1, 2, 3, 4, 5],
      ...defaultHours,
      holiday_calendar_version_id: null,
    },
    calendar_exceptions,
  };
}

function changed<T>(base: T, draft: T) {
  return JSON.stringify(base) !== JSON.stringify(draft);
}

function applyEdits<T extends object>(base: T, draft: T, latest: T): T {
  const result = { ...latest };
  for (const key of Object.keys(draft) as (keyof T)[]) {
    if (changed(base[key], draft[key])) result[key] = draft[key];
  }
  return result;
}

function rebaseExceptions(base: CalendarException[], draft: CalendarException[], latest: CalendarException[]) {
  const byDate = (entries: CalendarException[]) => new Map(entries.map((entry) => [entry.local_date, entry]));
  const edited = byDate(draft);
  const original = byDate(base);
  const result = byDate(latest);
  for (const date of original.keys()) {
    if (!edited.has(date)) result.delete(date);
  }
  for (const [date, entry] of edited) {
    if (changed(original.get(date), entry)) result.set(date, entry);
  }
  return [...result.values()].sort((first, second) => first.local_date.localeCompare(second.local_date));
}

export function rebaseSetupDraft(
  base: SaveOrganizationSetup, draft: SaveOrganizationSetup, latest: SaveOrganizationSetup,
): SaveOrganizationSetup {
  return {
    expected_revision: latest.expected_revision,
    profile: applyEdits(base.profile, draft.profile, latest.profile),
    workspace_name: changed(base.workspace_name, draft.workspace_name) ? draft.workspace_name : latest.workspace_name,
    localization: applyEdits(base.localization, draft.localization, latest.localization),
    calendar: applyEdits(base.calendar, draft.calendar, latest.calendar),
    calendar_exceptions: rebaseExceptions(base.calendar_exceptions, draft.calendar_exceptions, latest.calendar_exceptions),
  };
}

type CalendarMessage = "required" | "shiftOrder" | "breakInterval" | "duplicateDate" | "exceptionLimit";

export function calendarValidation({ calendar, calendar_exceptions: exceptions }: SaveOrganizationSetup) {
  const issues: Record<string, CalendarMessage> = {};
  function checkHours(path: string, hours: Pick<CalendarException, "working_hours_start" | "working_hours_end" | "break_start" | "break_end">) {
    const { working_hours_start: start, working_hours_end: end, break_start: breakStart, break_end: breakEnd } = hours;
    if (!start) issues[`${path}.working_hours_start`] = "required";
    if (!end) issues[`${path}.working_hours_end`] = "required";
    if (start && end && start >= end) issues[`${path}.working_hours_end`] = "shiftOrder";
    if (!breakStart && breakEnd) issues[`${path}.break_start`] = "required";
    if (breakStart && !breakEnd) issues[`${path}.break_end`] = "required";
    if (start && end && breakStart && breakEnd && (
      breakStart < start || breakStart >= breakEnd || breakEnd > end || (breakStart === start && breakEnd === end)
    )) issues[`${path}.break_end`] = "breakInterval";
  }
  if (!calendar.working_days.length) issues["calendar.working_days"] = "required";
  checkHours("calendar", calendar);
  if (exceptions.length > 366) issues.calendar_exceptions = "exceptionLimit";
  const dates = new Set<string>();
  for (const [index, exception] of exceptions.entries()) {
    const path = `calendar_exceptions.${index}`;
    if (!exception.local_date) issues[`${path}.local_date`] = "required";
    else if (dates.has(exception.local_date)) issues[`${path}.local_date`] = "duplicateDate";
    dates.add(exception.local_date);
    if (exception.kind === "WORKING") checkHours(path, exception);
  }
  return issues;
}

export function localToday(timeZone: string) {
  try {
    const parts = new Intl.DateTimeFormat("en", {
      timeZone, calendar: "iso8601", numberingSystem: "latn", year: "numeric", month: "2-digit", day: "2-digit",
    }).formatToParts(new Date());
    return ["year", "month", "day"].map((type) => parts.find((part) => part.type === type)?.value).join("-");
  } catch {
    return null;
  }
}

export function minutesBetween(start: string, end: string) {
  const minutes = (value: string) => {
    const [hour, minute] = value.split(":").map(Number);
    return hour * 60 + minute;
  };
  return minutes(end) - minutes(start);
}
