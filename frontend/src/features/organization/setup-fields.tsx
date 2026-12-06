"use client";

import { useTranslations } from "next-intl";
import { cloneElement, useId, type ReactElement } from "react";

import {
  dateFormats,
  sizeRanges,
  type CalendarException,
  type OrganizationSetupSnapshot,
  type SaveOrganizationSetup,
} from "./contracts";
import { defaultHours, emptyException, localToday, minutesBetween, weekdays } from "./setup-draft";

export type FieldErrors = Record<string, string>;

type FieldProps = {
  label: string;
  error?: string;
  children: ReactElement<{ id?: string; "aria-invalid"?: boolean; "aria-describedby"?: string }>;
};

function Field({ label, error, children }: FieldProps) {
  const fieldId = useId();
  const errorId = `${fieldId}-error`;
  return (
    <div className="text-sm font-medium">
      <label htmlFor={fieldId} className="mb-1 block">{label}</label>
      {cloneElement(children, { id: fieldId, "aria-invalid": Boolean(error), "aria-describedby": error ? errorId : undefined })}
      {error && <span className="error-message" id={errorId}>{error}</span>}
    </div>
  );
}

function TextField({ label, error, value, onChange, type = "text", maxLength }: {
  label: string;
  error?: string;
  value: string | null;
  onChange: (value: string) => void;
  type?: "text" | "url" | "time" | "date";
  maxLength?: number;
}) {
  return (
    <Field label={label} error={error}>
      <input
        className="form-input"
        type={type}
        value={value ?? ""}
        maxLength={maxLength}
        onChange={(event) => onChange(event.target.value)}
      />
    </Field>
  );
}

type StepProps = {
  draft: SaveOrganizationSetup;
  errors: FieldErrors;
  onChange: (draft: SaveOrganizationSetup) => void;
};

export function ProfileFields({ draft, errors, onChange, organizationName }: StepProps & { organizationName: string }) {
  const t = useTranslations("organizationSetup");
  const profile = draft.profile;
  function update(changes: Partial<SaveOrganizationSetup["profile"]>) {
    onChange({ ...draft, profile: { ...profile, ...changes } });
  }
  return (
    <div className="space-y-4">
      <p>{organizationName}</p>
      {errors.profile && <p className="error-message" role="alert">{errors.profile}</p>}
      <TextField label={t("industry")} error={errors["profile.industry"]} value={profile.industry} maxLength={120} onChange={(industry) => update({ industry })} />
      <Field label={t("description")} error={errors["profile.description"]}>
        <textarea
          className="form-input"
          rows={3}
          maxLength={2000}
          value={profile.description ?? ""}
          onChange={(event) => update({ description: event.target.value || null })}
        />
      </Field>
      <Field label={t("size")} error={errors["profile.size_range"]}>
        <select
          className="form-input"
          value={profile.size_range ?? ""}
          onChange={(event) => update({ size_range: sizeRanges.find((range) => range === event.target.value) ?? null })}
        >
          <option value="">{t("unspecified")}</option>
          {sizeRanges.map((range) => <option key={range} value={range}>{t(`sizes.${range}`)}</option>)}
        </select>
      </Field>
      <TextField label={t("website")} error={errors["profile.website"]} value={profile.website} type="url" maxLength={2048} onChange={(website) => update({ website: website || null })} />
      <TextField label={t("logo")} error={errors["profile.logo_url"]} value={profile.logo_url} type="url" maxLength={2048} onChange={(logo_url) => update({ logo_url: logo_url || null })} />
    </div>
  );
}

