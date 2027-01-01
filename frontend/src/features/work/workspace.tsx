"use client";

import { EvaluationStatus } from "@/features/evaluations/evaluation-status";
import { EvidencePicker } from "@/features/daily-updates/evidence-picker";
import { DailySummaryView } from "@/features/automations/daily-summary-view";
import { DailySummarySettings } from "@/features/automations/daily-summary-settings";
import { OpenRiskTask } from "../risk/open-task";
import { ProjectViews } from "./project-views";
import { targets, canMove } from "./project-model";
import { RiskPanel } from "@/features/risk/risk-panel";
import { NotificationList } from "@/features/risk/notification-list";
import { ReportPanel } from "@/features/reports/report-panel";
import { BlockerPanel } from "@/features/blockers/blocker-panel";
import { DailyUpdateForm } from "@/features/daily-updates/daily-update-form";
import { CompletionChecklist } from "@/features/daily-updates/completion-checklist";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useLocale, useTranslations } from "next-intl";
import { navigateWorkspace, useWorkspaceSearchParams } from "@/shared/navigation/workspace-location";
import {
  useEffect,
  useRef,
  useState,
  type FormEvent,
  type ReactElement,
  type ReactNode,
} from "react";

import type { MeResponse } from "@/shared/api/contracts";
import { ApiError, isDefinitiveMutationRejection } from "@/shared/api/client";
import { WeeklyProgressPanel } from "@/features/daily-updates/weekly-progress";
import { ProjectPlanPanel } from "@/features/planning/project-plan";
import { listProjectWeeks } from "@/features/planning/api";
import { AiAssistant } from "@/features/ai-proposals/ai-assistant";
import { PeopleCapacityPanel } from "@/features/people-capacity/people-capacity-panel";
import { TeamPanel } from "@/features/project-team/team-panel";
import { TaskAssignmentControl } from "@/features/project-team/task-assignment-control";

import {
  getTask,
  getProject,
  createProject,
  createTask,
  listMyTasks,
  listProjects,
  listProjectTasks,
  transitionTask,
  updateProject,
  updateTask,
  type ProjectInput,
  type TaskInput,
} from "./api";
import type { Project, ProjectPage, Task, TaskPage, TaskStatus } from "./contracts";

type View = "aiAssistant" | "projects" | "myTasks" | "peopleCapacity" | "evaluations";
type ProjectFormState = { project: Project | null };
type TaskFormState = { task: Task | null };
type WorkQueryKey = readonly ["work", string, string];
type MutationAttempt = { fingerprint: string; key: string };
type PlanningContext = { organizationId: string; actorMembershipId: string; canManage: boolean };

const emptyProjectPage: ProjectPage = { items: [], page: 1, page_size: 20, total: 0 };
const emptyTaskPage: TaskPage = { items: [], page: 1, page_size: 20, total: 0 };

function mutationKey() {
  return globalThis.crypto?.randomUUID?.() ?? `${Date.now()}-${Math.random()}`;
}

function useMutationAttempt() {
  const attempt = useRef<MutationAttempt | null>(null);

  return {
    keyFor(payload: unknown) {
      const fingerprint = JSON.stringify(payload);
      if (attempt.current?.fingerprint !== fingerprint) {
        attempt.current = { fingerprint, key: mutationKey() };
      }
      return attempt.current.key;
    },
    reset() {
      attempt.current = null;
    },
  };
}

