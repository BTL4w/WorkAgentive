import { useState } from "react";
import { useTranslations } from "next-intl";

import type { PlanningDraftActionHandler } from "../contracts";
import type { AdaptivePlanningDraft } from "../draft-contracts";

type DraftContent = AdaptivePlanningDraft["content"];
const itemFields = [
  "title", "description", "expected_outcome", "maturity", "priority",
  "schedule", "duration_days", "estimated_effort_hours",
] as const;
const criterionFields = ["statement", "verification"] as const;

export function AdaptiveDraftView({
  snapshot,
  onAction,
  onOpenVersion,
}: {
  snapshot: AdaptivePlanningDraft;
  onAction?: PlanningDraftActionHandler;
  onOpenVersion: (version: number) => void;
}) {
  const t = useTranslations("assistant.draft");
  const a = useTranslations("assistant.draft.adaptive");
  const { content } = snapshot;
  const current = snapshot.current_version === snapshot.draft_version;
  const canEdit = current && (snapshot.can_edit ?? snapshot.can_prepare);
  return (
    <section
      className="assistant-block assistant-planning-draft assistant-adaptive-planning"
      aria-label={t("title")}
      data-draft-id={snapshot.draft_id}
      data-draft-version={snapshot.draft_version}
    >
      <header>
        <p>{t("label")} · v{snapshot.draft_version}{!current ? ` · ${t("historical")}` : ""}</p>
        <h3>{content.objective.value ?? t("unknown")}</h3>
      </header>
      {content.horizon_days !== null && <p>{a("horizon")}: {t("days", { count: content.horizon_days })}</p>}
      {content.scope_in.length > 0 && <p>{a("scopeIn")}: {content.scope_in.map((field) => field.value).join(", ")}</p>}
      {content.scope_out.length > 0 && <p>{a("scopeOut")}: {content.scope_out.map((field) => field.value).join(", ")}</p>}
      {content.success_criteria.length > 0 && (
        <>
          <h4>{a("successCriteria")}</h4>
          <ul>{content.success_criteria.map((criterion) => <li key={criterion.id}>{criterion.statement}</li>)}</ul>
        </>
      )}
      {content.deliverables.length > 0 && (
        <>
          <h4>{a("deliverables")}</h4>
          <ul>
            {content.deliverables.map((deliverable) => (
              <li key={deliverable.id}>
                {deliverable.title} · {a(`requiredness.${deliverable.requiredness}`)}
                {deliverable.condition ? ` · ${deliverable.condition.statement}` : null}
              </li>
            ))}
          </ul>
        </>
      )}
      {content.work_items.length > 0 && (
        <details>
          <summary>{a("workItems")}</summary>
          <ul>
            {content.work_items.map((item) => (
              <li key={item.plan_item_id}>
                <strong>{item.title}</strong> · {a(`maturity.${item.maturity}`)}
                {item.schedule && ` · ${t("dayRange", { start: item.schedule.start_day + 1, end: item.schedule.end_day })}`}
                {item.acceptance_criteria.length > 0 && (
                  <ul>{item.acceptance_criteria.map((criterion) => <li key={criterion.id}>{criterion.statement}</li>)}</ul>
                )}
              </li>
            ))}
          </ul>
        </details>
      )}
      {content.constraints.length > 0 && (
        <>
          <h4>{a("constraints")}</h4>
          <ul>{content.constraints.map((constraint) => <li key={constraint.id}>{constraint.description}</li>)}</ul>
        </>
      )}
      {content.assumptions.length > 0 && (
        <>
          <h4>{t("assumptions")}</h4>
          <ul>{content.assumptions.map((assumption) => (
            <li key={assumption.id}>{assumption.statement} · {assumption.reason} · {assumption.verification}</li>
          ))}</ul>
        </>
      )}
      {snapshot.validation.findings.map((finding, index) => (
        <p key={index} role={finding.severity === "ERROR" ? "alert" : undefined}>{finding.resolution}</p>
      ))}
      {snapshot.change_summary && <p>{snapshot.change_summary}</p>}
      {snapshot.question && <p>{snapshot.question.text}</p>}
      {!current && (
        <button type="button" onClick={() => onOpenVersion(snapshot.current_version)}>
          {a("openCurrent", { version: snapshot.current_version })}
        </button>
      )}
      {canEdit && onAction && <AdaptiveDraftRevision snapshot={snapshot} onAction={onAction} />}
      {current && snapshot.can_prepare && onAction && (
        <AdaptiveDraftPreparation snapshot={snapshot} onAction={onAction} />
      )}
    </section>
  );
}

function draftActionBinding(snapshot: AdaptivePlanningDraft) {
  return {
    schema_version: "2.0" as const,
    workflow_run_id: snapshot.workflow_run_id,
    draft_id: snapshot.draft_id,
    draft_version: snapshot.draft_version,
    draft_fingerprint: snapshot.fingerprint,
  };
}

