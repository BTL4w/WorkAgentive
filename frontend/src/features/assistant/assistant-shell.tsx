"use client";

import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useLocale, useTranslations } from "next-intl";
import { useCallback, useEffect, useLayoutEffect, useRef, useState, type ComponentProps, type ReactNode } from "react";

import { decideApproval, editProposal } from "@/features/ai-proposals/api";
import type { ProposalContent } from "@/features/ai-proposals/contracts";
import { decideRecommendation, recordRecommendationFeedback, reviseRecommendation } from "@/features/project-team/api";
import type { CandidateOverrideInput, RecommendationVersion } from "@/features/project-team/contracts";
import type { MeResponse } from "@/shared/api/contracts";
import { admissionErrorMessage, ApiError, isDefinitiveMutationRejection } from "@/shared/api/client";
import { navigateWorkspace } from "@/shared/navigation/workspace-location";
import { ThemeToggle } from "@/shared/theme/theme-toggle";

import { assistantKeys, prepareWorkloadReview, decideWorkloadReview, createConversation, decideReassignment, decideWeekMove, getConversation, listConversations, manageConversation, postAssistantMessage } from "./api";
import { LocalAgyContext } from "./local-agy-context";
import { Composer } from "./composer";
import { ConversationList, mobileNavigationQuery, type AssistantNavigationSection } from "./conversation-list";
import type { AssistantBlock, AssistantConversation, ConversationSnapshot, PlanningDraftAction, PostMessageInput } from "./contracts";
import { connectAssistantEvents } from "./event-source";
import type { ReadingPosition } from "./use-sticky-transcript-scroll";
import { Transcript } from "./transcript";
import { answerPreviewKey, useAnswerPreview, type AnswerPreviewDraft } from "./use-answer-preview";

type ProposalBlock = Extract<AssistantBlock, { kind: "proposal" }>;
type TeamRecommendationBlock = Extract<AssistantBlock, { kind: "team_recommendation" }>;
type Attempt = { fingerprint: string; key: string };
type Connection = { close(): void };
type ConnectEvents = (options: Parameters<typeof connectAssistantEvents>[0]) => Connection;

function nextKey() { return globalThis.crypto?.randomUUID?.() ?? `${Date.now()}-${Math.random()}`; }
function syncConversationLocation(conversationId: string | null) {
  navigateWorkspace(null, conversationId);
}
function retryTransientQuery(failureCount: number, caught: Error) {
  return failureCount < 1 && (!(caught instanceof ApiError) || caught.status >= 500);
}
function useAttempt() {
  const current = useRef<Attempt | null>(null);
  return {
    key(payload: unknown) {
      const fingerprint = JSON.stringify(payload);
      if (current.current?.fingerprint !== fingerprint) current.current = { fingerprint, key: nextKey() };
      return current.current.key;
    },
    reset() { current.current = null; },
  };
}