export function WorkWorkspace({
  actor,
  workspaceName,
  accountAction,
  isLoggingOut = false,
  logoutError = false,
  onLogout,
}: {
  actor: MeResponse;
  workspaceName?: string;
  accountAction?: ReactNode;
  isLoggingOut?: boolean;
  logoutError?: boolean;
  onLogout?: () => void | Promise<void>;
}) {
  const t = useTranslations("work");
  const searchParams = useWorkspaceSearchParams();
  const queryClient = useQueryClient();
  const workQueryKey: WorkQueryKey = [
    "work",
    actor.membership.organization_id,
    actor.membership.id,
  ] as const;
  const canManage = actor.membership.role !== "EMPLOYEE";
  const initialConversationId = searchParams.get("conversation");
  const requestedView = searchParams.get("view");
  const assignmentMode = canManage && requestedView === "assignTask";
  const view: View = initialConversationId ? "aiAssistant"
    : assignmentMode || requestedView === "projects" || (canManage && searchParams.get("report")) ? "projects"
    : requestedView === "myTasks" ? "myTasks"
    : requestedView === "peopleCapacity" ? "peopleCapacity"
    : requestedView === "evaluations" && actor.membership.role === "ADMIN" ? "evaluations"
    : "aiAssistant";
  const [projectSelection, setSelectedProject] = useState<Project | null | undefined>(undefined);
  const linkedProjectId = canManage ? searchParams?.get("project") : null;
  const linkedReportId = canManage ? searchParams?.get("report") : null;
  const referenceVersionId = canManage ? searchParams?.get("version") : null;
  const linkedProject = useQuery({queryKey:[...workQueryKey,"project",linkedProjectId],queryFn:async()=>(await getProject(linkedProjectId!)).data,enabled:Boolean(linkedProjectId && linkedReportId)});
  const [selectedTask, setSelectedTask] = useState<Task | null>(null);
  const [projectForm, setProjectForm] = useState<ProjectFormState | null>(null);
  const [taskForm, setTaskForm] = useState<TaskFormState | null>(null);
  const [statusFilter, setStatusFilter] = useState<TaskStatus | "ALL">("ALL");
  const [projectsPage, setProjectsPage] = useState(1);

  const [myTasksPage, setMyTasksPage] = useState(1);
  const [projectSection, setProjectSection] = useState<"tasks" | "plan" | "reports" | "projectTeam" | "automations">(linkedReportId ? "reports" : "tasks");

  const selectedProject = projectSelection === undefined ? linkedProject.data ?? null : projectSelection;
  const projects = useQuery({
    queryKey: [...workQueryKey, "projects", projectsPage],
    queryFn: () => listProjects(projectsPage),
    enabled: view === "projects",
  });
  const projectTasks = useQuery({
    queryKey: [...workQueryKey, "tasks", selectedProject?.id],
    queryFn: () => listProjectTasks(selectedProject!.id),
    enabled: view === "projects" && selectedProject !== null,
  });
  const myTasks = useQuery({
    queryKey: [...workQueryKey, "myTasks", statusFilter, myTasksPage],
    queryFn: () => listMyTasks(statusFilter === "ALL" ? undefined : statusFilter, myTasksPage),
    enabled: view === "myTasks",
  });

  function openProjects() {
    navigateWorkspace("projects");
    setSelectedTask(null);
  }

  function openAiAssistant() {
    setSelectedProject(null);
    setSelectedTask(null);
  }

  function openMyTasks() {
    navigateWorkspace("myTasks");
    setSelectedProject(null);
    setSelectedTask(null);
  }

  function openPeopleCapacity() {
    navigateWorkspace("peopleCapacity");
    setSelectedProject(null);
    setSelectedTask(null);
  }

  function openEvaluations() {
    navigateWorkspace("evaluations");
    setSelectedProject(null);
    setSelectedTask(null);
  }

  function openAssignmentFlow() {
    navigateWorkspace(selectedProject ? "projects" : "assignTask");
    setSelectedTask(null);
    if (selectedProject) {
      setTaskForm({ task: null });
    }
  }

  function updateCachedTask(updated: Task) {
    const updatePage = (page: TaskPage | undefined) =>
      page
        ? { ...page, items: page.items.map((item) => (item.id === updated.id && item.version <= updated.version ? updated : item)) }
        : page;
    queryClient.setQueriesData<TaskPage>({ queryKey: [...workQueryKey, "tasks"] }, updatePage);
    queryClient.setQueriesData<TaskPage>({ queryKey: [...workQueryKey, "myTasks"] }, updatePage);
    void queryClient.invalidateQueries({ queryKey: [...workQueryKey, "myTasks"] });
    void queryClient.invalidateQueries({ queryKey: [...workQueryKey, "risk", updated.id] });
    setSelectedTask(current => current?.id === updated.id && current.version <= updated.version ? updated : current);
  }

  async function openRiskTask(id: string) {
    const task = await getTask(id);
    if (canManage) {
      const project = await getProject(task.project_id);
      setSelectedProject(project.data);
      setProjectSection("tasks");
    } else if (task.assignee?.membership_id !== actor.membership.id) {
      throw new Error("Task no longer assigned");
    }
    setSelectedTask(task);
    navigateWorkspace(canManage ? "projects" : "myTasks");
  }

  const pageTitle = assignmentMode
    ? t("nav.assignTask")
    : view === "aiAssistant"
    ? t("nav.chat")
    : view === "myTasks"
    ? t("task.myTitle")
    : view === "peopleCapacity"
    ? t("nav.peopleCapacity")
    : view === "evaluations" ? t("nav.evaluations")
    : selectedProject?.name ?? t("project.title");

  const workspaceContent = view === "aiAssistant" ? undefined : view === "evaluations" ? (<EvaluationStatus organizationId={actor.membership.organization_id} membershipId={actor.membership.id} role={actor.membership.role}/>) : view === "peopleCapacity" ? (
          <PeopleCapacityPanel
            organizationId={actor.membership.organization_id}
            actorMembershipId={actor.membership.id}
            actorMember={{
              membership_id: actor.membership.id,
              display_name: actor.user.display_name,
              role: actor.membership.role,
              is_active: true,
            }}
            canManage={canManage}
          />
        ) : view === "projects" ? (
          <ProjectsView
            canManage={canManage}
            projects={projects.data ?? emptyProjectPage}
            isLoading={projects.isPending}
            error={projects.error}
            selectedProject={selectedProject}
            tasks={projectTasks.data ?? emptyTaskPage}
            tasksLoading={projectTasks.isPending}
            tasksError={projectTasks.error}
            selectedTask={selectedTask}
            assignmentMode={assignmentMode}
            onSelectProject={(project) => {
              setSelectedProject(project);
              setSelectedTask(null);
              setProjectSection("tasks");

              if (project && assignmentMode) {
                navigateWorkspace("projects");
                setTaskForm({ task: null });
              }
            }}
            onSelectTask={setSelectedTask}
            onNewProject={() => setProjectForm({ project: null })}
            onEditProject={(project) => setProjectForm({ project })}
            onNewTask={() => setTaskForm({ task: null })}
            onEditTask={(task) => setTaskForm({ task })}
            onRetryProjects={() => void projects.refetch()}
            onRetryTasks={() => void projectTasks.refetch()}
            onProjectsPage={setProjectsPage}
            onTaskUpdated={updateCachedTask}
            onReloadTask={async () => {
              const refreshed = await projectTasks.refetch();
              const latest = refreshed.data?.items.find((item) => item.id === selectedTask?.id);
              if (latest) setSelectedTask(latest);
            }}
            planningContext={{
              organizationId: actor.membership.organization_id,
              actorMembershipId: actor.membership.id,
              canManage,
            }}
            initialReportId={linkedReportId ?? undefined}
          referenceVersionId={referenceVersionId ?? undefined}
          projectSection={projectSection}
            onProjectSection={section => { setSelectedTask(null); setProjectSection(section); }}
          />
        ) : (
          <>
          <MyTasksView
            tasks={myTasks.data ?? emptyTaskPage}
            isLoading={myTasks.isPending}
            error={myTasks.error}
            selectedTask={selectedTask}
            statusFilter={statusFilter}
            onFilter={(filter) => { setStatusFilter(filter); setMyTasksPage(1); }}
            onSelectTask={setSelectedTask}
            onTaskUpdated={(updated) => {
              if (
                statusFilter !== "ALL"
                && updated.status !== statusFilter
                && myTasks.data?.items.length === 1
                && myTasksPage > 1
              ) {
                setMyTasksPage((page) => page - 1);
              }
              updateCachedTask(updated);
            }}
            onRetry={() => void myTasks.refetch()}
            onPage={setMyTasksPage}
            planningContext={{
              organizationId: actor.membership.organization_id,
              actorMembershipId: actor.membership.id,
              canManage,
            }}
          />
          {!selectedTask ? <EvidencePicker /> : null}
          </>
        );

  return (
    <>
      <OpenRiskTask.Provider value={openRiskTask}>
      <AiAssistant
        actor={actor}
        workspaceName={workspaceName}
        accountAction={accountAction}
        conversationId={initialConversationId}
        activeSection={assignmentMode ? "assignTask" : view === "aiAssistant" ? "assistant" : view}
        workspaceTitle={pageTitle}
        workspaceListId={selectedProject?.id}
        showingTask={Boolean(selectedTask)}
        workspaceContent={workspaceContent && <>{canManage && <NotificationList organizationId={actor.membership.organization_id} actorMembershipId={actor.membership.id} onOpenTask={openRiskTask} />}{!canManage && <DailySummaryView organizationId={actor.membership.organization_id} membershipId={actor.membership.id}/>} {workspaceContent}</>}
        onOpenAssistant={openAiAssistant}
        onContinueManually={openProjects}
        onOpenProjects={openProjects}
        onOpenMyTasks={openMyTasks}
        onOpenPeopleCapacity={openPeopleCapacity}
        onOpenEvaluations={actor.membership.role === "ADMIN" ? openEvaluations : undefined}
        onAssignTask={canManage ? openAssignmentFlow : undefined}
        isLoggingOut={isLoggingOut}
        logoutError={logoutError}
        onLogout={onLogout}
      />
      </OpenRiskTask.Provider>
      {projectForm ? (
        <ProjectForm
          state={projectForm}
          onClose={() => setProjectForm(null)}
          onSaved={(saved) => {
            queryClient.setQueriesData<ProjectPage>({ queryKey: [...workQueryKey, "projects"] }, (page) => page ? { ...page, items: page.items.map((item) => item.id === saved.id ? saved : item) } : page);
            void queryClient.invalidateQueries({ queryKey: [...workQueryKey, "projects"] });
            setSelectedProject(saved);
            setSelectedTask(null);
            setProjectSection("tasks");

            setProjectForm(null);
          }}
        />
      ) : null}
      {taskForm && selectedProject ? (
        <TaskForm
          state={taskForm}
          projectId={selectedProject.id}
          queryScope={workQueryKey}
          onClose={() => setTaskForm(null)}
          onSaved={(saved) => {
            queryClient.setQueriesData<TaskPage>({ queryKey: [...workQueryKey, "tasks", selectedProject.id] }, (page) => page ? { ...page, items: page.items.map((item) => item.id === saved.id ? saved : item) } : page);
            void queryClient.invalidateQueries({ queryKey: [...workQueryKey, "tasks", selectedProject.id] });
            setSelectedTask(saved);
            setTaskForm(null);
            void queryClient.invalidateQueries({ queryKey: [...workQueryKey, "myTasks"] });
          }}
        />
      ) : null}
    </>
  );
}

