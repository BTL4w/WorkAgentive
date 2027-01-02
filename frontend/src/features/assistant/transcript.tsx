import { lazy, useEffect, useState } from "react";
import { useLocale, useTranslations } from "next-intl";

import type { ProposalContent } from "@/features/ai-proposals/contracts";
import type { CandidateOverrideInput, RecommendationVersion } from "@/features/project-team/contracts";
import { WorkAgentiveMark } from "@/shared/brand/workagentive-logo";

import { ActivityBlock } from "./blocks/activity-block";
import { AssignmentResultBlock } from "./blocks/assignment-result-block";
import { DailySummaryBlock } from "./blocks/daily-summary-block";
import { DailyUpdateBlock } from "./blocks/daily-update-block";
import { PlanningBlock } from "./blocks/planning-block";
import { PlanningDraftBlock } from "./blocks/planning-draft-block";
import { ReportBlock } from "./blocks/report-block";
import { RetrievalAnswerBlock } from "./blocks/retrieval-answer-block";
import { RiskBlock } from "./blocks/risk-block";
import { SafeErrorBlock } from "./blocks/safe-error-block";
import { TeamDecisionBlock } from "./blocks/team-decision-block";
import { TeamRecommendationBlock } from "./blocks/team-recommendation-block";
import { UnavailableBlock } from "./blocks/unavailable-block";
import { WorkEvidenceBlock } from "./blocks/work-evidence-block";
import { MarkdownContent } from "./markdown-content";
import { MessageContent } from "./message-content";
import { answerPreviewKey, type AnswerPreviewDraft } from "./use-answer-preview";
import { PanelBoundary } from "./generative-ui/boundary";
import { SchedulePanel, WorkloadPanel, multiOptionComparison } from "./blocks/workload-panel";
import { WeekMoveCard } from "./blocks/week-move-card";
import { AssistantIcon, type AssistantIconName } from "./assistant-icon";
import { useStickyTranscriptScroll, type ReadingPosition } from "./use-sticky-transcript-scroll";
import type { ReviewActions, DecideReassignment, DecideWeekMove, AssistantBlock, AssistantMessage, PlanningDraftActionHandler } from "./contracts";
import {
  computeDurationMs,
  formatFullTimestamp,
  formatMessageClock,
  formatWorkedDuration,
  parseTimestampMs,
} from "./message-timing";

type ProposalBlock = Extract<AssistantBlock, { kind: "proposal" }>;
type ActivityBlockData = Extract<AssistantBlock, { kind: "activity" }>;
type TeamRecommendationBlockData = Extract<AssistantBlock, { kind: "team_recommendation" }>;
type TranscriptEntry =
  | { kind: "message"; message: AssistantMessage }
  | {
    kind: "activity_group";
    id: string;
    blocks: ActivityBlockData[];
    startedAt: string;
    endedAt: string;
  };

const CurrentWorkloadPanel = lazy(() => import("./generative-ui/current-workload"));

