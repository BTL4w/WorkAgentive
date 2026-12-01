import { useTranslations } from "next-intl";

import type { PlanningReview } from "@/shared/api/planning-review";

type Criterion = PlanningReview["outline"]["success_criteria"][number];

function ReviewCriteria({ criteria }: { criteria: Criterion[] }) {
  const t = useTranslations("assistant.draft.adaptive");
  if (!criteria.length) return null;
  return (
    <ul>
      {criteria.map((criterion) => (
        <li key={criterion.id}>
          {criterion.statement} · {t(`requiredness.${criterion.requiredness}`)}
          {criterion.condition && ` · ${criterion.condition}`}
          {criterion.verification && <p>{criterion.verification}</p>}
        </li>
      ))}
    </ul>
  );
}

export function PlanningReviewView({ review }: { review: PlanningReview }) {
  const t = useTranslations("assistant.planningReview");
  const d = useTranslations("assistant.draft");
  const a = useTranslations("assistant.draft.adaptive");
  const { outline } = review;
  const items = new Map(outline.work_items.map((item) => [item.id, item]));
  const dates = new Map(review.selected_dates.map((date) => [date.item_id, date]));
  const reasons = new Map(review.eligibility.map((item) => [item.item_id, item.reasons]));
  const titles = new Map([
    ...outline.deliverables.map((item) => [item.id, item.title] as const),
    ...outline.work_items.map((item) => [item.id, item.title] as const),
  ]);
  return (
    <section className="assistant-adaptive-planning" aria-label={t("title")}>
      <header>
        <h3>{outline.objective}</h3>
        <p>{t("sourceVersion", { version: review.binding.draft_version })}</p>
      </header>
      <dl>
        <dt>{t("anchor")}</dt>
        <dd>{review.calendar_anchor} · {review.timezone}</dd>
        <dt>{a("horizon")}</dt>
        <dd>{d("days", { count: review.scope.horizon_days })}</dd>
        <dt>{t("appliesThrough")}</dt>
        <dd>{review.applies_through}</dd>
      </dl>
      <h4>{t("selected")}</h4>
      <ul>
        {review.selected_item_ids.map((id) => {
          const item = items.get(id);
          const date = dates.get(id);
          return (
            <li key={id}>
              <strong>{item?.title ?? id}</strong>
              {date && <p>{t("dates", { start: date.start_date, end: date.due_date })}</p>}
              {item && <ReviewCriteria criteria={item.acceptance_criteria} />}
            </li>
          );
        })}
      </ul>
      <h4>{t("remaining")}</h4>
      {review.remaining_item_ids.length > 0 ? (
        <ul>
          {review.remaining_item_ids.map((id) => {
            const item = items.get(id);
            const excluded = reasons.get(id) ?? [];
            return (
              <li key={id}>
                <strong>{item?.title ?? id}</strong>
                <p>{excluded.length ? excluded.map((reason) =>
                  t.has(`reasons.${reason}`) ? t(`reasons.${reason}`) : reason
                ).join(" · ") : t("unselected")}</p>
                {item && <ReviewCriteria criteria={item.acceptance_criteria} />}
              </li>
            );
          })}
        </ul>
      ) : <p>{t("noRemaining")}</p>}
      <details>
        <summary>{t("outline")}</summary>
        {outline.scope_in.length > 0 && <p>{a("scopeIn")}: {outline.scope_in.join(", ")}</p>}
        {outline.scope_out.length > 0 && <p>{a("scopeOut")}: {outline.scope_out.join(", ")}</p>}
        {outline.success_criteria.length > 0 && (
          <>
            <h4>{a("successCriteria")}</h4>
            <ReviewCriteria criteria={outline.success_criteria} />
          </>
        )}
        {outline.deliverables.length > 0 && (
          <>
            <h4>{a("deliverables")}</h4>
            <ul>{outline.deliverables.map((deliverable) => (
              <li key={deliverable.id}>
                <strong>{deliverable.title}</strong> · {a(`requiredness.${deliverable.requiredness}`)}
                {deliverable.condition && ` · ${deliverable.condition}`}
                {deliverable.expected_outcome !== null && <p>{String(deliverable.expected_outcome)}</p>}
                <ReviewCriteria criteria={deliverable.acceptance_criteria} />
              </li>
            ))}</ul>
          </>
        )}
        {outline.milestones.length > 0 && (
          <>
            <h4>{t("milestones")}</h4>
            <ul>{outline.milestones.map((milestone) => <li key={milestone.id}>{milestone.title}</li>)}</ul>
          </>
        )}
        {outline.dependencies.length > 0 && (
          <>
            <h4>{t("dependencies")}</h4>
            <ul>{outline.dependencies.map((edge) => (
              <li key={`${edge.predecessor_id}:${edge.successor_id}`}>
                {titles.get(edge.predecessor_id)} → {titles.get(edge.successor_id)}
              </li>
            ))}</ul>
          </>
        )}
        {outline.review_checkpoints.length > 0 && (
          <>
            <h4>{t("checkpoints")}</h4>
            <ul>{outline.review_checkpoints.map((point, index) => (
              <li key={index}>{point.trigger} · {point.decision}</li>
            ))}</ul>
          </>
        )}
      </details>
      {review.findings.map((finding, index) => (
        <p key={index} role={finding.severity === "ERROR" ? "alert" : undefined}>{finding.resolution}</p>
      ))}
    </section>
  );
}