function ProjectsView(props: {
  canManage: boolean; projects: ProjectPage; isLoading: boolean; error: Error | null;
  selectedProject: Project | null; tasks: TaskPage; tasksLoading: boolean; tasksError: Error | null;
  assignmentMode: boolean;
  selectedTask: Task | null; onSelectProject: (p: Project | null) => void; onSelectTask: (t: Task | null) => void;
  onNewProject: () => void; onEditProject: (p: Project) => void; onNewTask: () => void;
  onEditTask: (task: Task) => void; onTaskUpdated: (task: Task) => void;
  onReloadTask: () => void | Promise<void>;
  onRetryProjects: () => void; onRetryTasks: () => void;
  onProjectsPage: (page: number) => void;
  planningContext: PlanningContext;
  initialReportId?: string;
  referenceVersionId?: string;
  projectSection: "tasks" | "plan" | "reports" | "projectTeam" | "automations";
  onProjectSection: (section: "tasks" | "plan" | "reports" | "projectTeam" | "automations") => void;
}) {
  const t = useTranslations("work");
  const move = useTaskTransition(props.planningContext, props.onTaskUpdated);
  const detail = props.selectedTask ? <TaskDetail key={props.selectedTask.id} task={props.selectedTask} canEdit={props.canManage} onEdit={() => props.onEditTask(props.selectedTask!)} onUpdated={props.onTaskUpdated} onBack={() => props.onSelectTask(null)} onOpenTeam={() => { props.onSelectTask(null); props.onProjectSection("projectTeam"); }} onReloadTask={props.onReloadTask} planningContext={props.planningContext} tasks={props.tasks.items} /> : null;
  if (detail && props.projectSection !== "tasks") return detail;
  if (props.selectedProject) {
    return (
      <section className="work-view project-page">
        <div className="project-heading">
        <button className="text-button" type="button" onClick={() => props.onSelectProject(null)}>← {t("action.backToProjects")}</button>
        <div className="work-view-heading mt-5 flex flex-wrap items-start justify-between gap-4">
          <div><p className="eyebrow">{t("project.detailEyebrow")}</p><h2 className="page-title">{props.selectedProject.name}</h2><p className="mt-3 text-[var(--chat-muted)]">{props.selectedProject.description || t("common.noDescription")}</p></div>
          {props.canManage ? <button className="secondary-button" type="button" onClick={() => props.onEditProject(props.selectedProject!)}>{t("project.edit")}</button> : null}
        </div>
        <div className="work-tabs mt-8 flex gap-3" role="tablist" aria-label={t("project.sections")}>
          <button aria-selected={props.projectSection === "tasks"} className="secondary-button" role="tab" type="button" onClick={() => props.onProjectSection("tasks")}>{t("project.tasksTab")}</button>
          {props.canManage ? <button aria-selected={props.projectSection === "reports"} className="secondary-button" role="tab" type="button" onClick={() => props.onProjectSection("reports")}>{t("project.reportsTab")}</button> : null}
          <button aria-selected={props.projectSection === "plan"} className="secondary-button" role="tab" type="button" onClick={() => props.onProjectSection("plan")}>{t("project.planTab")}</button>
          <button aria-selected={props.projectSection === "projectTeam"} className="secondary-button" role="tab" type="button" onClick={() => props.onProjectSection("projectTeam")}>{t("project.teamTab")}</button>
        {props.canManage ? <button aria-selected={props.projectSection === "automations"} className="secondary-button" role="tab" type="button" onClick={() => props.onProjectSection("automations")}>{t("project.automationTab")}</button> : null}
        </div>
        </div>
        {props.projectSection === "automations" && props.canManage ? <><DailySummarySettings projectId={props.selectedProject.id} organizationId={props.planningContext.organizationId} membershipId={props.planningContext.actorMembershipId}/><DailySummaryView projectId={props.selectedProject.id} organizationId={props.planningContext.organizationId} membershipId={props.planningContext.actorMembershipId}/></> : props.projectSection === "tasks" ? <ProjectViews key={props.selectedProject.id} projectId={props.selectedProject.id}
          context={props.planningContext} tasks={props.tasks.items} selected={props.selectedTask}
          detail={detail} onSelect={props.onSelectTask} onCreate={props.onNewTask}
          onMove={move.transition} busy={move.submitting}
          notice={props.tasksLoading ? <Status text={t("common.loading")} /> : props.tasksError ? <ErrorState error={props.tasksError} onRetry={props.onRetryTasks}/> : move.error ? <p role="alert" className="error-message">{move.error} <button onClick={props.onRetryTasks}>{t("action.reload")}</button></p> : null}
        /> : props.projectSection === "reports" && props.canManage ? <ReportPanel initialReportId={props.initialReportId} referenceVersionId={props.referenceVersionId} projectId={props.selectedProject.id} organizationId={props.planningContext.organizationId} actorMembershipId={props.planningContext.actorMembershipId} /> : props.projectSection === "plan" ? <><ProjectPlanPanel organizationId={props.planningContext.organizationId} actorMembershipId={props.planningContext.actorMembershipId} canManage={props.planningContext.canManage} projectId={props.selectedProject.id} tasks={props.tasks.items} />{props.canManage ? <WeeklyProgressPanel organizationId={props.planningContext.organizationId} actorMembershipId={props.planningContext.actorMembershipId} projectId={props.selectedProject.id} /> : null}</> : <div className="mt-8"><TeamPanel projectId={props.selectedProject.id} canManage={props.canManage} onOpenTask={props.onSelectTask} /></div>}
      </section>
    );
  }
  return (
    <section className="work-view">
      <div className="work-view-heading flex items-center justify-between gap-4"><div><p className="eyebrow">{t("project.eyebrow")}</p><h2 className="page-title">{t("project.title")}</h2></div>{props.canManage ? <button className="primary-button" type="button" onClick={props.onNewProject}>{t("project.create")}</button> : null}</div>
      {props.assignmentMode ? <div className="assignment-hint" role="status"><span aria-hidden="true">↳</span><p>{t("task.selectProjectToAssign")}</p></div> : null}
      {props.isLoading ? <Status text={t("common.loading")} /> : props.error ? <ErrorState error={props.error} onRetry={props.onRetryProjects} /> : props.projects.items.length === 0 ? <EmptyState text={t("project.empty")} /> : <><div className="work-resource-list mt-6">{props.projects.items.map((project) => <button key={project.id} className="resource-card text-left" type="button" onClick={() => props.onSelectProject(project)}><h3 className="font-semibold">{project.name}</h3><p className="line-clamp-2">{project.description || t("common.noDescription")}</p></button>)}</div><Pagination page={props.projects} onPage={props.onProjectsPage} /></>}
    </section>
  );
}