export function AssistantShell({
  actor,
  initialConversationId = null,
  conversationId,
  activeSection = "assistant",
  workspaceName,
  workspaceTitle,
  workspaceContent,
  workspaceListId,
  showingTask = false,
  accountAction,
  onOpenAssistant,
  onContinueManually,
  onOpenProjects,
  onOpenMyTasks,
  onOpenPeopleCapacity,
  onOpenEvaluations,
  onAssignTask,
  isLoggingOut = false,
  logoutError = false,
  onLogout,
  connectEvents = connectAssistantEvents,
}: {
  actor: MeResponse;
  initialConversationId?: string | null;
  conversationId?: string | null;
  activeSection?: AssistantNavigationSection;
  workspaceName?: string;
  workspaceTitle?: string;
  workspaceContent?: ReactNode;
  workspaceListId?: string;
  showingTask?: boolean;
  accountAction?: ReactNode;
  onOpenAssistant?: () => void;
  onContinueManually?: () => void;
  onOpenProjects?: () => void;
  onOpenMyTasks?: () => void;
  onOpenPeopleCapacity?: () => void;
  onOpenEvaluations?: () => void;
  onAssignTask?: () => void;
  isLoggingOut?: boolean;
  logoutError?: boolean;
  onLogout?: () => void | Promise<void>;
  connectEvents?: ConnectEvents;
}) {
  const t = useTranslations("assistant");
  const admissionText = useTranslations("common.error");
  const locale = useLocale() as "vi" | "en";
  const queryClient = useQueryClient();
  const organizationId = actor.membership.organization_id;
  const membershipId = actor.membership.id;
  const canManage = actor.membership.role !== "EMPLOYEE";
  const assistantActive = activeSection === "assistant";
  const [selectedId, setSelectedId] = useState<string | null>(initialConversationId);
  const [newConversation, setNewConversation] = useState(false);
  const [mobile, setMobile] = useState(() =>
    typeof window !== "undefined" && Boolean(window.matchMedia?.(mobileNavigationQuery).matches),
  );
  const [drawerOpen, setDrawerOpen] = useState(false);
  const [railOnly, setRailOnly] = useState(false);
  const collapsed = mobile ? !drawerOpen : railOnly;
  const toggleSidebar = useCallback(() => {
    if (mobile) setDrawerOpen((open) => !open);
    else setRailOnly((value) => !value);
  }, [mobile]);
  useEffect(() => {
    const media = window.matchMedia?.(mobileNavigationQuery);
    if (!media) return;
    function resize(event: MediaQueryListEvent) {
      setDrawerOpen(false);
      setMobile(event.matches);
    }
    media.addEventListener("change", resize);
    return () => media.removeEventListener("change", resize);
  }, []);

  const workspaceViewport = useRef<HTMLDivElement>(null);
  const listPosition = useRef(0);
  useLayoutEffect(() => {
    listPosition.current = 0;
  }, [activeSection, workspaceListId]);
  useLayoutEffect(() => {
    const viewport = workspaceViewport.current;
    if (viewport) viewport.scrollTop = showingTask ? 0 : listPosition.current;
  }, [activeSection, workspaceListId, showingTask]);
  const [positions] = useState(() => new Map<string, ReadingPosition>());
  const [drafts, setDrafts] = useState<Record<string, { text: string; target?: TeamRecommendationBlock }>>({});
  const [focusSignal, setFocusSignal] = useState(0);
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const [teamFeedbackWarning, setTeamFeedbackWarning] = useState(false);
  const createAttempt = useAttempt();
  const messageAttempt = useAttempt();
  const editAttempt = useAttempt();
  const decisionAttempt = useAttempt();
  const teamMutationAttempt = useAttempt();
  const conversationAttempts = useRef(new Map<string, { conversation: AssistantConversation; key: string }>());

  const conversationsKey = assistantKeys.conversations(organizationId, membershipId);
  const conversations = useQuery({
    queryKey: conversationsKey,
    queryFn: listConversations,
    refetchInterval: (query) => query.state.data?.some((item) =>
      item.title === null && item.last_message_sequence > 0
      && Date.now() - Date.parse(item.updated_at) < 60000,
    ) ? 5000 : false,
    retry: retryTransientQuery,
    retryDelay: 100,
  });
  const activeConversationId = conversationId !== undefined ? conversationId
    : newConversation ? null : selectedId ?? conversations.data?.[0]?.id ?? null;
  const resolvingSelection = conversationId === undefined && !newConversation && !selectedId && conversations.isPending;
  const scopeFor = (id: string | null) => JSON.stringify([organizationId, membershipId, id]);
  const conversationScope = scopeFor(activeConversationId);
  const composerDraft = drafts[conversationScope];
  const message = composerDraft?.text ?? "";
  const teamRevisionTarget = composerDraft?.target;
  function setMessage(text: string, target = teamRevisionTarget) {
    setDrafts((previous) => ({ ...previous, [conversationScope]: { text, target } }));
  }
  const currentTitle = conversations.data?.find((item) => item.id === activeConversationId)?.title;
  const { draft, ingest: ingestPreview, clear: clearPreview } = useAnswerPreview(
    conversationScope, assistantActive ? activeConversationId : null,
  );
  const snapshotKey = activeConversationId ? assistantKeys.conversation(organizationId, membershipId, activeConversationId) : null;
  const includeTaskView = process.env.NEXT_PUBLIC_GENERATIVE_UI_WORK === "true";
  const snapshot = useQuery({
    gcTime: includeTaskView ? 0 : undefined,
    queryKey: snapshotKey ?? [...assistantKeys.scope(organizationId, membershipId), "new"],
    queryFn: () => getConversation(activeConversationId as string, {
      includeTaskView,
      includeResponseRefs: true,
      includeContextUsage: true,
      includeWeekMoves: true,
      includeReassignments: true,
    }).then((result) => result.data),
    enabled: assistantActive && activeConversationId !== null,
    staleTime: 0,
    refetchOnMount: "always",
    retry: retryTransientQuery,
    retryDelay: 100,
  });
  const projectedSequence = snapshot.data?.conversation.last_event_sequence ?? 0;
  useEffect(() => {
    const current = snapshot.data?.conversation;
    if (!current) return;
    queryClient.setQueryData<AssistantConversation[]>(assistantKeys.conversations(organizationId, membershipId), (items) =>
      items?.map((item) => item.id === current.id && current.version >= item.version
        ? { ...item, ...current } : item),
    );
  }, [snapshot.data?.conversation, queryClient, organizationId, membershipId]);
  const projectedSequenceRef = useRef(projectedSequence);
  useEffect(() => {
    projectedSequenceRef.current = projectedSequence;
    void queryClient.invalidateQueries({ queryKey: ["work", organizationId, membershipId, "planning-draft"] });
  }, [projectedSequence, queryClient, organizationId, membershipId]);
  useEffect(() => {
    if (!assistantActive || !activeConversationId) return;
    const connection = connectEvents({
      conversationId: activeConversationId,
      initialSequence: projectedSequenceRef.current,
      onPreview: ingestPreview,
      onStatus: (status) => { if (status === "reconnecting") clearPreview(); },
      onSequence: () => void queryClient.invalidateQueries({ queryKey: assistantKeys.conversation(organizationId, membershipId, activeConversationId) }),
      onPoll: () => void queryClient.invalidateQueries({ queryKey: assistantKeys.conversation(organizationId, membershipId, activeConversationId) }),
    });
    return () => connection.close();
  }, [activeConversationId, assistantActive, clearPreview, connectEvents, ingestPreview, membershipId, organizationId, queryClient]);

  const orderedMessages = snapshot.data?.messages.toSorted((left, right) => right.sequence - left.sequence) ?? [];
  const latestUserSequence = orderedMessages.find((item) => item.role === "USER")?.sequence ?? 0;
  const questionMessage = orderedMessages.find((item) =>
    item.role === "ASSISTANT"
    && item.sequence > latestUserSequence
    && item.content_blocks.some((block) => block.kind === "question"),
  );
  const latestQuestion = questionMessage?.content_blocks.find(
    (block): block is Extract<AssistantBlock, { kind: "question" }> => block.kind === "question",
  );

  async function send(input: PostMessageInput, version?: number, fromComposer = false) {
    if (submitting) return false;
    setSubmitting(true); setError(null);
    try {
      let conversationId = activeConversationId;
      if (!conversationId) {
        const created = await createConversation({ locale, title: null }, createAttempt.key({ locale, title: null }));
        createAttempt.reset();
        conversationId = created.data.id;
        const createdScope = scopeFor(conversationId);
        setDrafts((previous) => {
          if (!previous[conversationScope]) return previous;
          const next = { ...previous, [createdScope]: previous[conversationScope] };
          delete next[conversationScope];
          return next;
        });
        setSelectedId(conversationId); setNewConversation(false);
        syncConversationLocation(conversationId);
        await queryClient.invalidateQueries({ queryKey: conversationsKey });
      }
      await postAssistantMessage(conversationId, input, messageAttempt.key({ conversationId, input, version }), version);
      messageAttempt.reset();
      if (fromComposer) {
        const sentScope = scopeFor(conversationId);
        setDrafts((previous) => {
          if (previous[sentScope] !== composerDraft) return previous;
          const next = { ...previous };
          delete next[sentScope];
          return next;
        });
      }
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: assistantKeys.conversation(organizationId, membershipId, conversationId) }),
        queryClient.invalidateQueries({ queryKey: conversationsKey }),
      ]);
      return true;
    } catch (caught) {
      setError(caught);
      if (isDefinitiveMutationRejection(caught)) messageAttempt.reset();
      if (caught instanceof ApiError && caught.code === "RESOURCE_VERSION_MISMATCH") {
        const action = input.card_action;
        if (action && "draft_id" in action) {
          await queryClient.invalidateQueries({ queryKey: ["work", organizationId, membershipId, "planning-draft", action.draft_id] });
        }
        await snapshot.refetch();
      }
      return false;
    } finally { setSubmitting(false); }
  }

  function submitComposer() {
    const normalized = message.trim();
    if (!normalized) return;
    if (teamRevisionTarget) {
      const target = teamRevisionTarget;
      void send({ message: normalized, locale, card_action: {
        kind: "TEAM_REVISE",
        recommendation_id: target.recommendation_id,
        recommendation_version: target.recommendation_version,
      } }, target.recommendation_version, true);
      return;
    }
    const workflowRunId = latestQuestion?.response_context.workflow_run_id;
    const workflowRunVersion = latestQuestion?.response_context.workflow_run_version;
    if (typeof workflowRunId === "string" && typeof workflowRunVersion === "number") {
      void send({
        message: normalized,
        locale,
        card_action: { kind: "PLANNING_INPUT", schema_version: "2.0", workflow_run_id: workflowRunId },
      }, workflowRunVersion, true);
      return;
    }
    const cardAction = typeof workflowRunId === "string" && latestQuestion?.response_context.progressive !== true ? { kind: "PLANNING_INPUT" as const, workflow_run_id: workflowRunId } : undefined;
    void send({ message: normalized, locale, ...(cardAction ? { card_action: cardAction } : {}) }, undefined, true);
  }

  async function saveEdit(block: ProposalBlock, content: ProposalContent): Promise<boolean> {
    if (submitting) return false;
    const payload = { proposalId: block.proposal_id, version: block.proposal_version, content };
    setSubmitting(true); setError(null);
    try {
      await editProposal(block.proposal_id, content, block.proposal_version, editAttempt.key(payload));
      editAttempt.reset(); await snapshot.refetch();
      return true;
    } catch (caught) {
      setError(caught); if (isDefinitiveMutationRejection(caught)) editAttempt.reset();
      if (caught instanceof ApiError && ["RESOURCE_VERSION_MISMATCH", "PROPOSAL_STALE"].includes(caught.code)) await snapshot.refetch();
      return false;
    } finally { setSubmitting(false); }
  }
  function actOnDraft(action: PlanningDraftAction, instruction?: string) {
    const message = action.kind === "PLANNING_DRAFT_PREPARE"
      ? t("draft.prepareMessage", { date: action.anchor_date })
      : instruction?.trim();
    if (message) void send({ message, locale, card_action: action }, action.draft_version);
  }

  function revise(block: ProposalBlock, instruction: string) {
    void send({ message: instruction, locale, card_action: { kind: "PLANNING_REVISE", workflow_run_id: block.workflow_run_id, proposal_id: block.proposal_id } }, block.proposal_version);
  }
  async function decide(block: ProposalBlock, decision: "APPROVE" | "REJECT") {
    if (!block.approval_id || submitting) return;
    const payload = { approvalId: block.approval_id, decision, version: block.proposal_version };
    setSubmitting(true); setError(null);
    try {
      await decideApproval(block.approval_id, decision, block.proposal_version, null, decisionAttempt.key(payload));
      decisionAttempt.reset();
      if (decision === "APPROVE") {
        await queryClient.invalidateQueries({ queryKey: ["work", organizationId, membershipId] });
      }
      await snapshot.refetch();
    } catch (caught) {
      setError(caught); if (isDefinitiveMutationRejection(caught)) decisionAttempt.reset();
      if (caught instanceof ApiError && ["RESOURCE_VERSION_MISMATCH", "PROPOSAL_STALE", "APPROVAL_STATE_CONFLICT"].includes(caught.code)) await snapshot.refetch();
    } finally { setSubmitting(false); }
  }

  async function reviseTeam(base: RecommendationVersion, overrides: CandidateOverrideInput[]) {
    const payload = { recommendationId: base.recommendation_id, version: base.version, overrides };
    setSubmitting(true); setError(null); setTeamFeedbackWarning(false);
    try {
      const result = await reviseRecommendation(base.recommendation_id, overrides, base.version, teamMutationAttempt.key(payload));
      teamMutationAttempt.reset();
      const comment = overrides.map((override) => override.override_reason?.trim()).filter(Boolean).join("; ");
      try {
        await recordRecommendationFeedback(base.recommendation_id, result.data.version, "override", comment, teamMutationAttempt.key({ ...payload, action: "feedback", version: result.data.version, comment }));
        teamMutationAttempt.reset();
      } catch (caught) {
        if (isDefinitiveMutationRejection(caught)) teamMutationAttempt.reset();
        setTeamFeedbackWarning(true);
      }
      await snapshot.refetch();
      return result.data;
    } catch (caught) {
      setError(caught); if (isDefinitiveMutationRejection(caught)) teamMutationAttempt.reset();
      if (caught instanceof ApiError && caught.code === "RESOURCE_VERSION_MISMATCH") await snapshot.refetch();
      return null;
    } finally { setSubmitting(false); }
  }

  async function decideTeam(base: RecommendationVersion, action: "approve" | "reject", reason: string | null) {
    const payload = { recommendationId: base.recommendation_id, version: base.version, action, reason };
    setSubmitting(true); setError(null); setTeamFeedbackWarning(false);
    try {
      const result = await decideRecommendation(base.recommendation_id, base.version, action, reason, teamMutationAttempt.key(payload));
      teamMutationAttempt.reset();
      try {
        await recordRecommendationFeedback(base.recommendation_id, base.version, action === "approve" ? "accept" : "reject", reason ?? "", teamMutationAttempt.key({ ...payload, action: "feedback" }));
        teamMutationAttempt.reset();
      } catch (caught) {
        if (isDefinitiveMutationRejection(caught)) teamMutationAttempt.reset();
        setTeamFeedbackWarning(true);
      }
      await queryClient.invalidateQueries({ queryKey: ["projectTeam"] });
      await snapshot.refetch();
      return result.data;
    } catch (caught) {
      setError(caught); if (isDefinitiveMutationRejection(caught)) teamMutationAttempt.reset();
      if (caught instanceof ApiError && caught.code === "RESOURCE_VERSION_MISMATCH") await snapshot.refetch();
      return null;
    } finally { setSubmitting(false); }
  }

  const visibleError = error ?? snapshot.error ?? conversations.error;

  return <section className={`assistant-shell ${collapsed ? "is-sidebar-collapsed" : ""} ${assistantActive ? "" : "has-workspace-pane"}`} aria-labelledby={assistantActive ? "assistant-title" : "workspace-title"}>
    <ConversationList
      actor={actor}
      conversations={conversations.data ?? []}
      selectedId={activeConversationId}
      onManage={async (conversation, change) => {
        const fingerprint = JSON.stringify({ id: conversation.id, change });
        const pending = conversationAttempts.current.get(fingerprint) ?? { conversation, key: crypto.randomUUID() };
        conversationAttempts.current.set(fingerprint, pending);
        try {
          await manageConversation(pending.conversation, change, pending.key);
          conversationAttempts.current.delete(fingerprint);
          if (change === "delete") {
            queryClient.setQueryData<AssistantConversation[]>(conversationsKey, (items) => items?.filter((item) => item.id !== conversation.id));
            queryClient.removeQueries({ queryKey: assistantKeys.conversation(organizationId, membershipId, conversation.id) });
            setDrafts((previous) => {
              const next = { ...previous };
              delete next[scopeFor(conversation.id)];
              return next;
            });
            if (activeConversationId === conversation.id) {
              setSelectedId(null); setNewConversation(true); setError(null); navigateWorkspace(null, null, true);
            }
          }
        } catch (error) {
          if (isDefinitiveMutationRejection(error)) conversationAttempts.current.delete(fingerprint);
          throw error;
        } finally {
          await queryClient.invalidateQueries({ queryKey: conversationsKey });
          if (change !== "delete") await queryClient.invalidateQueries({ queryKey: assistantKeys.conversation(organizationId, membershipId, conversation.id) });
        }
      }}
      activeSection={activeSection}
      collapsed={collapsed}
      onSelect={(id) => { setSelectedId(id); setNewConversation(false); setError(null); syncConversationLocation(id); onOpenAssistant?.(); }}
      onNew={() => { setSelectedId(null); setNewConversation(true); setError(null); syncConversationLocation(null); onOpenAssistant?.(); }}
      onToggle={toggleSidebar}
      onOpenProjects={onOpenProjects}
      onOpenMyTasks={onOpenMyTasks}
      onOpenPeopleCapacity={onOpenPeopleCapacity}
      onOpenEvaluations={onOpenEvaluations}
      onAssignTask={onAssignTask}
      workspaceName={workspaceName}
      accountAction={accountAction}
      isLoggingOut={isLoggingOut}
      logoutError={logoutError}
      onLogout={onLogout}
    />
    {assistantActive ? <div className="assistant-main-pane">
        <header className="assistant-header">
          <div className="assistant-header-left">
            <h1 id="assistant-title">{t("title")}</h1>
            {currentTitle ? <span className="assistant-thread-title" title={currentTitle}>{currentTitle}</span> : null}
          </div>
          <div className="assistant-header-right">
            <span className="assistant-governance-pill">
              <span className="assistant-governance-dot" aria-hidden="true" />
              {t("governanceBadge")}
            </span>
            <ThemeToggle />
          </div>
        </header>
        {visibleError ? <div className="assistant-safe-notice" role="alert"><p>{admissionErrorMessage(visibleError, admissionText) ?? t("error.safe")}</p>{visibleError instanceof ApiError && visibleError.requestId ? <p>{t("error.reference", { requestId: visibleError.requestId })}</p> : null}</div> : null}
        {teamFeedbackWarning ? <div className="assistant-safe-notice" role="status"><p>{t("teamRecommendation.feedbackWarning")}</p></div> : null}
        {resolvingSelection || (snapshot.isPending && activeConversationId) ? <p className="px-6 py-4 text-sm text-[var(--chat-muted)]" role="status">{t("loading")}</p> : <ConversationTranscript
          key={conversationScope}
          positions={positions}
          scope={conversationScope}
          snapshot={snapshot.data}
          draft={draft}
          clearPreview={clearPreview}
          fresh={snapshot.isSuccess && snapshot.isFetchedAfterMount && snapshot.fetchStatus === "idle"}
          canManage={canManage}
          onDecideWeekMove={activeConversationId && snapshotKey ? async (id, action) => {
            try {
              const result = await decideWeekMove(activeConversationId, id, action);
              if (result.status === "APPLIED") {
                void queryClient.invalidateQueries({ queryKey: ["work", organizationId, membershipId] });
              }
              if (action === "REVISE" && result.status === "REVISE") {
                setDrafts((previous) => ({
                  ...previous,
                  [conversationScope]: { text: previous[conversationScope]?.text || t("weekMove.edit", { task: result.task, project: result.project }) },
                }));
                setFocusSignal((n) => n + 1);
              }
              return result;
            } finally {
              void queryClient.invalidateQueries({ queryKey: snapshotKey });
            }
          } : undefined}
          reviewActions={activeConversationId && snapshotKey ? {
            async prepare(message, option) {
              try {
                return await prepareWorkloadReview(activeConversationId, message, option);
              } finally {
                void queryClient.invalidateQueries({ queryKey: snapshotKey });
              }
            },
            async decide(id, action) {
              try {
                const result = await decideWorkloadReview(activeConversationId, id, action);
                if (action === "REVISE" && result.status === "REVISE") {
                  setDrafts(previous => ({
                    ...previous,
                    [conversationScope]: { text: previous[conversationScope]?.text ||
                      t("teamBalance.edit", { project: result.project, week: result.week }) },
                  }));
                  setFocusSignal(n => n + 1);
                }
                return result;
              } finally {
                void queryClient.invalidateQueries({ queryKey: snapshotKey });
                if (action === "APPROVE") void queryClient.invalidateQueries({ queryKey: ["work", organizationId, membershipId] });
              }
            },
          } : undefined}
          onDecideReassignment={activeConversationId && snapshotKey ? async (id, action) => {
            try {
              const result = await decideReassignment(activeConversationId, id, action);
              if (result.status === "APPLIED") {
                void queryClient.invalidateQueries({ queryKey: ["work", organizationId, membershipId] });
              }
              if (action === "REVISE" && result.status === "REVISE") {
                setDrafts((previous) => ({
                  ...previous,
                  [conversationScope]: { text: previous[conversationScope]?.text || ("changes" in result
                    ? t("teamBalance.edit", { project: result.project, week: result.week })
                    : "parts" in result ? t("split.edit", { task: result.task, project: result.project, week: result.week })
                    : t("reassignment.edit", { task: result.task_title, project: result.project, week: result.week })) },
                }));
                setFocusSignal((n) => n + 1);
              }
              return result;
            } finally {
              void queryClient.invalidateQueries({ queryKey: snapshotKey });
            }
          } : undefined}
          onDraftAction={actOnDraft}
          onEdit={saveEdit}
          onRevise={revise}
          onApprove={(block) => void decide(block, "APPROVE")}
          onReject={(block) => void decide(block, "REJECT")}
          onTeamRevise={(block) => { setMessage("", block); setError(null); }}
          onTeamManualRevise={reviseTeam}
          onTeamDecide={decideTeam}
          onContinueManually={onContinueManually}
          onSelectPrompt={(prompt) => { setMessage(prompt); setFocusSignal((n) => n + 1); }}
        />}
        {teamRevisionTarget ? <div className="assistant-revision-context" role="status"><span>{t("teamRecommendation.revisionContext", { version: teamRevisionTarget.recommendation_version })}</span><button type="button" onClick={() => setDrafts({ ...drafts, [conversationScope]: { text: message } })}>{t("teamRecommendation.cancelRevision")}</button></div> : null}
        {process.env.NEXT_PUBLIC_LOCAL_AGY_MEMBER === membershipId && !resolvingSelection &&
          <LocalAgyContext key={`local-agy:${conversationScope}`} member={membershipId} value={message}
            onChange={setMessage} disabled={submitting} />}
        {!resolvingSelection && <Composer
          value={message}
          disabled={submitting}
          autoFocus={!mobile && (!activeConversationId || (snapshot.data?.messages.length ?? 0) === 0)}
          focusSignal={focusSignal}
          contextUsage={snapshot.data?.context_usage}
          onChange={setMessage}
          onSubmit={submitComposer}
        />}
      </div> : <div className="assistant-workspace-pane">
        <header className="assistant-workspace-header">
          <div className="assistant-workspace-breadcrumb">
            <p>{workspaceName ?? actor.membership.organization_name}</p>
            <span className="assistant-workspace-sep" aria-hidden="true">/</span>
            <div id="workspace-title">{workspaceTitle}</div>
          </div>
          <ThemeToggle />
        </header>
        <div
          ref={workspaceViewport}
          className="assistant-workspace-content"
          onScroll={(event) => {
            if (!showingTask) listPosition.current = event.currentTarget.scrollTop;
          }}
        >{workspaceContent}</div>
      </div>}
  </section>;
}

