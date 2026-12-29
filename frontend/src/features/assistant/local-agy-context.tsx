import { useQuery } from "@tanstack/react-query";
import { useLocale } from "next-intl";
import { useState } from "react";

import { currentRisk } from "@/features/risk/api";
import { listProjects, listTasks } from "@/features/work/api";

// Only mounted in the single-user local build. Show the exact text before sending.
export function LocalAgyContext({ member, value, onChange, disabled }: {
  member: string;
  value: string;
  onChange: (text: string) => void;
  disabled: boolean;
}) {
  const vi = useLocale() === "vi";
  const [project, setProject] = useState("");
  const [task, setTask] = useState("");
  const projects = useQuery({
    queryKey: ["local-agy", member, "projects"],
    queryFn: () => listProjects(),
  });
  const tasks = useQuery({
    queryKey: ["local-agy", member, "tasks", project],
    queryFn: () => listTasks(project),
    enabled: Boolean(project),
  });
  const risk = useQuery({
    queryKey: ["local-agy", member, "risk", task],
    queryFn: () => currentRisk(task),
    enabled: Boolean(task),
  });
  const selected = projects.data?.items.find((p) => p.id === project);
  const item = tasks.data?.items.find((t) => t.id === task);
  const assessment = risk.data;
  const snapshot = selected && tasks.data && (!task || (item && risk.isSuccess)) ? {
    project: selected.name,
    total_tasks: tasks.data.total,
    ...(item ? {
      task: item.title, status: item.status, due: item.due_date, version: item.version,
      stored_risk: assessment ? {
        state: assessment.state, score: assessment.judgment?.score,
        rationale: assessment.judgment?.rationale, evaluated_at: assessment.evaluated_at,
        task_version: assessment.task_version,
      } : null,
    } : {
      shown: tasks.data.items.length,
      tasks: tasks.data.items.map((t) => [t.title, t.status, t.due_date]),
    }),
  } : null;
  const draft = [value, JSON.stringify(snapshot)].filter(Boolean).join("\n\n");
  const busy = projects.isFetching || tasks.isFetching || risk.isFetching;
  return <div className="flex flex-wrap items-center gap-2 px-2 pb-2 text-xs text-[var(--chat-muted)]">
    <span className="assistant-composer-mode"><span className="assistant-composer-mode-dot" />Helium Low · AGY</span>
    <select className="max-w-44" aria-label={vi ? "Dự án" : "Project"} value={project}
      onChange={(e) => { setProject(e.target.value); setTask(""); }}>
      <option value="">{vi ? "Chọn dự án" : "Select project"}</option>
      {projects.data?.items.map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}
    </select>
    {project && <>
      <select className="max-w-44" aria-label={vi ? "Công việc" : "Task"} value={task}
        onChange={(e) => setTask(e.target.value)}>
        <option value="">{vi ? "Tiến độ dự án" : "Project progress"}</option>
        {tasks.data?.items.map((t) => <option key={t.id} value={t.id}>{t.title} · Risk</option>)}
      </select>
      <button type="button" className="cursor-pointer font-medium text-[var(--accent)] disabled:opacity-50"
        disabled={disabled || !snapshot || busy || draft.length > 8000}
        onClick={() => { onChange(draft); setProject(""); setTask(""); }}>
        {vi ? "Thêm vào nháp" : "Add to draft"}
      </button>
      {tasks.data && tasks.data.total > tasks.data.items.length && <span>{tasks.data.items.length}/{tasks.data.total}</span>}
      {draft.length > 8000 && <span>{vi ? "Vượt 8.000 ký tự" : "Over 8,000 characters"}</span>}
    </>}
    {(projects.isError || tasks.isError || risk.isError) && <span role="alert">{vi ? "Không tải được dữ liệu" : "Could not load data"}</span>}
  </div>;
}
