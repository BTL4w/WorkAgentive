"use client";

import { useQuery, useQueryClient } from "@tanstack/react-query";
import Image from "next/image";
import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { useLocale, useTranslations } from "next-intl";
import { useRef, useState, type FormEvent } from "react";

import { ApiError } from "@/shared/api/client";
import type { MeResponse } from "@/shared/api/contracts";
import { WorkAgentiveMark, WorkAgentiveWordmark } from "@/shared/brand/workagentive-logo";
import { LocaleSwitcher } from "@/shared/i18n/locale-switcher";
import { ThemeToggle } from "@/shared/theme/theme-toggle";

import { getOrganizationSetup, updateOrganizationSetup } from "./api";
import type { CurrentOrganization, OrganizationSetupSnapshot, UpdateOrganizationSetup } from "./contracts";
import styles from "./organization-profile.module.css";
import { calendarValidation, draftAfterSave, localToday, rebaseSetupDraft, setupDraft, suggestedLocalization } from "./setup-draft";
import { AdvancedFields, CalendarFields, LocalizationFields, ProfileFields, type FieldErrors } from "./setup-fields";

const sections = ["profile", "region", "calendar", "advanced"] as const;
type Section = typeof sections[number];
const sectionUrl = (section: Section) => section === "profile" ? "/organization" : `/organization?section=${section}`;

export function OrganizationProfilePage({ actor }: { actor: MeResponse }) {
  const t = useTranslations("organizationPage");
  const common = useTranslations("common");
  const queryClient = useQueryClient();
  const params = useSearchParams();
  const section = sections.find((value) => value === params.get("section")) ?? "profile";
  const scope = ["organization", actor.membership.organization_id, actor.membership.id] as const;
  const setupKey = [...scope, "setup"] as const;
  const currentKey = [...scope, "current"] as const;
  const query = useQuery({
    queryKey: setupKey,
    queryFn: getOrganizationSetup,
    refetchOnMount: "always",
    refetchOnWindowFocus: false,
    retry: false,
  });

  async function publishSnapshot(snapshot: OrganizationSetupSnapshot) {
    await Promise.all([
      queryClient.cancelQueries({ queryKey: currentKey, exact: true }),
      queryClient.cancelQueries({ queryKey: setupKey, exact: true }),
    ]);
    queryClient.setQueryData(setupKey, snapshot);
    queryClient.setQueryData<CurrentOrganization>(currentKey, (previous) => {
      if (previous && previous.revision > snapshot.revision) return previous;
      const { id, name, slug } = snapshot.organization;
      return {
        organization: { id, name, slug }, workspace: snapshot.workspace,
        timezone: snapshot.localization?.timezone ?? null,
        setup_status: snapshot.setup_status, revision: snapshot.revision,
      };
    });
  }

  return (
    <div className={styles.screen}>
      <header className={styles.topbar}>
        <div className={styles.topbarInner}>
          <Link href="/" className={styles.brand}><WorkAgentiveMark size={24} /><WorkAgentiveWordmark /></Link>
          <div className={styles.topActions}>
            <Link href="/" className="text-button">{t("back")}</Link>
            <LocaleSwitcher />
            <ThemeToggle />
          </div>
        </div>
      </header>
      <div className={styles.layout}>
        <nav className={styles.navigation} aria-label={t("settings")}>
          <p>{t("settings")}</p>
          {sections.map((value) => (
            <Link key={value} href={sectionUrl(value)} aria-current={value === section ? "page" : undefined}>
              {t(`sections.${value}`)}
            </Link>
          ))}
        </nav>
        <main className={styles.main}>
          <p className={styles.breadcrumb}>{t("organization")} <span aria-hidden="true">/</span> {t(`sections.${section}`)}</p>
          {query.data ? <ProfileEditor initial={query.data} section={section} onSnapshot={publishSnapshot} /> :
            query.isError ? (
              <div className={styles.notice} role="alert">
                <p>{t("loadError")}</p>
                <button className="secondary-button" type="button" onClick={() => void query.refetch()}>{common("retry")}</button>
              </div>
            ) : <p role="status">{t("loading")}</p>}
        </main>
      </div>
    </div>
  );
}