function MyTasksView(props: { tasks: TaskPage; isLoading: boolean; error: Error | null; selectedTask: Task | null; statusFilter: TaskStatus | "ALL"; onFilter: (status: TaskStatus | "ALL") => void; onSelectTask: (task: Task | null) => void; onTaskUpdated: (task: Task) => void; onRetry: () => void; onPage: (page: number) => void; planningContext: PlanningContext }) {
  const t = useTranslations("work");
  if (props.selectedTask) return <TaskDetail task={props.selectedTask} canEdit={false} onEdit={() => undefined} onUpdated={props.onTaskUpdated} onBack={() => props.onSelectTask(null)} planningContext={props.planningContext} tasks={props.tasks.items} />;
  return <section className="work-view"><div className="work-view-heading flex flex-wrap items-end justify-between gap-4"><div><p className="eyebrow">{t("task.myEyebrow")}</p><h2 className="page-title">{t("task.myTitle")}</h2></div><label className="work-filter text-sm font-medium">{t("task.filterStatus")}<select className="form-input mt-2" value={props.statusFilter} onChange={(event) => props.onFilter(event.target.value as TaskStatus | "ALL")}><option value="ALL">{t("task.allStatuses")}</option><option value="TO_DO">{t("status.TO_DO")}</option><option value="IN_PROGRESS">{t("status.IN_PROGRESS")}</option><option value="DONE">{t("status.DONE")}</option></select></label></div>{!props.isLoading && !props.error && props.tasks.items.length > 0 ? <TaskSummaryStrip tasks={props.tasks} /> : null}{props.error ? <ErrorState error={props.error} onRetry={props.onRetry} /> : props.tasks.items.length === 0 && !props.isLoading ? <EmptyState text={t("task.emptyMyTasks")} /> : <><TaskCards tasks={props.tasks} isLoading={props.isLoading} error={null} onRetry={props.onRetry} onSelect={(task) => props.onSelectTask(task)} /><Pagination page={props.tasks} onPage={props.onPage} /></>}</section>;
}

