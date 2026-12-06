"use client";

import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useTranslations } from "next-intl";
import { useEffect, useId, useRef, useState, type FormEvent, type ReactNode, type RefObject } from "react";

import { ApiError } from "@/shared/api/client";
import type { MeResponse } from "@/shared/api/contracts";

import { getCurrentOrganization, getOrganizationSetup, saveOrganizationSetup } from "./api";
import type { CurrentOrganization, OrganizationSetupSnapshot } from "./contracts";
import { calendarValidation, localToday, rebaseSetupDraft, setupDraft } from "./setup-draft";
import { CalendarFields, ProfileFields, SetupReview, WorkspaceFields, type FieldErrors } from "./setup-fields";
import { setSetupOffered, wasSetupOffered } from "./setup-invitation";

const steps = ["profile", "workspace", "calendar", "review"] as const;

export function OrganizationWorkspace({ actor, children }: {
  actor: MeResponse;
  children: (props: { workspaceName?: string; accountAction?: ReactNode }) => ReactNode;
}) {
  const t = useTranslations("organizationSetup");
  const queryClient = useQueryClient();
  const membership = actor.membership;
  const isAdmin = membership.role === "ADMIN";
  const scope = ["organization", membership.organization_id, membership.id] as const;
  const currentKey = [...scope, "current"] as const;
  const setupKey = [...scope, "setup"] as const;
  const current = useQuery({ queryKey: currentKey, queryFn: getCurrentOrganization });
  const [alreadyOffered] = useState(() => wasSetupOffered(membership));
  const [opening, setOpening] = useState<"invited" | "manual" | "closed" | null>(null);
  if (opening === null && isAdmin && !alreadyOffered && current.data?.setup_status === "PENDING") {
    setOpening("invited");
  }
  const invited = opening === "invited";
  const open = isAdmin && (invited || opening === "manual");

  useEffect(() => {
    if (open && invited) setSetupOffered(membership, true);
  }, [open, invited, membership]);

  async function onSaved(saved: OrganizationSetupSnapshot) {
    await queryClient.cancelQueries({ queryKey: currentKey, exact: true });
    queryClient.setQueryData<CurrentOrganization>(currentKey, (previous) => {
      if (previous && previous.revision > saved.revision) return previous;
      const { id, name, slug } = saved.organization;
      return {
        organization: { id, name, slug },
        workspace: saved.workspace,
        timezone: saved.localization?.timezone ?? null,
        setup_status: saved.setup_status,
        revision: saved.revision,
      };
    });
    setOpening("closed");
  }

  return (
    <>
      {children({
        workspaceName: current.data?.workspace.name,
        accountAction: isAdmin ? (
          <button className="secondary-button w-full text-sm" type="button" onClick={() => setOpening("manual")}>
            {t("title")}
          </button>
        ) : undefined,
      })}
      {open && (
        <OrganizationSetupDialog
          invited={invited}
          setupKey={setupKey}
          onClose={() => setOpening("closed")}
          onSaved={onSaved}
        />
      )}
    </>
  );
}

