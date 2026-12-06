import type { CalendarException, OrganizationSetupDraft, OrganizationSetupSnapshot, SaveOrganizationSetup, UpdateOrganizationSetup } from "./contracts";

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

export function suggestedLocalization(language: string, currencies: OrganizationSetupSnapshot["supported_currencies"]): OrganizationSetupDraft["localization"] {
  const vietnamese = language.startsWith("vi");
  const preferredCurrency = vietnamese ? "VND" : "USD";
  const timezone = Intl.DateTimeFormat().resolvedOptions().timeZone;
  return {
    timezone: timezone || (vietnamese ? "Asia/Ho_Chi_Minh" : "UTC"),
    default_locale: vietnamese ? "vi-VN" : "en-US",
    default_language: vietnamese ? "vi" : "en",
    date_format: vietnamese ? "DD/MM/YYYY" : "MM/DD/YYYY",
    time_format: vietnamese ? "24h" : "12h",
    currency: currencies.includes(preferredCurrency) ? preferredCurrency : currencies[0],
    week_starts_on: vietnamese ? 1 : 7,
  };
}

export function setupDraft(
  snapshot: OrganizationSetupSnapshot, defaults: OrganizationSetupDraft["localization"],
): OrganizationSetupDraft {
  const { organization, workspace, localization, calendar, calendar_exceptions, revision } = snapshot;
  return {
    expected_revision: revision,
    organization_name: organization.name,
    profile: {
      organization_type: organization.organization_type,
      industries: organization.industries,
      business_activities: organization.business_activities,
      description: organization.description,
      size_range: organization.size_range,
      website: organization.website,
      logo_url: organization.logo_url,
    },
    workspace_name: workspace.name,
    localization: localization ?? defaults,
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
  if (!changed(base, latest)) return draft;
  const byDate = (entries: CalendarException[]) => new Map(entries.map((entry) => [entry.local_date, entry]));
  const edited = new Map<string, CalendarException[]>();
  for (const entry of draft) {
    const entries = edited.get(entry.local_date) ?? [];
    entries.push(entry);
    edited.set(entry.local_date, entries);
  }
  const original = byDate(base);
  const result = byDate(latest);
  const incomplete: CalendarException[] = [];
  for (const date of original.keys()) {
    if (!edited.has(date)) result.delete(date);
  }
  for (const [date, entries] of edited) {
    if (!date || entries.length > 1) {
      incomplete.push(...entries);
      result.delete(date);
      continue;
    }
    const [entry] = entries;
    const previous = original.get(date);
    const current = result.get(date);
    if (!changed(previous, entry)) continue;
    const merged = previous && current && previous.kind === entry.kind && current.kind === entry.kind
      ? applyEdits(previous, entry, current)
      : entry;
    result.set(date, merged);
  }
  return [...result.values(), ...incomplete].sort((first, second) => first.local_date.localeCompare(second.local_date));
}

function rebaseWorkingDays(base: number[], draft: number[], latest: number[]) {
  const merged = new Set(latest);
  for (const day of base) {
    if (!draft.includes(day)) merged.delete(day);
  }
  for (const day of draft) {
    if (!base.includes(day)) merged.add(day);
  }
  return [...merged].sort((first, second) => first - second);
}

export function profileTagKey(tag: string) {
  return tag.normalize("NFKC").trim().replace(/\s+/g, " ").toLowerCase().replaceAll("ß", "ss").replaceAll("ς", "σ");
}

function rebaseTags(base: string[], draft: string[], latest: string[]) {
  const original = new Map(base.map((tag) => [profileTagKey(tag), tag]));
  const edited = new Map(draft.map((tag) => [profileTagKey(tag), tag]));
  const merged = new Map(latest.map((tag) => [profileTagKey(tag), tag]));
  for (const tag of original.keys()) {
    if (!edited.has(tag)) merged.delete(tag);
  }
  for (const [tag, value] of edited) {
    if (original.has(tag) ? original.get(tag) !== value : !merged.has(tag)) merged.set(tag, value);
  }
  return [...merged.values()];
}

export function rebaseSetupDraft(
  base: OrganizationSetupDraft, draft: OrganizationSetupDraft, latest: OrganizationSetupDraft,
): OrganizationSetupDraft {
  return {
    expected_revision: latest.expected_revision,
    organization_name: changed(base.organization_name, draft.organization_name) ? draft.organization_name : latest.organization_name,
    profile: {
      ...applyEdits(base.profile, draft.profile, latest.profile),
      industries: rebaseTags(base.profile.industries, draft.profile.industries, latest.profile.industries),
      business_activities: rebaseTags(
        base.profile.business_activities, draft.profile.business_activities, latest.profile.business_activities,
      ),
    },
    workspace_name: changed(base.workspace_name, draft.workspace_name) ? draft.workspace_name : latest.workspace_name,
    localization: applyEdits(base.localization, draft.localization, latest.localization),
    calendar: {
      ...applyEdits(base.calendar, draft.calendar, latest.calendar),
      working_days: rebaseWorkingDays(base.calendar.working_days, draft.calendar.working_days, latest.calendar.working_days),
    },
    calendar_exceptions: rebaseExceptions(base.calendar_exceptions, draft.calendar_exceptions, latest.calendar_exceptions),
  };
}

export function draftAfterSave(
  base: OrganizationSetupDraft, draft: OrganizationSetupDraft,
  latest: OrganizationSetupDraft, patch: UpdateOrganizationSetup,
) {
  const remaining = { ...draft, profile: { ...draft.profile } };
  const sections = ["organization_name", "workspace_name", "localization", "calendar", "calendar_exceptions"] as const;
  function reset<Key extends typeof sections[number]>(key: Key) {
    if (patch[key] !== undefined) remaining[key] = base[key];
  }
  for (const key of sections) reset(key);

  function resetProfile<Key extends keyof OrganizationSetupDraft["profile"]>(key: Key) {
    remaining.profile[key] = base.profile[key];
  }
  for (const key of Object.keys(patch.profile ?? {}) as (keyof OrganizationSetupDraft["profile"])[]) resetProfile(key);

  return rebaseSetupDraft(base, remaining, latest);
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

type WeeklyHours = SaveOrganizationSetup["calendar"];

export function scheduledMinutes({ working_hours_start: start, working_hours_end: end, break_start: breakStart, break_end: breakEnd }: WeeklyHours) {
  if (!start || !end || end <= start || Boolean(breakStart) !== Boolean(breakEnd)) return null;
  const shift = minutesBetween(start, end);
  if (!breakStart || !breakEnd) return shift;
  const rest = minutesBetween(breakStart, breakEnd);
  return breakStart >= start && breakEnd <= end && rest > 0 && rest < shift ? shift - rest : null;
}

function clockTime(start: string, offset: number) {
  const total = minutesBetween("00:00", start) + offset;
  return [Math.floor(total / 60), total % 60].map((part) => String(part).padStart(2, "0")).join(":");
}

export function placeBreak(calendar: WeeklyHours, duration: number) {
  if (duration === 0) return { break_start: null, break_end: null };
  const { working_hours_start: start, working_hours_end: end, break_start: existing } = calendar;
  const shift = minutesBetween(start, end);
  if (!start || !end || !Number.isFinite(duration) || duration >= shift || duration < 0) return null;
  const existingOffset = existing ? minutesBetween(start, existing) : -1;
  const offset = existingOffset >= 0 && existingOffset + duration <= shift
    ? existingOffset
    : Math.floor((shift - duration) / 2);
  return { break_start: clockTime(start, offset), break_end: clockTime(start, offset + duration) };
}
