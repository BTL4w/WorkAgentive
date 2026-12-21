import { useQuery } from "@tanstack/react-query";
import { useLocale, useTranslations } from "next-intl";
import { useEffect, useId, useLayoutEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { listProjectDependencies, listProjectWeeks } from "../planning/api";
import type { Task, TaskStatus } from "./contracts";
import { canMove, states, targets, day, isoDate, monday, projectGraph } from "./project-model";
import "./project-views.css";

const modes = ["Board", "List", "Dependency", "Timeline"] as const;
const statuses = Object.keys(states) as TaskStatus[];
type Props = {
  projectId: string;
  context: { organizationId: string; actorMembershipId: string; canManage: boolean };
  tasks: Task[];
  selected: Task | null;
  detail: ReactNode;
  notice: ReactNode;
  onSelect: (task: Task | null) => void;
  onCreate: () => void;
  onMove: (task: Task, status: TaskStatus) => void;
  busy: boolean;
};
type SortKey = "title" | "assignee" | "dueDate" | "status" | "effortHours";
export function ProjectViews({
  projectId,
  context,
  tasks,
  selected,
  detail,
  notice,
  onSelect,
  onCreate,
  onMove,
  busy,
}: Props) {
  const t = useTranslations("work"),
    locale = useLocale();
  const [mode, setMode] = useState<(typeof modes)[number]>("Board");
  const [search, setSearch] = useState(""),
    [owner, setOwner] = useState("");
  const [late, setLate] = useState(false);
  const [sort, setSort] = useState<SortKey>("dueDate"),
    [direction, setDirection] = useState(1);
  const [focus, setFocus] = useState("");
  const panel = useRef<HTMLDivElement>(null),
    origin = useRef<HTMLElement | null>(null);
  const board = useRef<HTMLDivElement>(null);
  const boardPosition = useRef(0);
  const [drag, setDrag] = useState<Task | null>(null);
  const key = ["work", context.organizationId, context.actorMembershipId, "project", projectId];
  const links = useQuery({
    queryKey: [...key, "dependencies"],
    queryFn: () => listProjectDependencies(projectId),
    retry: false,
  });
  const weeks = useQuery({
    queryKey: [...key, "weeks"],
    queryFn: () => listProjectWeeks(projectId),
    enabled: mode === "Timeline",
    retry: false,
  });
  const graph = useMemo(() => projectGraph(tasks, links.data ?? []), [tasks, links.data]);
  const linked = links.isSuccess && !graph.incomplete;
  const now = new Date();
  const today = isoDate(Date.UTC(now.getFullYear(), now.getMonth(), now.getDate()) / 86400000);
  const overdue = (task: Task) => task.status !== "DONE" && !!task.due_date && task.due_date < today;
  const name = (task: Task) => task.assignee?.display_name ?? t("task.unassigned");
  const member = (task: Task) => task.assignee?.membership_id ?? "none";
  const formatter = new Intl.DateTimeFormat(locale, { day: "numeric", month: "short", timeZone: "UTC" });
  const date = (iso: string) => formatter.format(new Date(iso));
  const due = (task: Task) => (
    <span className={overdue(task) ? "pv-late" : ""}>
      {overdue(task) && t("views.overdue") + " · "}
      {task.due_date ? (
        <time dateTime={task.due_date} title={task.due_date}>
          {date(task.due_date)}
        </time>
      ) : (
        t("task.noDueDate")
      )}
    </span>
  );
  const effort = (task: Task) =>
    task.estimated_effort_hours == null ? "—" : task.estimated_effort_hours + " h";
  const filtered = tasks.filter(
    (task) =>
      (!owner || member(task) === owner) &&
      task.title.toLocaleLowerCase(locale).includes(search.trim().toLocaleLowerCase(locale)) &&
      !(mode === "List" && late && !overdue(task)),
  );
  const sortValue = (task: Task) =>
    ({
      title: task.title,
      assignee: name(task),
      status: statuses.indexOf(task.status),
      dueDate: task.due_date,
      effortHours: task.estimated_effort_hours,
    })[sort];
  if (mode === "List")
    filtered.sort((a, b) => {
      const x = sortValue(a),
        y = sortValue(b);
      if (x == null || y == null) return Number(x == null) - Number(y == null);
      return (
        direction *
        (typeof x === "number" && typeof y === "number" ? x - y : String(x).localeCompare(String(y), locale))
      );
    });
  function open(task: Task) {
    origin.current = document.activeElement as HTMLElement;
    boardPosition.current = board.current?.scrollLeft ?? 0;
    onSelect(task);
  }
  const selectedId = selected?.id;
  useLayoutEffect(() => {
    if (selectedId) {
      panel.current?.scrollTo?.(0, 0);
      panel.current?.querySelector("button")?.focus({ preventScroll: true });
    } else if (origin.current) {
      if (board.current) board.current.scrollLeft = boardPosition.current;
      origin.current.focus({ preventScroll: true });
      origin.current = null;
    }
  }, [selectedId]);
  useEffect(() => {
    if (!selected) return;
    function close(event: KeyboardEvent) {
      if (event.key === "Escape" && !document.querySelector('[role="dialog"]') && !event.defaultPrevented)
        onSelect(null);
    }
    document.addEventListener("keydown", close);
    return () => document.removeEventListener("keydown", close);
  }, [selected, onSelect]);
  function move(task: Task, target: TaskStatus) {
    if (busy || selected || !canMove(task, context) || !targets[task.status].includes(target)) return;
    if (target === "DONE") open(task);
    else onMove(task, target);
  }
  function menu(task: Task) {
    if (!canMove(task, context)) return null;
    return (
      <select
        className="pv-menu"
        aria-label={t("views.move", { title: task.title })}
        disabled={busy || !!selected}
        value=""
        onChange={(e) => move(task, e.target.value as TaskStatus)}
      >
        <option value="" disabled>
          •••
        </option>
        {targets[task.status].map((status) => (
          <option key={status} value={status}>
            {states[status]}
            {status === "DONE" ? "…" : ""}
          </option>
        ))}
      </select>
    );
  }
  function badge(task: Task) {
    const node = graph.nodes.get(task.id)!;
    if (!linked || (!node.before.length && !node.after.length)) return null;
    const wait = node.before.filter((prev) => prev.status !== "DONE").length;
    return (
      <button
        className={wait ? "pv-wait" : "pv-link"}
        onClick={() => {
          setFocus(task.id);
          setMode("Dependency");
        }}
      >
        {wait
          ? t("views.wait", { count: wait })
          : node.after.length
            ? t("views.after", { count: node.after.length })
            : t("views.links")}
      </button>
    );
  }
  const done = tasks.filter((x) => x.status === "DONE").length;
  const count = (status: TaskStatus) => filtered.filter((task) => task.status === status);
  return (
    <div className="pv-layout" data-open={!!selected}>
      <div className="pv-main">
        <div className="pv-tools">
          <span className="pv-progress">
            <progress value={done} max={tasks.length || 1} />
            {done}/{tasks.length} Done
          </span>
          {mode !== "Dependency" && (
            <>
              <input
                type="search"
                placeholder={t("views.search")}
                aria-label={t("views.search")}
                value={search}
                onChange={(e) => setSearch(e.target.value)}
              />
              <select
                aria-label={t("views.everyone")}
                value={owner}
                onChange={(e) => setOwner(e.target.value)}
              >
                <option value="">{t("views.everyone")}</option>
                {[...new Map(tasks.map((task) => [member(task), name(task)]))].map(([id, label]) => (
                  <option key={id} value={id}>
                    {label}
                  </option>
                ))}
              </select>
            </>
          )}
          {context.canManage && (
            <button className="primary-button" onClick={onCreate}>
              {t("task.create")}
            </button>
          )}
        </div>
        <div className="pv-modes">
          {modes.map((item) => (
            <button key={item} aria-pressed={mode === item} onClick={() => setMode(item)}>
              {item}
            </button>
          ))}
        </div>
        {notice}
        {!notice && !tasks.length ? <p>{t("task.empty")}</p> : null}
        {tasks.length > 0 && (
          <>
            {(mode === "Board" || mode === "Dependency") && !linked && (
              <p role="status">
                {links.isPending ? t("common.loading") : t("views.missing")}{" "}
                {links.isError && <button onClick={() => void links.refetch()}>{t("action.retry")}</button>}
              </p>
            )}
            {mode === "Board" && (
              <>
                <div className="pv-jump">
                  {statuses.map((status, i) => (
                    <button
                      key={status}
                      onClick={() =>
                        board.current?.children[i].scrollIntoView({ block: "nearest", inline: "start" })
                      }
                    >
                      {states[status]} · {count(status).length}
                    </button>
                  ))}
                </div>
                <div className="pv-board" ref={board}>
                  {statuses.map((status) => (
                    <section
                      key={status}
                      data-status={status}
                      data-target={drag && targets[drag.status].includes(status)}
                      onDragOver={(e) => {
                        if (drag && targets[drag.status].includes(status)) e.preventDefault();
                      }}
                      onDrop={(e) => {
                        e.preventDefault();
                        if (drag) move(drag, status);
                        setDrag(null);
                      }}
                    >
                      <h3>
                        <i />
                        {states[status]} <small>{count(status).length}</small>
                      </h3>
                      {count(status).map((task) => (
                        <article
                          key={task.id}
                          data-selected={selected?.id === task.id}
                          draggable={!busy && !selected && canMove(task, context)}
                          onDragStart={(e) => {
                            e.dataTransfer.setData("text/plain", task.id);
                            setDrag(task);
                          }}
                          onDragEnd={() => setDrag(null)}
                        >
                          <div>
                            <button className="pv-title" onClick={() => open(task)}>
                              {task.title}
                            </button>
                            {badge(task)}
                            {menu(task)}
                          </div>
                          <div className="pv-meta">
                            <span>
                              <b>{name(task).slice(0, 1)}</b>
                              {name(task)}
                            </span>
                            {due(task)}
                          </div>
                        </article>
                      ))}
                    </section>
                  ))}
                </div>
              </>
            )}
            {mode === "List" && (
              <>
                <label>
                  <input type="checkbox" checked={late} onChange={(e) => setLate(e.target.checked)} />{" "}
                  {t("views.overdue")}
                </label>
                <div className="pv-row pv-sort">
                  {(["title", "assignee", "status", "effortHours", "dueDate"] as const).map((field) => (
                    <button
                      key={field}
                      onClick={() => {
                        setDirection(sort === field ? -direction : 1);
                        setSort(field);
                      }}
                    >
                      {field === "status" ? t("views.status") : t(`task.${field}`)}{" "}
                      {sort === field ? (direction === 1 ? "↑" : "↓") : ""}
                    </button>
                  ))}
                </div>
                {filtered.map((task) => (
                  <div className="pv-row" key={task.id} data-status={task.status}>
                    <button className="pv-title" onClick={() => open(task)}>
                      {task.title}
                    </button>
                    <span>{name(task)}</span>
                    <span>
                      <i />
                      {states[task.status]}
                    </span>
                    <span>{effort(task)}</span>
                    {due(task)}
                    {menu(task)}
                  </div>
                ))}
              </>
            )}
            {mode === "Dependency" && linked && (
              <Dependencies graph={graph} focus={focus} choose={setFocus} open={open} />
            )}
            {mode === "Timeline" && (
              <>
                <p>{t("views.range")}</p>
                {weeks.isError && (
                  <p role="alert">
                    {t("views.noWeeks")}{" "}
                    <button onClick={() => void weeks.refetch()}>{t("action.retry")}</button>
                  </p>
                )}
                {weeks.isPending ? (
                  <p>{t("common.loading")}</p>
                ) : (
                  <Timeline
                    tasks={filtered}
                    starts={new Map(weeks.data?.map((w) => [w.id, w.start_date]))}
                    date={date}
                    render={(task) => (
                      <button data-status={task.status} onClick={() => open(task)}>
                        <strong>
                          <i />
                          {task.title}
                        </strong>
                        <span>
                          {name(task)} · {effort(task)} · {due(task)}
                        </span>
                      </button>
                    )}
                  />
                )}
              </>
            )}
            {!filtered.length && mode !== "Dependency" && <p>{t("views.noResults")}</p>}
          </>
        )}
      </div>
      {detail && (
        <div className="pv-detail" ref={panel}>
          {detail}
        </div>
      )}
    </div>
  );
}

function Dependencies({
  graph,
  focus,
  choose,
  open,
}: {
  graph: ReturnType<typeof projectGraph>;
  focus: string;
  choose: (id: string) => void;
  open: (task: Task) => void;
}) {
  const t = useTranslations("work.views"),
    marker = useId();
  const [all, setAll] = useState<boolean>();
  const { nodes, heights } = graph;
  const current = nodes.get(focus) ?? nodes.values().next().value!;
  const list = [...nodes.values()];
  const adjacent = [...current.before, ...current.after].map((task) => task.id);
  const max = Math.max(...heights);
  const map = useRef<HTMLDivElement>(null);
  useLayoutEffect(() => {
    if (!focus) return;
    map.current
      ?.querySelector('[aria-pressed="true"]')
      ?.scrollIntoView?.({ block: "nearest", inline: "center" });
  }, [focus, all]);
  const x = (node: typeof current) => node.level * 254 + 8;
  const y = (node: typeof current) => (node.row + Math.floor((max - heights[node.level]) / 2)) * 110 + 8;
  const item = (task: Task) => (
    <button
      key={task.id}
      className="pv-node"
      data-status={task.status}
      title={task.title}
      aria-pressed={task === current.task}
      onClick={() => choose(task.id)}
    >
      <strong>{task.title}</strong>
      <span>
        <i />
        {states[task.status]}
      </span>
    </button>
  );
  return (
    <div className="pv-deps" data-all={all}>
      <div className="pv-tools">
        <select aria-label={t("focus")} value={current.task.id} onChange={(e) => choose(e.target.value)}>
          {list.map(({ task }) => (
            <option key={task.id} value={task.id}>
              {task.title}
            </option>
          ))}
        </select>
        <button className="secondary-button" onClick={() => open(current.task)}>
          {t("open")}
        </button>
        <button className="pv-show-all" onClick={() => setAll(true)}>
          {t("all")}
        </button>
        <button className="pv-show-near" onClick={() => setAll(false)}>
          {t("near")}
        </button>
      </div>
      <p>{t("summary", { tasks: nodes.size, links: list.reduce((n, node) => n + node.after.length, 0) })}</p>
      <div className="pv-map" ref={map}>
        <div style={{ position: "relative", width: heights.length * 254, height: max * 110 + 16 }}>
          <svg width="100%" height="100%" aria-hidden="true">
            <defs>
              <marker id={marker} markerWidth="6" markerHeight="6" refX="5" refY="3" orient="auto">
                <path d="M0 0L6 3L0 6Z" fill="var(--accent)" />
              </marker>
            </defs>
            {list.flatMap((node) =>
              node.after.map((task) => {
                const next = nodes.get(task.id)!;
                const a = x(node) + 200,
                  b = y(node) + 42,
                  c = x(next) - 3,
                  d = y(next) + 42;
                const path =
                  next.level - node.level > 1
                    ? `M${a} ${b}h18V${b + 53}H${c - 18}V${d}H${c}`
                    : `M${a} ${b}C${a + 30} ${b} ${c - 30} ${d} ${c} ${d}`;
                return (
                  <path
                    key={node.task.id + task.id}
                    fill="none"
                    stroke="var(--accent)"
                    strokeWidth="2"
                    opacity={!focus || node === current || next === current ? 1 : 0.25}
                    markerEnd={`url(#${marker})`}
                    d={path}
                  />
                );
              }),
            )}
          </svg>
          {list.map((node) => (
            <div
              key={node.task.id}
              data-related={adjacent.includes(node.task.id)}
              style={{ position: "absolute", left: x(node), top: y(node) }}
            >
              {item(node.task)}
            </div>
          ))}
        </div>
      </div>
      <div className="pv-near">
        <section>
          <h4>{t("before")}</h4>
          {current.before.length ? current.before.map(item) : "—"}
        </section>
        {item(current.task)}
        <section>
          <h4>{t("next")}</h4>
          {current.after.length ? current.after.map(item) : "—"}
        </section>
      </div>
    </div>
  );
}

function Timeline({
  tasks,
  starts,
  date,
  render,
}: {
  tasks: Task[];
  starts: Map<string, string>;
  date: (iso: string) => string;
  render: (task: Task) => ReactNode;
}) {
  const t = useTranslations("work.views");
  const rows = tasks
    .map((task) => {
      const start = starts.get(task.project_week_id ?? "");
      const end = task.due_date;
      return { task, start, end, week: end ? monday(end) : start ? monday(start) : "" };
    })
    .sort((a, b) => (a.end ?? a.start ?? "~").localeCompare(b.end ?? b.start ?? "~"));
  const days = rows.flatMap((r) => [r.start, r.end].filter((v): v is string => !!v).map(day));
  const min = days.length ? Math.min(...days) : 0;
  const span = days.length ? Math.max(...days) - min + 1 : 1;
  const step = Math.ceil(span / 31);
  const width = Math.max(420, Math.min(span, 31) * 58);
  const offset = (iso: string) => ((day(iso) - min) * width) / span;
  const groups = new Map<string, typeof rows>();
  for (const row of rows) {
    if (!groups.has(row.week)) groups.set(row.week, []);
    groups.get(row.week)!.push(row);
  }
  return (
    <>
      <div className="pv-time">
        <div style={{ width: width + 260 }}>
          <div className="pv-scale">
            {days.length > 0 &&
              Array.from({ length: Math.ceil(span / step) }, (_, i) => (
                <span key={i} style={{ left: (i * step * width) / span }}>
                  {date(isoDate(min + i * step))}
                </span>
              ))}
          </div>
          {rows.map(({ task, start, end }) => (
            <div className="pv-track" data-status={task.status} key={task.id}>
              {render(task)}
              <div style={{ backgroundSize: (step * width) / span + "px 100%" }}>
                {start && end && start <= end ? (
                  <b
                    title={start + " → " + end}
                    style={{
                      left: offset(start),
                      width: Math.max(3, offset(end) - offset(start) + width / span),
                    }}
                  />
                ) : end ? (
                  <b title={end} style={{ left: offset(end), width: 4 }} />
                ) : null}
                {(!start || !end || start > end) && (
                  <small>{!start ? t("noStart") : !end ? t("noEnd") : t("invalid")}</small>
                )}
              </div>
            </div>
          ))}
        </div>
      </div>
      <div className="pv-weeks">
        {[...groups].map(([week, group]) => (
          <section key={week}>
            <h4>{week ? date(week) + " – " + date(isoDate(day(week) + 6)) : t("noWeeks")}</h4>
            {group.map(({ task, start, end }) => (
              <div key={task.id}>
                {render(task)}
                <small>
                  {start ? date(start) : t("noStart")} → {end ? date(end) : t("noEnd")}
                </small>
              </div>
            ))}
          </section>
        ))}
      </div>
    </>
  );
}