export function Transcript({ reviewActions, onDecideReassignment, onDecideWeekMove, positions, scope, messages, latestCanonicalMessageId, draft, responseKeys, canManage, onEdit, onRevise, onApprove, onReject, onTeamRevise, onTeamManualRevise, onTeamDecide, onContinueManually, onDraftAction, onSelectPrompt }: {
  reviewActions?: ReviewActions;
  onDecideReassignment?: DecideReassignment;
  onDecideWeekMove?: DecideWeekMove;
  positions?: Map<string, ReadingPosition>;
  scope?: string;
  messages: AssistantMessage[];
  latestCanonicalMessageId?: string;
  draft?: AnswerPreviewDraft | null;
  responseKeys?: ReadonlyMap<string, string>;
  canManage: boolean;
  onEdit: (block: ProposalBlock, content: ProposalContent) => Promise<boolean>;
  onRevise: (block: ProposalBlock, instruction: string) => void;
  onApprove: (block: ProposalBlock) => void;
  onReject: (block: ProposalBlock) => void;
  onTeamRevise?: (block: TeamRecommendationBlockData) => void;
  onTeamManualRevise?: (recommendation: RecommendationVersion, overrides: CandidateOverrideInput[]) => Promise<RecommendationVersion | null>;
  onTeamDecide?: (recommendation: RecommendationVersion, action: "approve" | "reject", reason: string | null) => Promise<RecommendationVersion | null>;
  onContinueManually?: () => void;
  onDraftAction?: PlanningDraftActionHandler;
  onSelectPrompt?: (prompt: string) => void;
}) {
  const t = useTranslations("assistant");
  const ordered = messages.toSorted((left, right) => left.sequence - right.sequence);
  const seenDrafts=new Set<string>();
  const deduped=ordered.map(message=>({...message,content_blocks:message.content_blocks.filter(block=>{if(block.kind!=="planning_draft")return true;const key=`${block.draft_id}:${block.draft_version}`;if(seenDrafts.has(key))return false;seenDrafts.add(key);return true;})})).filter(message=>message.content_blocks.length);
  const visibleMessages = collapseProposalBlocks(deduped);
  const showStarter = visibleMessages.length === 0 && !draft;
  const { viewportRef, contentRef, showJump, jumpToBottom } = useStickyTranscriptScroll(!showStarter, positions, scope);
  const entries = groupConsecutiveActivities(visibleMessages);
  const turnStarts = resolveTurnStartTimes(entries);
  const latestTeamVersions = latestRecommendationVersions(visibleMessages);
  const starterCards: { icon: AssistantIconName; tone: string; tag: string; title: string; desc: string; prompt: string }[] = canManage
    ? [
      { icon: "projects", tone: "info", tag: t("starter.manager.planTag"), title: t("starter.manager.planTitle"), desc: t("starter.manager.planDesc"), prompt: t("starter.manager.planPrompt") },
      { icon: "people", tone: "success", tag: t("starter.manager.teamTag"), title: t("starter.manager.teamTitle"), desc: t("starter.manager.teamDesc"), prompt: t("starter.manager.teamPrompt") },
      { icon: "warning", tone: "warn", tag: t("starter.manager.riskTag"), title: t("starter.manager.riskTitle"), desc: t("starter.manager.riskDesc"), prompt: t("starter.manager.riskPrompt") },
      { icon: "evaluation", tone: "neutral", tag: t("starter.manager.reportTag"), title: t("starter.manager.reportTitle"), desc: t("starter.manager.reportDesc"), prompt: t("starter.manager.reportPrompt") },
    ]
    : [
      { icon: "tasks", tone: "info", tag: t("starter.employee.tasksTag"), title: t("starter.employee.tasksTitle"), desc: t("starter.employee.tasksDesc"), prompt: t("starter.employee.tasksPrompt") },
      { icon: "edit", tone: "success", tag: t("starter.employee.updateTag"), title: t("starter.employee.updateTitle"), desc: t("starter.employee.updateDesc"), prompt: t("starter.employee.updatePrompt") },
      { icon: "warning", tone: "warn", tag: t("starter.employee.blockerTag"), title: t("starter.employee.blockerTitle"), desc: t("starter.employee.blockerDesc"), prompt: t("starter.employee.blockerPrompt") },
      { icon: "search", tone: "neutral", tag: t("starter.employee.researchTag"), title: t("starter.employee.researchTitle"), desc: t("starter.employee.researchDesc"), prompt: t("starter.employee.researchPrompt") },
    ];
  return <div className="assistant-transcript-region">
    <div className="assistant-transcript" ref={viewportRef}>
    <div className="assistant-transcript-content" ref={contentRef}>
    <div className="sr-only" role="status">
      {latestCanonicalMessageId ? <span key={latestCanonicalMessageId}>{t("markdown.responseReady")}</span> : null}
    </div>
    {showStarter ? <div className="assistant-empty">
      <div className="assistant-empty-mark" aria-hidden="true">
        <WorkAgentiveMark size={28} />
      </div>
      <h2>{t("empty.title")}</h2>
      <p>{t("empty.description")}</p>
      {onSelectPrompt ? <div className="assistant-starter-grid">
        {starterCards.map((card) => (
          <button
            key={card.icon}
            type="button"
            className="assistant-starter-card"
            onClick={() => onSelectPrompt(card.prompt)}
          >
            <span className="assistant-starter-top">
              <span className={`assistant-starter-tag tone-${card.tone}`}><AssistantIcon name={card.icon} />{card.tag}</span>
              <span className="assistant-starter-arrow" aria-hidden="true">↗</span>
            </span>
            <strong>{card.title}</strong>
            <span className="assistant-starter-desc">{card.desc}</span>
          </button>
        ))}
      </div> : null}
    </div> : null}
    {[...entries.map((entry, index) => {
      if (entry.kind === "activity_group") {
        const isActive = isActivityRunning(entry.blocks);
        const hasLaterResponseInTurn = hasFollowingResponseInTurn(entries, index);
        const turnStartIso = turnStarts[index] ?? entry.startedAt;
        const durationMs = !isActive && !hasLaterResponseInTurn
          ? computeDurationMs(turnStartIso, entry.endedAt)
          : null;
        return <article className="assistant-message role-assistant" data-side="left" key={entry.id}>
          <MessageHeader
            role="ASSISTANT"
            roleLabel={t("role.assistant")}
            timestampIso={entry.endedAt}
            turnStartIso={turnStartIso}
            durationMs={durationMs}
            live={isActive && !hasLaterResponseInTurn}
          />
          <div className="assistant-message-content">
            <ActivityBlock block={entry.blocks[0]} groupedBlocks={entry.blocks} />
          </div>
        </article>;
      }
      const isUser = entry.message.role === "USER";
      const turnStartIso = turnStarts[index];
      const durationMs = isUser ? null : computeDurationMs(turnStartIso, entry.message.created_at);
      const messageContent = (
        <MessageContent
          blocks={entry.message.content_blocks.map((block, index) => ({ index, block }))}
          markdown={entry.message.role === "ASSISTANT"}
          renderBlock={(block, blockIndex) => <BlockView
            key={`${entry.message.id}-${blockIndex}`}
            block={block}
            taskView={entry.message.task_view}
            role={entry.message.role}
            canManage={canManage}
            onEdit={onEdit}
            onRevise={onRevise}
            onApprove={onApprove}
            onReject={onReject}
            onTeamRevise={onTeamRevise}
            onTeamManualRevise={onTeamManualRevise}
            onTeamDecide={onTeamDecide}
            latestTeamVersions={latestTeamVersions}
            onContinueManually={onContinueManually}
            onDraftAction={onDraftAction}
          />}
        />
      );
      const useCompactComparison =
        entry.message.role === "ASSISTANT" &&
        canManage &&
        entry.message.content_blocks.every(block => block.kind === "text") &&
        Boolean(multiOptionComparison(entry.message));
      return <article className={`assistant-message role-${entry.message.role.toLowerCase()}`} data-message-id={entry.message.id} data-side={isUser ? "right" : "left"} key={responseKeys?.get(entry.message.id) ?? entry.message.id}>
        <MessageHeader
          role={entry.message.role}
          roleLabel={isUser ? t("role.you") : t("role.assistant")}
          timestampIso={entry.message.created_at}
          turnStartIso={turnStartIso}
          durationMs={durationMs}
          live={false}
        />
        <div className="assistant-message-content">
          {useCompactComparison ? (
            <PanelBoundary fallback={messageContent}>
              <WorkloadPanel
                message={entry.message}
                actions={reviewActions}
                showLead
              />
            </PanelBoundary>
          ) : <>
            {messageContent}
            {entry.message.role === "ASSISTANT" && canManage &&
              <WorkloadPanel message={entry.message} actions={entry.message.reassignment ? undefined : reviewActions} />}
          </>}
          {entry.message.role === "ASSISTANT" && canManage && entry.message.current_workload &&
            <PanelBoundary fallback={null}>
              <CurrentWorkloadPanel view={entry.message.current_workload} layout={entry.message.workload_layout} />
            </PanelBoundary>}
          {!isUser && canManage && entry.message.reassignment && onDecideReassignment &&
            <WeekMoveCard key={entry.message.reassignment.id} card={entry.message.reassignment} decide={onDecideReassignment} />}
          {entry.message.role === "ASSISTANT" && canManage && entry.message.schedule_preview && !entry.message.week_move &&
            <SchedulePanel layout={entry.message.schedule_layout} preview={entry.message.schedule_preview} onDraft={onSelectPrompt} />}
          {!isUser && canManage && entry.message.week_move && onDecideWeekMove &&
            <WeekMoveCard key={entry.message.week_move.id} card={entry.message.week_move} decide={onDecideWeekMove} />}
        </div>
      </article>;
    }),
    draft ? (
      <article className="assistant-message role-assistant" data-side="left" key={answerPreviewKey(draft)}>
        <header className="assistant-message-header">
          <p className="assistant-message-role"><WorkAgentiveMark size={19} />{t("role.assistant")}</p>
          <span className="assistant-message-meta" role="status">{t("markdown.verifyingDraft")}</span>
        </header>
        <div className="assistant-message-content">
          <MessageContent
            blocks={draft.blocks.map(({ index, text }) => ({ index, block: { kind: "text", text } }))}
            preview
          />
        </div>
      </article>
    ) : null]}
    </div>
    </div>
    {showJump ? <button type="button" className="assistant-jump-to-bottom" aria-label={t("markdown.jumpToLatest")} onClick={jumpToBottom}>↓</button> : null}
  </div>;
}