function TaskSummaryStrip({ tasks }: { tasks: TaskPage }) {
  const t = useTranslations("work.summary");
  const toDo = tasks.items.filter((item) => item.status === "TO_DO").length;
  const inProgress = tasks.items.filter((item) => item.status === "IN_PROGRESS").length;
  const done = tasks.items.filter((item) => item.status === "DONE").length;
  return (
    <div className="work-kpi-strip">
      <div className="work-kpi-card"><span>{t("totalTasks")}</span><strong>{tasks.total}</strong></div>
      <div className="work-kpi-card"><span>{t("toDo")}</span><strong>{toDo}</strong></div>
      <div className="work-kpi-card is-accent"><span>{t("inProgress")}</span><strong>{inProgress}</strong></div>
      <div className="work-kpi-card is-success"><span>{t("done")}</span><strong>{done}</strong></div>
    </div>
  );
}

function TaskCards({ tasks, isLoading, error, onRetry, onSelect }: { tasks: TaskPage; isLoading: boolean; error: Error | null; onRetry: () => void; onSelect: (task: Task) => void }) {
  const t = useTranslations("work");
  const locale = useLocale();
  if (isLoading) return <Status text={t("common.loading")} />;
  if (error) return <ErrorState error={error} onRetry={onRetry} />;
  if (tasks.items.length === 0) return <EmptyState text={t("task.empty")} />;
  return <div className="work-resource-list task-resource-list mt-6">{tasks.items.map((task) => <button key={task.id} className="resource-card text-left" type="button" onClick={() => onSelect(task)}><span className={`status-pill status-${task.status.toLowerCase()}`}>{t(`status.${task.status}`)}</span><h4 className="font-semibold">{task.title}</h4><p>{task.split_total_hours ? t("task.splitProgress", { done: task.split_completed_hours ?? 0, total: task.split_total_hours }) : task.assignee?.display_name ?? t("task.unassigned")}{task.parent_task_id && <span> · {t("task.subtask")}</span>}</p><p className="tabular-nums">{task.due_date ? formatCalendarDate(task.due_date, locale) : t("task.noDueDate")}</p></button>)}</div>;
}

function ProjectForm({ state, onClose, onSaved }: { state: ProjectFormState; onClose: () => void; onSaved: (project: Project) => void }) {
  const t = useTranslations("work");
  const attempt = useMutationAttempt();
  const [name, setName] = useState(state.project?.name ?? "");
  const [description, setDescription] = useState(state.project?.description ?? "");
  const [submitting, setSubmitting] = useState(false);
  const [issue, setIssue] = useState<FormIssue | null>(null);
  async function submit(event: FormEvent) {
    event.preventDefault();
    if (!name.trim()) { setIssue({ message: t("validation.nameRequired"), fields: { name: t("validation.nameRequired") }, conflict: false }); return; }
    setSubmitting(true); setIssue(null);
    try {
      const input: ProjectInput = { name: name.trim(), description: description.trim() || null };
      const key = attempt.keyFor(input);
      const result = state.project ? await updateProject(state.project.id, input, state.project.version, key) : await createProject(input, key);
      onSaved(result.data);
    } catch (caught) {
      setIssue(formIssue(caught, t));
      if (isDefinitiveMutationRejection(caught)) attempt.reset();
    } finally { setSubmitting(false); }
  }
  return <Dialog title={state.project ? t("project.edit") : t("project.create")} onClose={onClose}><form onSubmit={submit}><Field label={t("project.name")} error={issue?.fields.name}><input className="form-input" aria-invalid={Boolean(issue?.fields.name)} value={name} onChange={(e) => setName(e.target.value)} /></Field><Field label={t("project.description")} error={issue?.fields.description}><textarea className="form-input min-h-28" aria-invalid={Boolean(issue?.fields.description)} value={description} onChange={(e) => setDescription(e.target.value)} /></Field>{issue ? <FormIssueNotice issue={issue} /> : null}<FormActions submitting={submitting} onCancel={onClose} saveLabel={t("project.save")} /></form></Dialog>;
}

