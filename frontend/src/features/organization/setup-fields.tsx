"use client";

import { useFormatter, useTranslations } from "next-intl";
import { cloneElement, useId, useState, type ReactElement } from "react";

import {
  dateFormats,
  organizationTypes,
  sizeRanges,
  type CalendarException,
  type OrganizationSetupDraft,
  type OrganizationSetupSnapshot,
  type SaveOrganizationSetup,
} from "./contracts";
import { TagCombobox } from "./industry-combobox";
import styles from "./organization-setup.module.css";
import { defaultHours, emptyException, localToday, minutesBetween, placeBreak, scheduledMinutes, weekdays } from "./setup-draft";

export type FieldErrors = Record<string, string>;

type FieldProps = {
  label: string;
  optional?: string;
  error?: string;
  children: ReactElement<{ id?: string; "aria-invalid"?: boolean; "aria-describedby"?: string }>;
};

function Field({ label, optional, error, children }: FieldProps) {
  const fieldId = useId();
  const optionalId = `${fieldId}-optional`;
  const errorId = `${fieldId}-error`;
  const description = [optional ? optionalId : null, error ? errorId : null].filter(Boolean).join(" ");
  return (
    <div className="min-w-0">
      <div className={styles.fieldLabel}>
        <label htmlFor={fieldId}>{label}</label>
        {optional && <span className={styles.optional}> · <span id={optionalId}>{optional}</span></span>}
      </div>
      {cloneElement(children, { id: fieldId, "aria-invalid": Boolean(error), "aria-describedby": description || undefined })}
      {error && <span className={styles.fieldError} id={errorId}>{error}</span>}
    </div>
  );
}

function TextField({ label, optional, error, value, onChange, type = "text", maxLength, required }: {
  label: string;
  optional?: string;
  error?: string;
  value: string | null;
  onChange: (value: string) => void;
  type?: "text" | "url" | "time" | "date";
  maxLength?: number;
  required?: boolean;
}) {
  return (
    <Field label={label} optional={optional} error={error}>
      <input
        className="form-input"
        type={type}
        value={value ?? ""}
        maxLength={maxLength}
        required={required}
        onChange={(event) => onChange(event.target.value)}
      />
    </Field>
  );
}

type StepProps = {
  draft: OrganizationSetupDraft;
  errors: FieldErrors;
  onChange: (draft: OrganizationSetupDraft) => void;
};

const industries = [
  "technology", "finance", "education", "healthcare", "retail",
  "manufacturing", "services", "logistics", "social_services",
] as const;
const activities = [
  "research", "product_development", "service_delivery", "training", "operations", "community_engagement",
] as const;

export function ProfileFields({ draft, errors, onChange }: StepProps) {
  const t = useTranslations("organizationSetup");
  const sizeId = useId();
  const profile = draft.profile;
  function update(changes: Partial<SaveOrganizationSetup["profile"]>) {
    onChange({ ...draft, profile: { ...profile, ...changes } });
  }
  function listError(path: string) {
    return errors[path] ?? Object.entries(errors).find(([key]) => key.startsWith(`${path}.`))?.[1];
  }
  return (
    <div className={styles.formFields}>
      {errors.profile && <p className="error-message" role="alert">{errors.profile}</p>}
      <TextField label={t("organizationName")} error={errors.organization_name} value={draft.organization_name}
        maxLength={255} required onChange={(organization_name) => onChange({ ...draft, organization_name })} />
      <Field label={t("organizationType")} optional={t("optional")} error={errors["profile.organization_type"]}>
        <select className="form-input" value={profile.organization_type ?? ""} onChange={(event) => update({
          organization_type: organizationTypes.find((type) => type === event.target.value) ?? null,
        })}>
          <option value="">{t("unspecifiedType")}</option>
          {organizationTypes.map((type) => <option key={type} value={type}>{t(`organizationTypes.${type}`)}</option>)}
        </select>
      </Field>
      <Field label={t("industry")} optional={t("optional")} error={listError("profile.industries")}>
        <TagCombobox
          value={profile.industries}
          onChange={(industries) => update({ industries })}
          suggestions={industries.map((industry) => t(`industries.${industry}`))}
          suggestionsLabel={t("industrySuggestions")}
          placeholder={t("industryPlaceholder")}
        />
      </Field>
      <Field label={t("businessActivities")} optional={t("optional")} error={listError("profile.business_activities")}>
        <TagCombobox
          value={profile.business_activities}
          onChange={(business_activities) => update({ business_activities })}
          suggestions={activities.map((activity) => t(`activities.${activity}`))}
          suggestionsLabel={t("activitySuggestions")}
          placeholder={t("activityPlaceholder")}
        />
      </Field>
      <fieldset>
        <legend className={styles.fieldLabel}>
          {t("size")} <span className={styles.optional}>· {t("optional")}</span>
        </legend>
        <div className={styles.chips}>
          {sizeRanges.map((size) => (
            <label key={size} className={styles.chip} data-selected={size === profile.size_range}>
              <input type="radio" name={sizeId} checked={size === profile.size_range}
                onChange={() => update({ size_range: size })} />
              {t(`sizes.${size}`)}
            </label>
          ))}
        </div>
        {profile.size_range && <button className={styles.quiet} type="button" onClick={() => update({ size_range: null })}>
          {t("clearSize")}
        </button>}
        {errors["profile.size_range"] && <p className={styles.fieldError} role="alert">{errors["profile.size_range"]}</p>}
      </fieldset>
      <Field label={t("description")} optional={t("optional")} error={errors["profile.description"]}>
        <textarea
          className="form-input"
          rows={2}
          maxLength={2000}
          placeholder={t("descriptionPlaceholder")}
          value={profile.description ?? ""}
          onChange={(event) => update({ description: event.target.value || null })}
        />
      </Field>
      <p className={styles.note}>{t("aiContext")}</p>
    </div>
  );
}