function MessageHeader({
  role,
  roleLabel,
  timestampIso,
  turnStartIso,
  durationMs,
  live,
}: {
  role: AssistantMessage["role"];
  roleLabel: string;
  timestampIso: string;
  turnStartIso: string | null;
  durationMs: number | null;
  live: boolean;
}) {
  const t = useTranslations("assistant.timing");
  const locale = useLocale();
  const [nowMs, setNowMs] = useState<number>(() => Date.now());

  useEffect(() => {
    if (!live) return;
    const timer = window.setInterval(() => setNowMs(Date.now()), 100);
    return () => window.clearInterval(timer);
  }, [live]);

  const clock = formatMessageClock(timestampIso, locale);
  const fullTimestamp = formatFullTimestamp(timestampIso, locale) ?? undefined;
  const isUser = role === "USER";

  const liveStartMs = live ? parseTimestampMs(turnStartIso ?? timestampIso) : null;
  const liveElapsedMs = liveStartMs !== null ? Math.max(0, nowMs - liveStartMs) : null;
  const workedText = !isUser
    ? live && liveElapsedMs !== null
      ? t("workingFor", { duration: formatWorkedDuration(liveElapsedMs) })
      : durationMs !== null
        ? t("workedFor", { duration: formatWorkedDuration(durationMs) })
        : null
    : null;

  return (
    <div className="assistant-message-header">
      <p className="assistant-message-role">{role === "ASSISTANT" && <WorkAgentiveMark size={19} />}{roleLabel}</p>
      {workedText || clock ? (
        <span className={`assistant-message-meta ${live ? "is-live" : ""}`}>
          {workedText ? <span className="assistant-worked-duration">{workedText}</span> : null}
          {workedText && clock ? (
            <span className="assistant-meta-sep" aria-hidden="true">-</span>
          ) : null}
          {clock ? (
            <time className="assistant-message-time" dateTime={timestampIso} title={fullTimestamp}>
              {clock}
            </time>
          ) : null}
        </span>
      ) : null}
    </div>
  );
}