function ConversationTranscript({
  snapshot,
  fresh,
  draft,
  clearPreview,
  ...props
}: Omit<ComponentProps<typeof Transcript>, "messages" | "latestCanonicalMessageId" | "draft" | "responseKeys"> & {
  snapshot?: ConversationSnapshot;
  fresh: boolean;
  draft: AnswerPreviewDraft | null;
  clearPreview: (attemptId: string) => void;
}) {
  const [historyThrough, setHistoryThrough] = useState<number | null>(null);
  if (historyThrough === null && fresh && snapshot) {
    setHistoryThrough(snapshot.conversation.last_message_sequence);
  }

  const [responseKeys, setResponseKeys] = useState<ReadonlyMap<string, string>>(() => new Map());
  const draftKey = draft ? answerPreviewKey(draft) : null;
  const resolved = draftKey === null ? undefined : snapshot?.response_refs?.find(
    (ref) => answerPreviewKey(ref) === draftKey,
  );
  const resolvedAttempt = resolved ? draft?.attempt_id : undefined;
  if (resolved && draftKey && !responseKeys.has(resolved.message_id)) {
    setResponseKeys(new Map(responseKeys).set(resolved.message_id, draftKey));
  }
  useEffect(() => {
    if (resolvedAttempt) clearPreview(resolvedAttempt);
  }, [clearPreview, resolvedAttempt]);

  const messages = (snapshot?.messages ?? []).map(message =>
    !fresh && message.task_view ? { ...message, task_view: undefined } : message);
  const latestCanonicalMessageId = messages.findLast((message) =>
    message.role === "ASSISTANT"
    && (responseKeys.has(message.id) || (historyThrough !== null && message.sequence > historyThrough))
    && message.content_blocks.some((block) => block.kind !== "activity"),
  )?.id;
  return <Transcript
    {...props}
    messages={messages}
    latestCanonicalMessageId={latestCanonicalMessageId}
    responseKeys={responseKeys}
    draft={resolved ? null : draft}
  />;
}