function OrganizationSetupDialog({ invited, setupKey, onClose, onSaved }: {
  invited: boolean;
  setupKey: readonly ["organization", string, string, "setup"];
  onClose: () => void;
  onSaved: (saved: OrganizationSetupSnapshot) => Promise<void>;
}) {
  const t = useTranslations("organizationSetup");
  const common = useTranslations("common");
  const dialog = useRef<HTMLDialogElement>(null);
  const busyRef = useRef(false);
  const titleId = useId();
  const setup = useQuery({
    queryKey: setupKey,
    queryFn: getOrganizationSetup,
    staleTime: 0,
    gcTime: 0,
    refetchOnWindowFocus: false,
    refetchOnReconnect: false,
    retry: false,
  });
  const alreadyCompleted = invited && setup.isFetchedAfterMount && setup.data?.setup_status === "COMPLETED";

  useEffect(() => {
    if (alreadyCompleted) onClose();
  }, [alreadyCompleted, onClose]);

  useEffect(() => {
    const element = dialog.current;
    if (!element) return;
    const previousFocus = document.activeElement as HTMLElement | null;
    if (typeof element.showModal === "function") element.showModal();
    else {
      element.setAttribute("open", "");
      element.focus();
    }
    return () => {
      if (typeof element.close === "function") element.close();
      else element.removeAttribute("open");
      previousFocus?.focus();
    };
  }, []);

  if (alreadyCompleted) return null;

  return (
    <dialog
      ref={dialog}
      aria-labelledby={titleId}
      aria-modal="true"
      className="work-dialog fixed inset-0 m-auto max-w-[calc(100%-2rem)] backdrop:bg-[var(--backdrop)]"
      onCancel={(event) => {
        event.preventDefault();
        if (!busyRef.current) onClose();
      }}
    >
      <div className="work-dialog-header">
        <h2 id={titleId}>{t("title")}</h2>
        <button className="work-dialog-close" type="button" aria-label={t("close")} onClick={() => {
          if (!busyRef.current) onClose();
        }}>×</button>
      </div>
      <div className="work-dialog-body">
        {setup.data && setup.isFetchedAfterMount ? (
          <SetupForm initialSnapshot={setup.data} invited={invited} busyRef={busyRef} onClose={onClose} onSaved={onSaved} />
        ) : setup.isError ? (
          <>
            <p role="alert">{t("loadError")}</p>
            <button className="secondary-button mt-4" type="button" onClick={() => void setup.refetch()}>{common("retry")}</button>
          </>
        ) : <p role="status">{t("loading")}</p>}
        {invited && !(setup.data && setup.isFetchedAfterMount) && (
          <button className="text-button mt-4" type="button" onClick={onClose}>{t("later")}</button>
        )}
      </div>
    </dialog>
  );
}