export function WorkspaceFields({ draft, errors, onChange, currencies }: StepProps & {
  currencies: OrganizationSetupSnapshot["supported_currencies"];
}) {
  const t = useTranslations("organizationSetup");
  const localization = draft.localization;
  function update(changes: Partial<SaveOrganizationSetup["localization"]>) {
    onChange({ ...draft, localization: { ...localization, ...changes } });
  }
  return (
    <div className="space-y-4">
      <TextField
        label={t("workspaceName")}
        error={errors.workspace_name}
        value={draft.workspace_name}
        maxLength={120}
        onChange={(workspace_name) => onChange({ ...draft, workspace_name })}
      />
      {errors.localization && <p className="error-message" role="alert">{errors.localization}</p>}
      <TextField label={t("timezone")} error={errors["localization.timezone"]} value={localization.timezone} maxLength={100} onChange={(timezone) => update({ timezone })} />
      <div className="grid gap-4 sm:grid-cols-2">
        <Field label={t("language")} error={errors["localization.default_locale"] ?? errors["localization.default_language"]}>
          <select className="form-input" value={localization.default_locale} onChange={(event) => update(
            event.target.value === "en-US"
              ? { default_locale: "en-US", default_language: "en" }
              : { default_locale: "vi-VN", default_language: "vi" },
          )}>
            <option value="vi-VN">Tiếng Việt (vi-VN)</option>
            <option value="en-US">English (en-US)</option>
          </select>
        </Field>
        <Field label={t("dateFormat")} error={errors["localization.date_format"]}>
          <select className="form-input" value={localization.date_format} onChange={(event) => {
            const date_format = dateFormats.find((format) => format === event.target.value);
            if (date_format) update({ date_format });
          }}>
            {dateFormats.map((format) => <option key={format}>{format}</option>)}
          </select>
        </Field>
        <Field label={t("timeFormat")} error={errors["localization.time_format"]}>
          <select className="form-input" value={localization.time_format} onChange={(event) => update({
            time_format: event.target.value === "12h" ? "12h" : "24h",
          })}>
            <option value="12h">{t("hours", { hours: 12 })}</option>
            <option value="24h">{t("hours", { hours: 24 })}</option>
          </select>
        </Field>
        <Field label={t("currency")} error={errors["localization.currency"]}>
          <select className="form-input" value={localization.currency} onChange={(event) => {
            const currency = currencies.find((value) => value === event.target.value);
            if (currency) update({ currency });
          }}>
            {currencies.map((currency) => <option key={currency}>{currency}</option>)}
          </select>
        </Field>
        <Field label={t("weekStarts")} error={errors["localization.week_starts_on"]}>
          <select className="form-input" value={localization.week_starts_on} onChange={(event) => update({
            week_starts_on: Number(event.target.value),
          })}>
            {weekdays.map((day) => <option key={day} value={day}>{t(`days.${day}`)}</option>)}
          </select>
        </Field>
      </div>
    </div>
  );
}

const hourFields = {
  working_hours_start: "workStart",
  working_hours_end: "workEnd",
  break_start: "breakStart",
  break_end: "breakEnd",
} as const;
type Hours = Pick<CalendarException, keyof typeof hourFields>;

function HoursFields({ values, errors, path, onChange }: {
  values: Hours;
  errors: FieldErrors;
  path: string;
  onChange: (key: keyof Hours, value: string) => void;
}) {
  const t = useTranslations("organizationSetup");
  return (
    <div className="grid grid-cols-2 gap-4">
      {(Object.keys(hourFields) as (keyof Hours)[]).map((key) => (
        <TextField
          key={key}
          type="time"
          label={t(hourFields[key])}
          error={errors[`${path}.${key}`]}
          value={values[key]}
          onChange={(value) => onChange(key, value)}
        />
      ))}
    </div>
  );
}