function resolveTurnStartTimes(entries: TranscriptEntry[]): Array<string | null> {
  let activeTurnStart: string | null = null;
  return entries.map((entry) => {
    if (entry.kind === "message" && entry.message.role === "USER") {
      activeTurnStart = entry.message.created_at;
      return entry.message.created_at;
    }
    if (entry.kind === "activity_group") {
      if (activeTurnStart === null) activeTurnStart = entry.startedAt;
      return activeTurnStart;
    }
    return activeTurnStart;
  });
}

function isActivityRunning(blocks: ActivityBlockData[]): boolean {
  if (blocks.some((block) => block.status === "FAILED")) return false;
  return blocks.some((block) => block.status === "RUNNING" || block.status === "PENDING");
}

function hasFollowingResponseInTurn(entries: TranscriptEntry[], index: number): boolean {
  for (let nextIndex = index + 1; nextIndex < entries.length; nextIndex += 1) {
    const candidate = entries[nextIndex];
    if (candidate.kind === "message" && candidate.message.role === "USER") return false;
    if (candidate.kind === "message" && candidate.message.role !== "USER") return true;
  }
  return false;
}

function latestRecommendationVersions(messages: AssistantMessage[]) {
  const versions = new Map<string, number>();
  for (const message of messages) for (const block of message.content_blocks) {
    if (block.kind === "team_recommendation") {
      versions.set(block.recommendation_id, Math.max(versions.get(block.recommendation_id) ?? 0, block.recommendation_version));
    }
  }
  return versions;
}

