import { z } from "zod";

const weekdaySchema = z.number().int().min(1).max(7);
const revisionSchema = z.number().int().positive();
const timestampSchema = z.iso.datetime({ offset: true });
const setupStatusSchema = z.enum(["PENDING", "COMPLETED"]);
const currencySchema = z.enum(["VND", "USD"]);
const timeSchema = z.iso.time({ precision: -1 });

export const organizationTypes = [
  "company", "university", "research_institution", "nonprofit", "government", "independent_team", "other",
] as const;
export type OrganizationType = typeof organizationTypes[number];

export const sizeRanges = ["1_10", "11_50", "51_200", "201_500", "501_1000", "1001_PLUS"] as const;
export const dateFormats = ["DD/MM/YYYY", "MM/DD/YYYY", "YYYY-MM-DD"] as const;

const workspaceSchema = z.object({ id: z.uuid(), name: z.string() });
const organizationSchema = z.object({ id: z.uuid(), name: z.string(), slug: z.string() });
const profileSchema = z.object({
  organization_type: z.enum(organizationTypes).nullable(),
  industries: z.array(z.string()),
  business_activities: z.array(z.string()),
  description: z.string().nullable(),
  size_range: z.enum(sizeRanges).nullable(),
  website: z.string().nullable(),
  logo_url: z.string().nullable(),
});
const localizationSchema = z.object({
  timezone: z.string(),
  default_locale: z.enum(["vi-VN", "en-US"]),
  default_language: z.enum(["vi", "en"]),
  date_format: z.enum(dateFormats),
  time_format: z.enum(["12h", "24h"]),
  currency: currencySchema,
  week_starts_on: weekdaySchema,
});
const workingHoursSchema = z.object({
  working_hours_start: timeSchema,
  working_hours_end: timeSchema,
  break_start: timeSchema.nullable(),
  break_end: timeSchema.nullable(),
});
const calendarSchema = workingHoursSchema.extend({
  working_days: z.array(weekdaySchema).min(1).max(7),
  holiday_calendar_version_id: z.uuid().nullable(),
});
const exceptionSchema = z.object({
  local_date: z.iso.date(),
  kind: z.enum(["WORKING", "NON_WORKING"]),
  label: z.string().nullable(),
  working_hours_start: timeSchema.nullable(),
  working_hours_end: timeSchema.nullable(),
  break_start: timeSchema.nullable(),
  break_end: timeSchema.nullable(),
});
const holidaySchema = z.object({
  id: z.uuid(),
  calendar_key: z.string(),
  version: z.number().int(),
  name: z.string(),
  coverage_start: z.iso.date(),
  coverage_end: z.iso.date(),
  source_reference: z.string(),
});

export const currentOrganizationSchema = z.object({
  organization: organizationSchema,
  workspace: workspaceSchema,
  timezone: z.string().nullable(),
  setup_status: setupStatusSchema,
  revision: revisionSchema,
});

export const organizationSetupSchema = z.object({
  organization: organizationSchema.extend({
    ...profileSchema.shape,
    industry: z.string().nullable(),
    status: z.enum(["ACTIVE", "INACTIVE"]),
    created_at: timestampSchema,
    updated_at: timestampSchema,
  }),
  workspace: workspaceSchema,
  localization: localizationSchema.nullable(),
  calendar: calendarSchema.extend({
    break_duration_minutes: z.number().int().nonnegative(),
    standard_daily_minutes: z.number().int().positive(),
    standard_daily_hours: z.number().positive(),
  }).nullable(),
  calendar_exceptions: z.array(exceptionSchema),
  holiday_calendar: holidaySchema.nullable(),
  holiday_catalog: z.array(holidaySchema),
  supported_currencies: z.array(currencySchema).min(1),
  setup_status: setupStatusSchema,
  setup_completed_at: timestampSchema.nullable(),
  settings_updated_at: timestampSchema,
  revision: revisionSchema,
});

export type CurrentOrganization = z.infer<typeof currentOrganizationSchema>;
export type OrganizationSetupSnapshot = z.infer<typeof organizationSetupSchema>;
export type CalendarException = z.infer<typeof exceptionSchema>;

export type OrganizationSetupDraft = {
  expected_revision: number;
  organization_name: string;
  profile: z.infer<typeof profileSchema>;
  workspace_name: string;
  localization: z.infer<typeof localizationSchema>;
  calendar: z.infer<typeof calendarSchema>;
  calendar_exceptions: CalendarException[];
};

export type SaveOrganizationSetup = Omit<OrganizationSetupDraft, "organization_name">;

export type UpdateOrganizationSetup = Pick<OrganizationSetupDraft, "expected_revision"> &
  Partial<Omit<OrganizationSetupDraft, "expected_revision" | "profile">> & {
    profile?: Partial<OrganizationSetupDraft["profile"]>;
  };