export function CalendarFields({ draft, snapshot, errors, onChange }: StepProps & {
  snapshot: OrganizationSetupSnapshot;
}) {
  const t = useTranslations("organizationSetup");
  const { calendar, calendar_exceptions: exceptions } = draft;
  const today = localToday(draft.localization.timezone);
  const catalogId = calendar.holiday_calendar_version_id;
  const selectedHoliday = snapshot.holiday_catalog.find((item) => item.id === catalogId);
  const outsideCoverage = selectedHoliday && today &&
    (today < selectedHoliday.coverage_start || today > selectedHoliday.coverage_end);
  function updateCalendar(changes: Partial<SaveOrganizationSetup["calendar"]>) {
    onChange({ ...draft, calendar: { ...calendar, ...changes } });
  }
  function updateException(index: number, changes: Partial<CalendarException>) {
    onChange({
      ...draft,
      calendar_exceptions: exceptions.map((exception, i) => i === index ? { ...exception, ...changes } : exception),
    });
  }
  return (
    <div className="space-y-5">
      {errors.calendar && <p className="error-message" role="alert">{errors.calendar}</p>}
      <fieldset>
        <legend className="mb-2 text-sm font-medium">{t("workingDays")}</legend>
        <div className="flex flex-wrap gap-x-4 gap-y-2">
          {weekdays.map((day) => (
            <label key={day} className="flex items-center gap-1.5 text-sm">
              <input type="checkbox" checked={calendar.working_days.includes(day)} onChange={(event) => updateCalendar({
                working_days: event.target.checked
                  ? [...calendar.working_days, day].sort((a, b) => a - b)
                  : calendar.working_days.filter((value) => value !== day),
              })} />
              {t(`days.${day}`)}
            </label>
          ))}
        </div>
        {errors["calendar.working_days"] && <p className="error-message" role="alert">{errors["calendar.working_days"]}</p>}
      </fieldset>
      <HoursFields values={calendar} errors={errors} path="calendar" onChange={(key, value) => {
        updateCalendar(key === "working_hours_start" || key === "working_hours_end"
          ? { [key]: value }
          : { [key]: value || null });
      }} />
      <Field label={t("holidayCalendar")} error={errors["calendar.holiday_calendar_version_id"]}>
        <select
          className="form-input"
          value={catalogId ?? ""}
          onChange={(event) => updateCalendar({ holiday_calendar_version_id: event.target.value || null })}
        >
          <option value="">{t("noHolidayCalendar")}</option>
          {snapshot.holiday_catalog.map((entry) => (
            <option
              key={entry.id}
              value={entry.id}
              disabled={Boolean(today && (today < entry.coverage_start || today > entry.coverage_end) &&
                entry.id !== snapshot.holiday_calendar?.id && entry.id !== catalogId)}
            >
              {t("holidayOption", { name: entry.name, version: entry.version, start: entry.coverage_start, end: entry.coverage_end })}
            </option>
          ))}
          {catalogId && !selectedHoliday && (
            <option value={catalogId} disabled>{t("holidayUnavailable")}</option>
          )}
        </select>
      </Field>
      {outsideCoverage && <p className="text-sm text-[var(--chat-muted)]">{t("holidayOutsideCoverage")}</p>}
      <fieldset className="space-y-3">
        <legend className="mb-2 text-sm font-medium">{t("exceptions")}</legend>
        {errors.calendar_exceptions && <p className="error-message" role="alert">{errors.calendar_exceptions}</p>}
        {exceptions.map((exception, index) => {
          const path = `calendar_exceptions.${index}`;
          return (
            <fieldset key={index} className="space-y-3 rounded-lg border border-[var(--border)] p-3">
              <legend className="px-1 text-sm">{t("exception", { number: index + 1 })}</legend>
              {errors[path] && <p className="error-message" role="alert">{errors[path]}</p>}
              <div className="grid gap-4 sm:grid-cols-2">
                <TextField label={t("exceptionDate")} error={errors[`${path}.local_date`]} value={exception.local_date} type="date" onChange={(local_date) => updateException(index, { local_date })} />
                <Field label={t("exceptionKind")} error={errors[`${path}.kind`]}>
                  <select className="form-input" value={exception.kind} onChange={(event) => updateException(
                    index,
                    event.target.value === "WORKING"
                      ? { kind: "WORKING", ...defaultHours }
                      : { ...emptyException, local_date: exception.local_date, label: exception.label },
                  )}>
                    <option value="NON_WORKING">{t("nonWorking")}</option>
                    <option value="WORKING">{t("working")}</option>
                  </select>
                </Field>
              </div>
              <TextField label={t("exceptionLabel")} error={errors[`${path}.label`]} value={exception.label} maxLength={160} onChange={(label) => updateException(index, { label: label || null })} />
              {exception.kind === "WORKING" && (
                <HoursFields values={exception} errors={errors} path={path} onChange={(key, value) => updateException(index, {
                  [key]: value || null,
                })} />
              )}
              <button className="text-button" type="button" onClick={() => onChange({
                ...draft,
                calendar_exceptions: exceptions.filter((_, i) => i !== index),
              })}>{t("removeException")}</button>
            </fieldset>
          );
        })}
        <button className="secondary-button" type="button" disabled={exceptions.length >= 366} onClick={() => onChange({
          ...draft,
          calendar_exceptions: [...exceptions, { ...emptyException }],
        })}>{t("addException")}</button>
      </fieldset>
    </div>
  );
}