function collapseProposalBlocks(messages: AssistantMessage[]): AssistantMessage[] {
  const originalLocations = new Map<string, string>();
  const latestBlocks = new Map<string, ProposalBlock>();
  const decisions = new Map<string, string>();
  for (const message of messages) {
    message.content_blocks.forEach((block, index) => {
      if (block.kind === "decision_result" && block.decision !== "UNKNOWN") {
        decisions.set(`${block.proposal_id}:${block.proposal_version}`, block.decision);
      }
      if (block.kind === "proposal") {
        const versionKey = `${block.proposal_id}:${block.proposal_version}`;
        if (!originalLocations.has(versionKey)) {
          originalLocations.set(versionKey, `${message.id}:${index}`);
        }
        latestBlocks.set(versionKey, block);
      }
    });
  }

  for (const [key, decision] of decisions) {
    const proposal = latestBlocks.get(key);
    if (proposal) latestBlocks.set(key, { ...proposal, read_only: true, state: decision });
  }

  return messages.flatMap((message) => {
    const contentBlocks: AssistantBlock[] = [];
    message.content_blocks.forEach((block, index) => {
      if (block.kind !== "proposal") {
        contentBlocks.push(block);
        return;
      }
      const versionKey = `${block.proposal_id}:${block.proposal_version}`;
      const isOriginalLocation = originalLocations.get(versionKey) === `${message.id}:${index}`;
      if (isOriginalLocation) contentBlocks.push(latestBlocks.get(versionKey) ?? block);
    });
    return contentBlocks.length > 0 ? [{ ...message, content_blocks: contentBlocks }] : [];
  });
}

function groupConsecutiveActivities(messages: AssistantMessage[]): TranscriptEntry[] {
  const entries: TranscriptEntry[] = [];
  const workflowGroups = new Map<string, Extract<TranscriptEntry, { kind: "activity_group" }>>();

  for (const message of messages) {
    const blocks = activityBlocksFrom(message);
    if (blocks === null) {
      entries.push({ kind: "message", message });
      continue;
    }

    const workflowRunId = sharedWorkflowRunId(blocks);
    const workflowGroup = workflowRunId ? workflowGroups.get(workflowRunId) : undefined;
    if (workflowGroup) {
      workflowGroup.blocks.push(...blocks);
      workflowGroup.endedAt = message.created_at;
      continue;
    }

    const previous = entries.at(-1);
    if (!workflowRunId && previous?.kind === "activity_group") {
      previous.blocks.push(...blocks);
      previous.endedAt = message.created_at;
      continue;
    }

    const group: Extract<TranscriptEntry, { kind: "activity_group" }> = {
      kind: "activity_group",
      id: message.id,
      blocks: [...blocks],
      startedAt: message.created_at,
      endedAt: message.created_at,
    };
    entries.push(group);
    if (workflowRunId) workflowGroups.set(workflowRunId, group);
  }

  return entries;
}