function ProfileEditor({ initial, section, onSnapshot }: {
  initial: OrganizationSetupSnapshot;
  section: Section;
  onSnapshot: (snapshot: OrganizationSetupSnapshot) => Promise<void>;
}) {
  const t = useTranslations("organizationPage");
  const labels = useTranslations("organizationSetup");
  const locale = useLocale();
  const [defaults] = useState(() => suggestedLocalization(locale, initial.supported_currencies));
  const [snapshot, setSnapshot] = useState(initial);
  const [draft, setDraft] = useState(() => setupDraft(initial, defaults));
  const [editingProfile, setEditingProfile] = useState(false);
  const [errors, setErrors] = useState<FieldErrors>({});
  const [message, setMessage] = useState("");
  const [conflict, setConflict] = useState<number | null>(null);
  const [busy, setBusy] = useState(false);
  const busyRef = useRef(false);
  const editButton = useRef<HTMLButtonElement>(null);
  const editor = useRef<HTMLFormElement>(null);
  function startEditing() {
    setEditingProfile(true);
    requestAnimationFrame(() => editor.current?.querySelector("input")?.focus());
  }
  const scheduled = snapshot.setup_status === "COMPLETED";
  const profile = snapshot.organization;

  if (!busy && conflict === null && initial.revision > snapshot.revision) {
    if (JSON.stringify(draft) === JSON.stringify(setupDraft(snapshot, defaults))) {
      setSnapshot(initial);
      setDraft(setupDraft(initial, defaults));
    } else {
      setConflict(initial.revision);
    }
  }

  function buildPatch(): UpdateOrganizationSetup {
    const expected_revision = snapshot.revision;
    if (section === "profile") {
      const { organization_type, industries, business_activities, description, size_range } = draft.profile;
      return {
        expected_revision, organization_name: draft.organization_name.trim(),
        profile: { organization_type, industries, business_activities, description, size_range },
      };
    }
    if (section === "advanced") {
      const { website, logo_url } = draft.profile;
      return {
        expected_revision, profile: { website, logo_url }, workspace_name: draft.workspace_name.trim(),
        ...(scheduled ? { calendar_exceptions: draft.calendar_exceptions } : {}),
      };
    }
    return {
      expected_revision,
      ...(!scheduled || section === "region" ? { localization: draft.localization } : {}),
      ...(!scheduled || section === "calendar" ? { calendar: draft.calendar } : {}),
    };
  }

  function validate(patch: UpdateOrganizationSetup) {
    const fields: FieldErrors = {};
    if (patch.organization_name === "") fields.organization_name = labels("required");
    if (patch.workspace_name === "") fields.workspace_name = labels("required");
    if (patch.localization && !localToday(patch.localization.timezone.trim())) {
      fields["localization.timezone"] = labels("invalidTimezone");
    }
    if (patch.calendar || patch.calendar_exceptions) {
      for (const [path, key] of Object.entries(calendarValidation(draft))) {
        const isException = path.startsWith("calendar_exceptions");
        if ((isException && patch.calendar_exceptions) || (!isException && patch.calendar)) fields[path] = labels(key);
      }
    }
    return fields;
  }

  async function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (busyRef.current || conflict !== null) return;
    const patch = buildPatch();
    if (patch.localization) patch.localization = { ...patch.localization, timezone: patch.localization.timezone.trim() };
    const fields = validate(patch);
    setErrors(fields);
    if (Object.keys(fields).length) {
      setMessage(t("validation"));
      return;
    }
    busyRef.current = true;
    setBusy(true);
    setMessage("");
    try {
      const saved = await updateOrganizationSetup(patch);
      setDraft(draftAfterSave(setupDraft(snapshot, defaults), draft, setupDraft(saved, defaults), patch));
      setSnapshot(saved);
      if (section === "profile") setEditingProfile(false);
      setMessage(t("saved"));
      await onSnapshot(saved);
    } catch (error) {
      if (error instanceof ApiError && error.status === 409 && error.code === "ORGANIZATION_REVISION_CONFLICT") {
        setConflict(typeof error.details.current_revision === "number" ? error.details.current_revision : 0);
      } else if (error instanceof ApiError && error.status === 422 && error.fieldErrors.length) {
        setErrors(Object.fromEntries(error.fieldErrors.map(({ field }) => [field, labels("invalidField")])));
        setMessage(t("validation"));
      } else {
        setMessage(t("saveError"));
      }
    } finally {
      busyRef.current = false;
      setBusy(false);
    }
  }

  async function reload() {
    if (busyRef.current) return;
    busyRef.current = true;
    setBusy(true);
    try {
      const latest = await getOrganizationSetup();
      setDraft(rebaseSetupDraft(setupDraft(snapshot, defaults), draft, setupDraft(latest, defaults)));
      setSnapshot(latest);
      setConflict(null);
      setErrors({});
      setMessage(t("reviewReloaded"));
      await onSnapshot(latest);
    } catch {
      setMessage(t("loadError"));
    } finally {
      busyRef.current = false;
      setBusy(false);
    }
  }

  function cancelProfileEdit() {
    const base = setupDraft(snapshot, defaults);
    setDraft(draftAfterSave(base, draft, base, buildPatch()));
    setEditingProfile(false);
    requestAnimationFrame(() => editButton.current?.focus());
    setErrors({});
    setMessage("");
  }

  const fieldProps = { draft, errors, onChange: setDraft };
  return (
    <>
      <div className={styles.pageHeading}>
        <div className={styles.headingIdentity}>
          {section === "profile" && !profile.logo_url && <span className={styles.initial} aria-hidden="true">{Array.from(profile.name)[0]}</span>}
          {section === "profile" && profile.logo_url && (
            <Image
              key={profile.logo_url}
              className={styles.organizationLogo}
              src={profile.logo_url}
              alt=""
              width={56}
              height={56}
              unoptimized
              referrerPolicy="no-referrer"
              onError={(event) => { event.currentTarget.hidden = true; }}
            />
          )}
          <div>
            <h1>{section === "profile" ? profile.name : t(`sections.${section}`)}</h1>
            <p>{section === "profile" && profile.organization_type
              ? labels(`organizationTypes.${profile.organization_type}`)
              : t(`descriptions.${section}`)}</p>
          </div>
        </div>
        {section === "profile" && !editingProfile && (
          <button type="button" className="secondary-button" ref={editButton} onClick={startEditing}>{t("editProfile")}</button>
        )}
      </div>
      {message && <p className={styles.notice} role="status">{message}</p>}
      {conflict !== null && (
        <div className={styles.notice} role="alert">
          <p>{conflict ? t("conflictRevision", { revision: conflict }) : t("conflict")}</p>
          <button className="secondary-button" type="button" disabled={busy} onClick={() => void reload()}>{t("reload")}</button>
        </div>
      )}
      {section === "profile" && !editingProfile ? <ProfileOverview snapshot={snapshot} /> : (
        <form ref={editor} className={styles.editor} onSubmit={save}>
          {!scheduled && (section === "region" || section === "calendar") && (
            <div className={styles.notice}>
              <p>{t(section === "region" ? "suggestedRegion" : "suggestedCalendar")}</p>
              <p>{t("confirmBoth", {
                timezone: draft.localization.timezone, days: draft.calendar.working_days.length,
                start: draft.calendar.working_hours_start || "—", end: draft.calendar.working_hours_end || "—",
              })}</p>
              {section === "region" ? (
                <Link href={sectionUrl("calendar")}>{t("checkCalendar")}</Link>
              ) : (
                <Link href={sectionUrl("region")}>{t("checkRegion")}</Link>
              )}
            </div>
          )}
          {section === "advanced" && !scheduled && <p className={styles.notice}>{t("confirmCalendarForExceptions")}</p>}
          <fieldset disabled={busy}>
            {section === "profile" && <ProfileFields {...fieldProps} />}
            {section === "region" && <LocalizationFields {...fieldProps} currencies={snapshot.supported_currencies} />}
            {section === "calendar" && <CalendarFields {...fieldProps} snapshot={snapshot} />}
            {section === "advanced" && <AdvancedFields {...fieldProps} showCalendarExceptions={scheduled} />}
          </fieldset>
          <div className={styles.actions}>
            {section === "profile" && <button type="button" className="secondary-button" disabled={busy} onClick={cancelProfileEdit}>{t("cancel")}</button>}
            <button className="primary-button" type="submit" disabled={busy || conflict !== null}>
              {busy ? t("saving") : !scheduled && (section === "region" || section === "calendar")
                ? t("confirm") : t(`save.${section}`)}
            </button>
          </div>
        </form>
      )}
    </>
  );
}