export function SetupReview({ draft, snapshot, expandDetails }: {
  draft: SaveOrganizationSetup;
  snapshot: OrganizationSetupSnapshot;
  expandDetails?: boolean;
}) {
  const t = useTranslations("organizationSetup");
  const { profile, localization, calendar, calendar_exceptions: exceptions } = draft;
  const holiday = snapshot.holiday_catalog.find((item) => item.id === calendar.holiday_calendar_version_id);
  const breakMinutes = calendar.break_start && calendar.break_end
    ? minutesBetween(calendar.break_start, calendar.break_end)
    : 0;
  const dailyHours = (minutesBetween(calendar.working_hours_start, calendar.working_hours_end) - breakMinutes) / 60;
  const range = (start: string | null, end: string | null) => start && end ? `${start}–${end}` : "—";
  const rows = [
    [t("organization"), snapshot.organization.name],
    [t("industry"), profile.industry || "—"],
    [t("workspaceName"), draft.workspace_name],
    [t("timezone"), localization.timezone],
    [t("workingDays"), calendar.working_days.map((day) => t(`days.${day}`)).join(", ") || "—"],
    [t("workingHours"), range(calendar.working_hours_start, calendar.working_hours_end)],
    [t("break"), range(calendar.break_start, calendar.break_end)],
    [t("dailyHours"), Number.isFinite(dailyHours) && dailyHours > 0 ? t("hours", { hours: dailyHours }) : "—"],
    [t("holidayCalendar"), holiday
      ? t("holidayOption", { name: holiday.name, version: holiday.version, start: holiday.coverage_start, end: holiday.coverage_end })
      : calendar.holiday_calendar_version_id ? t("holidayUnavailable") : t("noHolidayCalendar")],
  ];
  const additional = [
    [t("description"), profile.description],
    [t("size"), profile.size_range ? t(`sizes.${profile.size_range}`) : null],
    [t("website"), profile.website],
    [t("logo"), profile.logo_url],
    [t("language"), localization.default_locale],
    [t("dateFormat"), localization.date_format],
    [t("timeFormat"), localization.time_format],
    [t("currency"), localization.currency],
    [t("weekStarts"), t(`days.${localization.week_starts_on}`)],
  ];
  return (
    <>
      <dl className="grid gap-x-4 gap-y-3 text-sm sm:grid-cols-2">
        {rows.map(([label, value]) => (
          <div key={label} className="min-w-0 break-words">
            <dt className="text-[var(--chat-muted)]">{label}</dt><dd>{value}</dd>
          </div>
        ))}
      </dl>
      <details className="mt-4 text-sm" open={expandDetails || undefined}>
        <summary className="cursor-pointer font-medium">{t("reviewDetails")}</summary>
        <dl className="mt-3 grid gap-x-4 gap-y-3 sm:grid-cols-2">
          {additional.map(([label, value]) => value && (
            <div key={label} className="min-w-0 break-words">
              <dt className="text-[var(--chat-muted)]">{label}</dt><dd>{value}</dd>
            </div>
          ))}
        </dl>
        {exceptions.length > 0 && (
          <ul className="mt-3 list-disc space-y-1 pl-5" aria-label={t("exceptions")}>
            {exceptions.map((day, index) => (
              <li key={index}>
                {day.local_date} · {t(day.kind === "WORKING" ? "working" : "nonWorking")}
                {day.kind === "WORKING" && ` · ${range(day.working_hours_start, day.working_hours_end)}`}
                {day.break_start && day.break_end && ` · ${t("break")} ${range(day.break_start, day.break_end)}`}
                {day.label && ` · ${day.label}`}
              </li>
            ))}
          </ul>
        )}
      </details>
    </>
  );
}