function TaskForm({ state, projectId, queryScope, onClose, onSaved }: { state: TaskFormState; projectId: string; queryScope: WorkQueryKey; onClose: () => void; onSaved: (task: Task) => void }) {
  const t = useTranslations("work");
  const attempt = useMutationAttempt();
  const weeks = useQuery({ queryKey: [...queryScope, "weeks", projectId], queryFn: () => listProjectWeeks(projectId) });
  const [title, setTitle] = useState(state.task?.title ?? "");
  const [description, setDescription] = useState(state.task?.description ?? "");
  const [dueDate, setDueDate] = useState(state.task?.due_date ?? "");
  const [projectWeekId, setProjectWeekId] = useState(state.task?.project_week_id ?? "");
  const [requiredSkills, setRequiredSkills] = useState(state.task?.required_skill_labels.join("\n") ?? "");
  const [effortHours, setEffortHours] = useState(state.task?.estimated_effort_hours ?? 1);
  const [submitting, setSubmitting] = useState(false);
  const [issue, setIssue] = useState<FormIssue | null>(null);
  async function submit(event: FormEvent) {
    event.preventDefault();
    if (!title.trim() || !projectWeekId) {
      setIssue({
        message: t("validation.taskRequired"),
        fields: {
          ...(!title.trim() ? { title: t("validation.titleRequired") } : {}),
          ...(!projectWeekId ? { project_week_id: t("validation.weekRequired") } : {}),
        },
        conflict: false,
      });
      return;
    }
    setSubmitting(true); setIssue(null);
    try {
      const input: TaskInput = { project_id: projectId, project_week_id: projectWeekId, title: title.trim(), description: description.trim() || null, assignee_membership_id: null, required_skill_labels: requiredSkills.split("\n").map((value) => value.trim()).filter(Boolean), estimated_effort_hours: effortHours, due_date: dueDate || null };
      const key = attempt.keyFor(input);
      const result = state.task ? await updateTask(state.task.id, { title: input.title, description: input.description, project_week_id: input.project_week_id, required_skill_labels: input.required_skill_labels, estimated_effort_hours: input.estimated_effort_hours, due_date: input.due_date }, state.task.version, key) : await createTask(input, key);
      onSaved(result.data);
    } catch (caught) {
      setIssue(formIssue(caught, t));
      if (isDefinitiveMutationRejection(caught)) attempt.reset();
    } finally { setSubmitting(false); }
  }
  return <Dialog title={state.task ? t("task.edit") : t("task.create")} onClose={onClose}>
    <form onSubmit={submit}>
      <Field label={t("task.title")} error={issue?.fields.title}><input className="form-input" value={title} onChange={(event) => setTitle(event.target.value)} /></Field>
      <Field label={t("task.description")}><textarea className="form-input min-h-24" value={description} onChange={(event) => setDescription(event.target.value)} /></Field>
      <Field label={t("task.week")} error={issue?.fields.project_week_id}><select className="form-input" value={projectWeekId} onChange={(event) => setProjectWeekId(event.target.value)}><option value="">{t("task.selectWeek")}</option>{weeks.data?.filter((week) => week.status !== "COMPLETED").map((week) => <option key={week.id} value={week.id}>{t("task.weekNumber", { number: week.week_number })}</option>)}</select></Field>
      <Field label={t("task.requiredSkills")}><textarea className="form-input" value={requiredSkills} onChange={(event) => setRequiredSkills(event.target.value)} /></Field>
      <Field label={t("task.effortHours")}><input className="form-input" min={1} type="number" value={effortHours} onChange={(event) => setEffortHours(Number(event.target.value))} /></Field>
      <Field label={t("task.dueDate")}><input className="form-input" type="date" value={dueDate} onChange={(event) => setDueDate(event.target.value)} /></Field>
      {weeks.error ? <ErrorState error={weeks.error} onRetry={() => void weeks.refetch()} /> : null}
      {issue ? <FormIssueNotice issue={issue} /> : null}
      <FormActions submitting={submitting || weeks.isPending} onCancel={onClose} saveLabel={t("task.save")} />
    </form>
  </Dialog>;
}