function activityBlocksFrom(message: AssistantMessage): ActivityBlockData[] | null {
  if (message.role !== "ASSISTANT" || message.content_blocks.length === 0) return null;
  if (!message.content_blocks.every((block) => block.kind === "activity")) return null;
  return message.content_blocks as ActivityBlockData[];
}

function sharedWorkflowRunId(blocks: ActivityBlockData[]): string | null {
  const workflowRunIds = new Set(blocks.flatMap((block) =>
    block.workflow_run_id ? [block.workflow_run_id] : []));
  return workflowRunIds.size === 1 && blocks.every((block) => block.workflow_run_id)
    ? [...workflowRunIds][0]
    : null;
}

function BlockView({ block, taskView, role, canManage, onEdit, onRevise, onApprove, onReject, onTeamRevise, onTeamManualRevise, onTeamDecide, latestTeamVersions, onContinueManually, onDraftAction }: {
  block: AssistantBlock;
  taskView?: AssistantMessage["task_view"];
  role: AssistantMessage["role"];
  canManage: boolean;
  onEdit: (block: ProposalBlock, content: ProposalContent) => Promise<boolean>;
  onRevise: (block: ProposalBlock, instruction: string) => void;
  onApprove: (block: ProposalBlock) => void;
  onReject: (block: ProposalBlock) => void;
  onTeamRevise?: (block: TeamRecommendationBlockData) => void;
  onTeamManualRevise?: (recommendation: RecommendationVersion, overrides: CandidateOverrideInput[]) => Promise<RecommendationVersion | null>;
  onTeamDecide?: (recommendation: RecommendationVersion, action: "approve" | "reject", reason: string | null) => Promise<RecommendationVersion | null>;
  latestTeamVersions: Map<string, number>;
  onContinueManually?: () => void;
  onDraftAction?: PlanningDraftActionHandler;
}) {
  const t = useTranslations("assistant");
  switch (block.kind) {
    case "report":
    case "project_status": return <ReportBlock block={block} canManage={canManage}/>;
    case "daily_summary": return canManage ? <DailySummaryBlock block={block}/> : null;
    case "text": return role === "ASSISTANT" ? <MarkdownContent text={block.text} /> : <p>{block.text}</p>;
    case "activity": return <ActivityBlock block={block} />;
    case "retrieval_answer": return <RetrievalAnswerBlock block={block}/>;
    case "work_evidence": return <WorkEvidenceBlock block={block} view={taskView} markdown={role === "ASSISTANT"} />;
    case "question": return role === "ASSISTANT" ? <MarkdownContent text={block.question} /> : <p>{block.question}</p>;
    case "capability_unavailable": return <UnavailableBlock block={block} />;
    case "planning_draft": return <PlanningDraftBlock block={block} canManage={canManage} onAction={onDraftAction}/>;
    case "planning_run": return <section className="assistant-block assistant-activity"><p>{t("planning.status", { status: block.status })}</p></section>;
    case "proposal": return <PlanningBlock block={block} canManage={canManage} onEdit={onEdit} onRevise={onRevise} onApprove={onApprove} onReject={onReject} onDraftAction={onDraftAction} />;
    case "decision_result": return <section className="assistant-block assistant-decision" role="status"><h3>{t("decision.title")}</h3><p>{t(`decision.${block.decision}`)} · v{block.proposal_version}</p></section>;
    case "team_recommendation": return <TeamRecommendationBlock
      block={block}
      canManage={canManage}
      isLatest={latestTeamVersions.get(block.recommendation_id) === block.recommendation_version}
      onRequestRevision={onTeamRevise ?? (() => undefined)}
      onManualRevise={onTeamManualRevise ?? (async () => null)}
      onDecide={onTeamDecide ?? (async () => null)}
      onOpenTeam={onContinueManually ? () => onContinueManually() : undefined}
    />;
    case "team_decision_result": return <TeamDecisionBlock block={block} />;
    case "risk": return <RiskBlock block={block} />;
    case "daily_update": return <DailyUpdateBlock block={block} />;
    case "assignment_result": return <AssignmentResultBlock block={block} />;
    case "safe_error": return <SafeErrorBlock block={block} onContinueManually={onContinueManually} />;
  }
}