function ProfileOverview({ snapshot }: { snapshot: OrganizationSetupSnapshot }) {
  const t = useTranslations("organizationPage");
  const labels = useTranslations("organizationSetup");
  const { organization, localization, calendar, workspace } = snapshot;

  return (
    <>
      <section className={styles.section} aria-labelledby="profile-details">
        <h2 id="profile-details">{t("general")}</h2>
        <dl>
          <TagField label={labels("industry")} values={organization.industries} empty={t("notProvided")} />
          <TagField label={t("activities")} values={organization.business_activities} empty={t("notProvided")} />
          <div><dt>{labels("description")}</dt><dd className={styles.description}>{organization.description || t("notProvided")}</dd></div>
          {organization.size_range && <div><dt>{labels("size")}</dt><dd>{labels(`sizes.${organization.size_range}`)}</dd></div>}
          {organization.website && (
            <div><dt>{labels("website")}</dt><dd><a className="text-button" href={organization.website}>{organization.website}</a></dd></div>
          )}
        </dl>
      </section>
      <section className={styles.section} aria-labelledby="work-environment">
        <h2 id="work-environment">{t("workEnvironment")}</h2>
        {localization && calendar ? (
          <dl>
            <div><dt>{labels("workspaceName")}</dt><dd>{workspace.name}</dd></div>
            <div><dt>{labels("timezone")}</dt><dd>{localization.timezone}</dd></div>
            <div>
              <dt>{t("weeklySchedule")}</dt>
              <dd>{calendar.working_days.map((day) => labels(`shortDays.${day}`)).join(", ")} · {t("weeklyHours", {
                hours: calendar.standard_daily_hours * calendar.working_days.length,
              })}</dd>
            </div>
          </dl>
        ) : (
          <p className={styles.notice}>
            <strong>{t("unconfirmed")}</strong> {t("unconfirmedHint")}{" "}
            <Link href={sectionUrl("region")}>{t("viewSuggestions")}</Link>
          </p>
        )}
      </section>
    </>
  );
}

function TagField({ label, values, empty }: { label: string; values: string[]; empty: string }) {
  return (
    <div>
      <dt>{label}</dt>
      <dd>{values.length ? (
        <ul className={styles.tags}>{values.map((value) => <li key={value}>{value}</li>)}</ul>
      ) : empty}</dd>
    </div>
  );
}