function SetupForm({ initialSnapshot, invited, busyRef, onClose, onSaved }: {
  initialSnapshot: OrganizationSetupSnapshot;
  invited: boolean;
  busyRef: RefObject<boolean>;
  onClose: () => void;
  onSaved: (snapshot: OrganizationSetupSnapshot) => Promise<void>;
}) {
  const t = useTranslations("organizationSetup");
  const stepHeading = useRef<HTMLHeadingElement>(null);
  const [step, setStep] = useState(0);
  const [snapshot, setSnapshot] = useState(initialSnapshot);
  const [draft, setDraft] = useState(() => setupDraft(initialSnapshot));
  const [issue, setIssue] = useState("");
  const [errors, setErrors] = useState<FieldErrors>({});
  const [pending, setPending] = useState<"save" | "reload" | null>(null);
  const [conflict, setConflict] = useState<{ revision: number | null } | null>(null);
  const [comparison, setComparison] = useState(false);
  const viewing = steps[step];

  useEffect(() => {
    stepHeading.current?.focus();
  }, [step]);

  function checkStep() {
    const fields: FieldErrors = {};
    if (viewing === "profile" && !draft.profile.industry.trim()) fields["profile.industry"] = t("required");
    if (viewing === "workspace") {
      if (!draft.workspace_name.trim()) fields.workspace_name = t("required");
      if (!draft.localization.timezone.trim() || !localToday(draft.localization.timezone)) {
        fields["localization.timezone"] = t("invalidTimezone");
      }
    }
    if (viewing === "calendar") Object.assign(fields, translatedCalendarErrors());
    setErrors(fields);
    return Object.keys(fields).length === 0;
  }

  function translatedCalendarErrors(): FieldErrors {
    return Object.fromEntries(Object.entries(calendarValidation(draft)).map(([field, message]) => [field, t(message)]));
  }

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (busyRef.current) return;
    if (viewing !== "review") {
      if (checkStep()) setStep(step + 1);
      return;
    }
    if (conflict) return;
    const calendarErrors = translatedCalendarErrors();
    if (Object.keys(calendarErrors).length) {
      setErrors(calendarErrors);
      setStep(2);
      return;
    }

    busyRef.current = true;
    setPending("save");
    setIssue("");
    setErrors({});
    try {
      await onSaved(await saveOrganizationSetup(draft));
    } catch (error) {
      if (error instanceof ApiError && error.status === 409 && error.code === "ORGANIZATION_REVISION_CONFLICT") {
        const revision = error.details.current_revision;
        setConflict({ revision: typeof revision === "number" ? revision : null });
        setComparison(false);
      } else if (error instanceof ApiError && error.status === 422 && error.fieldErrors.length) {
        const fields = Object.fromEntries(error.fieldErrors.map(({ field }) => [field, t("invalidField")]));
        const stepWithError = [
          /^profile($|\.)/,
          /^(workspace_name$|localization($|\.))/,
          /^calendar(_exceptions)?($|\.)/,
        ].findIndex((prefix) => Object.keys(fields).some((field) => prefix.test(field)));
        setErrors(fields);
        if (stepWithError >= 0) setStep(stepWithError);
        setIssue(t("validationError"));
      } else {
        setIssue(t("saveError"));
      }
    } finally {
      busyRef.current = false;
      setPending(null);
    }
  }

  async function reload() {
    if (busyRef.current) return;
    busyRef.current = true;
    setPending("reload");
    setIssue("");
    try {
      const latest = await getOrganizationSetup();
      setDraft(rebaseSetupDraft(setupDraft(snapshot), draft, setupDraft(latest)));
      setSnapshot(latest);
      setConflict(null);
      setComparison(true);
    } catch {
      setIssue(t("loadError"));
    } finally {
      busyRef.current = false;
      setPending(null);
    }
  }

  const fieldProps = { draft, errors, onChange: setDraft };
  return (
    <form noValidate onSubmit={submit}>
      <p className="text-sm text-[var(--chat-muted)]">{t("step", { number: step + 1, total: steps.length })}</p>
      <h3 ref={stepHeading} tabIndex={-1} className="mb-4 mt-1 text-lg font-semibold">
        {t(`steps.${viewing}`)}
      </h3>
      {issue && <p className="error-message mb-4" role="alert">{issue}</p>}
      <fieldset disabled={pending !== null}>
        {viewing === "profile" && <ProfileFields {...fieldProps} organizationName={snapshot.organization.name} />}
        {viewing === "workspace" && <WorkspaceFields {...fieldProps} currencies={snapshot.supported_currencies} />}
        {viewing === "calendar" && <CalendarFields {...fieldProps} snapshot={snapshot} />}
        {viewing === "review" && (
          <>
            {conflict && (
              <div className="mb-5 rounded-lg border border-[var(--border)] p-3">
                <p role="alert">{conflict.revision === null
                  ? t("conflict")
                  : t("conflictRevision", { revision: conflict.revision })}</p>
                <button className="secondary-button mt-3" type="button" onClick={() => void reload()}>
                  {pending === "reload" ? t("loading") : t("reloadLatest")}
                </button>
              </div>
            )}
            {comparison && (
              <section className="mb-5 rounded-lg border border-[var(--border)] p-3">
                <h4 className="font-semibold">{t("latestVersion", { revision: snapshot.revision })}</h4>
                <p className="mb-3 text-sm text-[var(--chat-muted)]">{t("reviewConflict")}</p>
                <SetupReview draft={setupDraft(snapshot)} snapshot={snapshot} expandDetails />
              </section>
            )}
            {comparison && <h4 className="mb-2 font-semibold">{t("yourChanges")}</h4>}
            <SetupReview draft={draft} snapshot={snapshot} expandDetails={comparison} />
          </>
        )}
        <div className="mt-6 flex flex-wrap items-center justify-end gap-3">
          {invited && <button className="text-button mr-auto" type="button" onClick={onClose}>{t("later")}</button>}
          {step > 0 && (
            <button className="secondary-button" type="button" disabled={Boolean(conflict)} onClick={() => setStep(step - 1)}>{t("back")}</button>
          )}
          <button className="primary-button" type="submit" disabled={Boolean(conflict)}>
            {viewing !== "review" ? t("continue") :
              pending === "save" ? t("saving") : comparison ? t("confirmSave") : t("save")}
          </button>
        </div>
      </fieldset>
    </form>
  );
}