export function LocalizationFields({ draft, errors, onChange, currencies }: StepProps & {
  currencies: OrganizationSetupSnapshot["supported_currencies"];
}) {
  const t = useTranslations("organizationSetup");
  const localization = draft.localization;
  function update(changes: Partial<SaveOrganizationSetup["localization"]>) {
    onChange({ ...draft, localization: { ...localization, ...changes } });
  }
  return (
    <div className={styles.formFields}>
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

const breakPresets = [0, 30, 60, 90] as const;

export function CalendarFields({ draft, snapshot, errors, onChange }: StepProps & {
  snapshot: OrganizationSetupSnapshot;
}) {
  const t = useTranslations("organizationSetup");
  const format = useFormatter();
  const breakId = useId();
  const { calendar } = draft;
  const breakDuration = calendar.break_start && calendar.break_end
    ? minutesBetween(calendar.break_start, calendar.break_end)
    : calendar.break_start || calendar.break_end ? null : 0;
  const [customBreak, setCustomBreak] = useState(() => !breakPresets.some((value) => value === breakDuration));
  const [breakError, setBreakError] = useState(false);
  const today = localToday(draft.localization.timezone);
  const catalogId = calendar.holiday_calendar_version_id;
  const selectedHoliday = snapshot.holiday_catalog.find((item) => item.id === catalogId);
  const outsideCoverage = selectedHoliday && today &&
    (today < selectedHoliday.coverage_start || today > selectedHoliday.coverage_end);
  const perDay = scheduledMinutes(calendar);
  const hourValue = (minutes: number | null) => minutes === null ? "—" : t("hourValue", {
    value: format.number(minutes / 60, { minimumFractionDigits: 1, maximumFractionDigits: 1 }),
  });

  function updateCalendar(changes: Partial<SaveOrganizationSetup["calendar"]>) {
    setBreakError(false);
    onChange({ ...draft, calendar: { ...calendar, ...changes } });
  }

  function updateShift(changes: Partial<SaveOrganizationSetup["calendar"]>) {
    const shift = { ...calendar, ...changes };
    const adjusted = !customBreak && breakDuration !== null ? placeBreak(shift, breakDuration) : null;
    updateCalendar({ ...shift, ...adjusted });
  }

  function chooseBreak(duration: number) {
    const interval = placeBreak(calendar, duration);
    if (!interval) {
      setBreakError(true);
      return;
    }
    setCustomBreak(false);
    updateCalendar(interval);
  }

  return (
    <div className={styles.formFields}>
      {errors.calendar && <p className="error-message" role="alert">{errors.calendar}</p>}
      <fieldset>
        <legend className={styles.fieldLabel}>{t("workingDays")}</legend>
        <div className={styles.weekdays}>
          {weekdays.map((day) => {
            const selected = calendar.working_days.includes(day);
            return (
              <label key={day} className={styles.chip} data-selected={selected}>
                <input type="checkbox" aria-label={t(`days.${day}`)} checked={selected}
                  onChange={(event) => updateCalendar({
                    working_days: event.target.checked
                      ? [...calendar.working_days, day].sort((a, b) => a - b)
                      : calendar.working_days.filter((value) => value !== day),
                  })} />
                {t(`shortDays.${day}`)}
              </label>
            );
          })}
        </div>
        {errors["calendar.working_days"] && <p className={styles.fieldError} role="alert">{errors["calendar.working_days"]}</p>}
      </fieldset>
      <div className="grid grid-cols-2 gap-3">
        <TextField type="time" label={t("workStart")} error={errors["calendar.working_hours_start"]}
          value={calendar.working_hours_start} onChange={(working_hours_start) => updateShift({ working_hours_start })} />
        <TextField type="time" label={t("workEnd")} error={errors["calendar.working_hours_end"]}
          value={calendar.working_hours_end} onChange={(working_hours_end) => updateShift({ working_hours_end })} />
      </div>
      <fieldset>
        <legend className={styles.fieldLabel}>{t("breakDuration")}</legend>
        <div className={styles.chips}>
          {breakPresets.map((duration) => (
            <label key={duration} className={styles.chip} data-selected={!customBreak && breakDuration === duration}>
              <input type="radio" name={breakId} checked={!customBreak && breakDuration === duration}
                onChange={() => chooseBreak(duration)} />
              {duration === 0 ? t("noBreak") : t("minutes", { duration })}
            </label>
          ))}
          <label className={styles.chip} data-selected={customBreak}>
            <input type="radio" name={breakId} checked={customBreak} onChange={() => {
              setCustomBreak(true);
              setBreakError(false);
            }} />
            {t("customBreak")}
          </label>
        </div>
        {customBreak && (
          <div className="mt-3 grid grid-cols-2 gap-3">
            <TextField type="time" label={t("breakStart")} error={errors["calendar.break_start"]}
              value={calendar.break_start} onChange={(value) => updateCalendar({ break_start: value || null })} />
            <TextField type="time" label={t("breakEnd")} error={errors["calendar.break_end"]}
              value={calendar.break_end} onChange={(value) => updateCalendar({ break_end: value || null })} />
          </div>
        )}
        {(breakError || (!customBreak && (errors["calendar.break_start"] || errors["calendar.break_end"]))) &&
          <p className={styles.fieldError} role="alert">{t("breakInterval")}</p>}
      </fieldset>
      <dl className={styles.metrics} aria-live="polite">
        <div><dt>{t("dailyTotal")}</dt><dd>{hourValue(perDay)}</dd></div>
        <div><dt>{t("weeklyTotal")}</dt><dd>{hourValue(perDay === null ? null : perDay * calendar.working_days.length)}</dd></div>
      </dl>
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
      <p className={styles.note}>{t("exceptionsInSettings")}</p>
    </div>
  );
}

export function AdvancedFields({ draft, errors, onChange, showCalendarExceptions = true }: StepProps & {
  showCalendarExceptions?: boolean;
}) {
  const t = useTranslations("organizationSetup");
  const { profile, calendar_exceptions: exceptions } = draft;
  function updateException(index: number, changes: Partial<CalendarException>) {
    onChange({
      ...draft,
      calendar_exceptions: exceptions.map((exception, i) => i === index ? { ...exception, ...changes } : exception),
    });
  }
  return (
    <div className={styles.formFields}>
      <TextField label={t("workspaceName")} error={errors.workspace_name} value={draft.workspace_name}
        maxLength={120} onChange={(workspace_name) => onChange({ ...draft, workspace_name })} />
      <TextField label={t("website")} optional={t("optional")} error={errors["profile.website"]} value={profile.website} type="url"
        maxLength={2048} onChange={(website) => onChange({ ...draft, profile: { ...profile, website: website || null } })} />
      <TextField label={t("logo")} optional={t("optional")} error={errors["profile.logo_url"]} value={profile.logo_url} type="url"
        maxLength={2048} onChange={(logo_url) => onChange({ ...draft, profile: { ...profile, logo_url: logo_url || null } })} />
      {showCalendarExceptions && <fieldset className="space-y-3">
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
      </fieldset>}
    </div>
  );
}