function AdaptiveDraftPreparation({
  snapshot,
  onAction,
}: {
  snapshot: AdaptivePlanningDraft;
  onAction: PlanningDraftActionHandler;
}) {
  const t = useTranslations("assistant.draft");
  const a = useTranslations("assistant.draft.adaptive");
  const [enteredAnchor, setAnchor] = useState<string>();
  const anchor = enteredAnchor ?? snapshot.suggested_anchor_date ?? "";
  const [enteredHorizon, setHorizon] = useState("");
  const savedHorizon = snapshot.content.horizon_days;
  const horizon = savedHorizon?.toString() ?? enteredHorizon;
  const [explicit, setExplicit] = useState(false);
  const [selected, setSelected] = useState<string[]>([]);
  const days = Number(horizon);
  const valid = Boolean(anchor) && Number.isInteger(days) && days >= 1 && days <= 3650
    && (!explicit || selected.length > 0);
  const tasks = snapshot.content.work_items.filter((item) => item.kind === "TASK");
  if (!tasks.length) return null;
  return (
    <form
      className="assistant-adaptive-actions"
      onSubmit={(event) => {
        event.preventDefault();
        if (!valid) return;
        onAction({
          ...draftActionBinding(snapshot),
          kind: "PLANNING_DRAFT_PREPARE",
          anchor_date: anchor,
          adaptive_scope: {
            horizon_days: days,
            selected_item_ids: explicit
              ? tasks.filter((item) => selected.includes(item.plan_item_id)).map((item) => item.plan_item_id)
              : null,
          },
        });
      }}
    >
      <label>
        {t("anchor")}
        <input type="date" required value={anchor} onChange={(event) => setAnchor(event.target.value)} />
      </label>
      <label>
        {a("horizonInput")}
        <input
          type="number"
          min={1}
          max={3650}
          required
          readOnly={savedHorizon !== null}
          value={horizon}
          onChange={(event) => setHorizon(event.target.value)}
        />
      </label>
      <label>
        <input type="checkbox" checked={explicit} onChange={(event) => setExplicit(event.target.checked)} />
        {a("chooseTasks")}
      </label>
      {explicit && (
        <fieldset>
          <legend>{a("selectedTasks")}</legend>
          {tasks.map((item) => (
            <label key={item.plan_item_id}>
              <input
                type="checkbox"
                checked={selected.includes(item.plan_item_id)}
                onChange={(event) => {
                  const checked = event.target.checked;
                  setSelected((previous) => checked
                    ? [...previous, item.plan_item_id]
                    : previous.filter((id) => id !== item.plan_item_id));
                }}
              />
              {item.title}
            </label>
          ))}
        </fieldset>
      )}
      <p>{t("prepareNotice")}</p>
      <button type="submit" disabled={!valid}>{t("prepare")}</button>
    </form>
  );
}

function revisionTargets(content: DraftContent) {
  const items = content.work_items.map((item) => ({ id: item.plan_item_id, title: item.title }));
  const criterionOwners = [
    ...content.work_items.map((item) => ({
      id: item.plan_item_id,
      title: item.title,
      criteria: item.acceptance_criteria,
    })),
    ...content.deliverables.map((item) => ({
      id: item.id,
      title: item.title,
      criteria: item.acceptance_criteria,
    })),
  ];
  return {
    items,
    criteria: criterionOwners.flatMap((owner) => owner.criteria.map((criterion) => ({
      id: criterion.id,
      title: `${owner.title} · ${criterion.statement}`,
      parentId: owner.id,
    }))),
  };
}

function AdaptiveDraftRevision({
  snapshot,
  onAction,
}: {
  snapshot: AdaptivePlanningDraft;
  onAction: PlanningDraftActionHandler;
}) {
  const a = useTranslations("assistant.draft.adaptive");
  const [target, setTarget] = useState("");
  const [field, setField] = useState("");
  const [instruction, setInstruction] = useState("");
  const { items, criteria } = revisionTargets(snapshot.content);
  const criterion = criteria.find((item) => item.id === target);
  const objective = target === snapshot.draft_id;
  const operation: "update_objective" | "update_acceptance" | "update_item" =
    objective ? "update_objective" : criterion ? "update_acceptance" : "update_item";
  const fields: readonly string[] = objective ? ["objective"] : criterion ? criterionFields : itemFields;
  const valid = (objective || criterion || items.some((item) => item.id === target))
    && fields.includes(field) && instruction.trim();
  return (
    <details>
      <summary>{a("revise")}</summary>
      <form
        className="assistant-adaptive-actions"
        onSubmit={(event) => {
          event.preventDefault();
          if (!valid) return;
          onAction({
            ...draftActionBinding(snapshot),
            kind: "PLANNING_DRAFT_UPDATE",
            adaptive_edit: {
              target_ids: criterion ? [criterion.parentId, target] : [target],
              operations: [operation],
              field_masks: { [target]: [field] },
            },
          }, instruction.trim());
        }}
      >
        <label>
          {a("target")}
          <select
            required
            value={target}
            onChange={(event) => {
              setTarget(event.target.value);
              setField("");
            }}
          >
            <option value="">{a("chooseTarget")}</option>
            <option value={snapshot.draft_id}>{a("fields.objective")}</option>
            {items.length > 0 && (
              <optgroup label={a("workItems")}>
                {items.map((item) => <option key={item.id} value={item.id}>{item.title}</option>)}
              </optgroup>
            )}
            {criteria.length > 0 && (
              <optgroup label={a("acceptanceCriteria")}>
                {criteria.map((item) => <option key={item.id} value={item.id}>{item.title}</option>)}
              </optgroup>
            )}
          </select>
        </label>
        <label>
          {a("field")}
          <select required disabled={!target} value={field} onChange={(event) => setField(event.target.value)}>
            <option value="">{a("chooseField")}</option>
            {fields.map((name) => <option key={name} value={name}>{a(`fields.${name}`)}</option>)}
          </select>
        </label>
        <label>
          {a("instruction")}
          <textarea required maxLength={8000} value={instruction} onChange={(event) => setInstruction(event.target.value)} />
        </label>
        <button type="submit" disabled={!valid}>{a("sendRevision")}</button>
      </form>
    </details>
  );
}