function useTaskTransition(planningContext: PlanningContext, onUpdated: (task: Task) => void) {
  const t = useTranslations("work");
  const attempt = useMutationAttempt();
  const queryClient = useQueryClient();
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);
  async function transition(task: Task, target: TaskStatus) {
    if (submitting || !canMove(task, planningContext) || !targets[task.status].includes(target) || target === "DONE") return;
    setSubmitting(true); setError(null);
    try {
      const payload = { taskId: task.id, target, version: task.version };
      onUpdated((await transitionTask(task.id, target, task.version, attempt.keyFor(payload))).data);
      await queryClient.invalidateQueries({queryKey:["work",planningContext.organizationId,planningContext.actorMembershipId,"daily-update",task.id,"context"]});
    }
    catch (caught) {
      setError(errorMessage(caught, t));
      if (isDefinitiveMutationRejection(caught)) attempt.reset();
    } finally { setSubmitting(false); }
  }
  return {submitting,error,transition};
}

function TaskDetail({ task, canEdit, onEdit, onUpdated, onBack, onOpenTeam, onReloadTask, planningContext, tasks }: { task: Task; canEdit: boolean; onEdit: () => void; onUpdated: (task: Task) => void; onBack: () => void; onOpenTeam?: () => void; onReloadTask?: () => void | Promise<void>; planningContext: PlanningContext; tasks: Task[] }) {
  const t = useTranslations("work");
  const locale = useLocale();
  const [showCriteria, setShowCriteria] = useState(false);
  const {submitting,error,transition}=useTaskTransition(planningContext,onUpdated);
  return <section className="work-view work-detail"><button className="text-button" type="button" onClick={onBack}>← {t("action.back")}</button><div className="work-view-heading mt-6 flex flex-wrap items-start justify-between gap-4"><div><span className={`status-pill status-${task.status.toLowerCase()}`}>{t(`status.${task.status}`)}</span><h2 className="page-title mt-4">{task.title}</h2>
    {task.parent_task_id && <p>{t("task.subtask")} · {tasks.find(item => item.id === task.parent_task_id)?.title ?? t("task.parent")}</p>}
    {task.split_total_hours && <section className="mt-4">
      <strong>{t("task.splitProgress", { done: task.split_completed_hours ?? 0, total: task.split_total_hours })}</strong>
      <ul>{tasks.filter(item => item.parent_task_id === task.id).map(child => <li key={child.id}>{child.title} · {child.estimated_effort_hours} h · {t(`status.${child.status}`)}</li>)}</ul>
    </section>}
    </div>{canEdit && !task.split_total_hours && !task.parent_task_id ? <button className="secondary-button" type="button" onClick={onEdit}>{t("task.edit")}</button> : null}</div><dl className="work-detail-grid mt-8 grid gap-5 sm:grid-cols-2"><Detail label={t("task.assignee")} value={task.assignee?.display_name ?? t("task.unassigned")} /><Detail label={t("task.dueDate")} value={task.due_date ? formatCalendarDate(task.due_date, locale) : t("task.noDueDate")} /><Detail label={t("task.description")} value={task.description || t("common.noDescription")} /></dl>{canEdit && !task.split_total_hours ? <TaskAssignmentControl task={task} onAssigned={onUpdated} onOpenTeam={onOpenTeam ?? onBack} onReloadTask={onReloadTask ?? onBack} /> : null}{canMove(task,planningContext) && <div className="mt-8"><h3 className="font-semibold">{t("task.availableActions")}</h3><div className="mt-3 flex flex-wrap gap-3">{targets[task.status].filter(target => target !== "DONE").map((target) => <button key={target} className="primary-button" disabled={submitting} type="button" onClick={() => transition(task,target)}>{t(target === "TO_DO" ? "task.returnToDo" : task.status === "DONE" ? "task.reopen" : "task.start")}</button>)}{task.status === "IN_PROGRESS" && <CompletionChecklist taskId={task.id} version={task.version} isEmployee={!canEdit} organizationId={planningContext.organizationId} actorMembershipId={planningContext.actorMembershipId} onCompleted={onUpdated} />}</div>{error ? <p className="error-message" role="alert">{error}</p> : null}</div>}<button className="secondary-button mt-8" type="button" aria-expanded={showCriteria} onClick={() => setShowCriteria((value) => !value)}>{t("task.acceptanceCriteria")}</button>{showCriteria ? <ProjectPlanPanel organizationId={planningContext.organizationId} actorMembershipId={planningContext.actorMembershipId} canManage={planningContext.canManage} projectId={task.project_id} taskId={task.id} tasks={tasks.length ? tasks : [task]} /> : null}{canEdit && <RiskPanel key={task.id} taskId={task.id} organizationId={planningContext.organizationId} actorMembershipId={planningContext.actorMembershipId}/>}{(canEdit || task.assignee?.membership_id === planningContext.actorMembershipId) && <BlockerPanel taskId={task.id} taskVersion={task.version} organizationId={planningContext.organizationId} actorMembershipId={planningContext.actorMembershipId}/>}{task.assignee?.membership_id === planningContext.actorMembershipId ? <div id="daily-update-form"><DailyUpdateForm key={task.id} taskId={task.id} taskVersion={task.version} organizationId={planningContext.organizationId} actorMembershipId={planningContext.actorMembershipId} /></div> : null}</section>;
}

function Dialog({ title, children, onClose }: { title: string; children: ReactNode; onClose: () => void }) {
  const t = useTranslations("work");
  const dialog = useRef<HTMLElement>(null);
  useEffect(() => {
    const previousFocus = document.activeElement as HTMLElement | null;
    dialog.current?.focus();
    function handleKeyDown(event: KeyboardEvent) {
      if (event.key === "Escape") onClose();
      if (event.key !== "Tab" || !dialog.current) return;
      const focusable = Array.from(dialog.current.querySelectorAll<HTMLElement>(
        "button:not([disabled]), input:not([disabled]), textarea:not([disabled]), select:not([disabled]), [href], [tabindex]:not([tabindex='-1'])",
      ));
      if (focusable.length === 0) return;
      const first = focusable[0];
      const last = focusable.at(-1)!;
      if (event.shiftKey && document.activeElement === first) {
        event.preventDefault();
        last.focus();
      } else if (!event.shiftKey && document.activeElement === last) {
        event.preventDefault();
        first.focus();
      }
    }
    document.addEventListener("keydown", handleKeyDown);
    return () => {
      document.removeEventListener("keydown", handleKeyDown);
      previousFocus?.focus();
    };
  }, [onClose]);
  return <div className="work-dialog-backdrop" role="presentation"><section ref={dialog} tabIndex={-1} aria-modal="true" role="dialog" aria-labelledby="dialog-title" className="work-dialog"><div className="work-dialog-header"><h2 id="dialog-title">{title}</h2><button className="work-dialog-close" type="button" onClick={onClose} aria-label={t("action.close")}>×</button></div><div className="work-dialog-body">{children}</div></section></div>;
}
function Field({ label, error, children }: { label: string; error?: string; children: ReactElement }) { return <label className="mb-5 block text-sm font-medium">{label}<span className="mt-2 block">{children}</span>{error ? <span className="mt-2 block text-sm text-[var(--danger-fg)]">{error}</span> : null}</label>; }
function FormActions({ submitting, onCancel, saveLabel }: { submitting: boolean; onCancel: () => void; saveLabel: string }) { const t = useTranslations("work"); return <div className="mt-6 flex justify-end gap-3"><button className="secondary-button" type="button" onClick={onCancel}>{t("action.cancel")}</button><button className="primary-button" disabled={submitting} type="submit">{submitting ? t("common.saving") : saveLabel}</button></div>; }
function Pagination({ page, onPage }: { page: { page: number; page_size: number; total: number }; onPage: (page: number) => void }) {
  const t = useTranslations("work");
  if (page.total <= page.page_size) return null;
  const hasNext = page.page * page.page_size < page.total;
  return <nav aria-label={t("pagination.label")} className="mt-6 flex items-center justify-between gap-3"><button className="secondary-button" disabled={page.page === 1} type="button" onClick={() => onPage(page.page - 1)}>{t("pagination.previous")}</button><span className="text-sm text-[var(--chat-muted)]">{t("pagination.page", { page: page.page })}</span><button className="secondary-button" disabled={!hasNext} type="button" onClick={() => onPage(page.page + 1)}>{t("pagination.next")}</button></nav>;
}
function Status({ text }: { text: string }) { return <p className="mt-8 text-sm text-[var(--chat-muted)]" role="status">{text}</p>; }
function EmptyState({ text, action }: { text: string; action?: ReactNode }) { return <div className="work-empty-state mt-8"><span aria-hidden="true">＋</span><p>{text}</p>{action}</div>; }
function ErrorState({ error, onRetry }: { error: Error; onRetry: () => void }) { const t = useTranslations("work"); return <div className="error-message mt-8" role="alert"><p>{errorMessage(error, t)}</p><button className="mt-3 font-semibold underline" type="button" onClick={onRetry}>{t("action.retry")}</button></div>; }
function Detail({ label, value }: { label: string; value: string }) { return <div><dt className="text-xs font-semibold tracking-wide text-[var(--chat-muted)] uppercase">{label}</dt><dd className="mt-2 text-sm text-[var(--foreground)]">{value}</dd></div>; }
type FormIssue = { message: string; fields: Record<string, string>; conflict: boolean };
type ErrorTranslationKey = "error.conflict" | "error.forbidden" | "error.notFound" | "error.unexpected" | "error.invalidField";
function errorMessage(error: unknown, t: (key: ErrorTranslationKey) => string) { if (error instanceof ApiError) { if (error.code === "RESOURCE_VERSION_MISMATCH") return t("error.conflict"); if (error.code === "FORBIDDEN") return t("error.forbidden"); if (error.code === "RESOURCE_NOT_FOUND") return t("error.notFound"); return `${t("error.unexpected")} (${error.requestId ?? error.code})`; } return t("error.unexpected"); }
function formIssue(error: unknown, t: (key: ErrorTranslationKey) => string): FormIssue {
  const fields = error instanceof ApiError
    ? Object.fromEntries(error.fieldErrors.map((item) => [item.field, `${t("error.invalidField")} (${item.code})`]))
    : {};
  return {
    message: Object.keys(fields).length > 0 ? t("error.invalidField") : errorMessage(error, t),
    fields,
    conflict: error instanceof ApiError && error.code === "RESOURCE_VERSION_MISMATCH",
  };
}
function FormIssueNotice({ issue }: { issue: FormIssue }) {
  const t = useTranslations("work");
  const notice = useRef<HTMLDivElement>(null);
  useEffect(() => notice.current?.focus(), []);
  return <div ref={notice} className="error-message" role="alert" tabIndex={-1}><p>{issue.message}</p>{issue.conflict ? <button className="mt-3 font-semibold underline" type="button" onClick={() => globalThis.location.reload()}>{t("action.reload")}</button> : null}</div>;
}
export function formatCalendarDate(date: string, locale: string) {
  return new Intl.DateTimeFormat(locale, { timeZone: "UTC" }).format(new Date(`${date}T00:00:00.000Z`));
}
