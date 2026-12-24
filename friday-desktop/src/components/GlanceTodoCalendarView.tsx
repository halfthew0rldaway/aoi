import * as React from "react";
import { Check, CheckCircle2, ChevronLeft, ChevronRight, Plus, Trash2 } from "lucide-react";
import { soundManager } from "../lib/sfx";
import type { DesktopSettings } from "../types";

export interface GlanceTodoItem {
  id: string;
  text: string;
  done: boolean;
  time?: string;
  source?: "pocketdock" | "local";
}

export interface GlanceCalEvent {
  id: string;
  title: string;
  dateStr: string;
  timeStr: string;
}

export interface GlanceTodoCalendarViewProps {
  initialView: "tasks" | "calendar";
  today: Date;
  settings: DesktopSettings;
  todos: GlanceTodoItem[];
  todoSynced: "synced" | "local" | "syncing";
  calEvents: GlanceCalEvent[];
  calMonthOffset: number;
  setCalMonthOffset: React.Dispatch<React.SetStateAction<number>>;
  selectedCalDay: number | null;
  setSelectedCalDay: (day: number | null) => void;
  addingTodo: boolean;
  setAddingTodo: React.Dispatch<React.SetStateAction<boolean>>;
  newTodo: string;
  setNewTodo: (v: string) => void;
  newTodoDate: string;
  setNewTodoDate: React.Dispatch<React.SetStateAction<string>>;
  onSaveTodos: (next: GlanceTodoItem[]) => void;
}

function getMonthGrid(
  now: Date,
  weekStartsOn: "monday" | "sunday" = "monday",
): { label: string; cells: Array<{ day: number; inMonth: boolean; isToday: boolean }> } {
  const year = now.getFullYear();
  const month = now.getMonth();
  const first = new Date(year, month, 1);
  const startOffset = weekStartsOn === "sunday" ? first.getDay() : (first.getDay() + 6) % 7;
  const daysInMonth = new Date(year, month + 1, 0).getDate();
  const cells: Array<{ day: number; inMonth: boolean; isToday: boolean }> = [];
  for (let i = 0; i < startOffset; i += 1) {
    cells.push({ day: 0, inMonth: false, isToday: false });
  }
  for (let d = 1; d <= daysInMonth; d += 1) {
    cells.push({ day: d, inMonth: true, isToday: d === now.getDate() });
  }
  return {
    label: now.toLocaleDateString("en-US", { month: "long", year: "numeric" }),
    cells,
  };
}

function toDateKey(d: Date): string {
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
}

function formatShortDueDate(iso?: string): string {
  if (!iso) return "";
  const m = iso.match(/^(\d{4})-(\d{2})-(\d{2})/);
  if (!m) return iso.slice(0, 8);
  const d = new Date(Number(m[1]), Number(m[2]) - 1, Number(m[3]));
  return d.toLocaleDateString("en-US", { month: "short", day: "numeric" });
}

function extractTimeLabel(iso?: string): string {
  if (!iso) return "All day";
  const m = iso.match(/T(\d{2}:\d{2})/);
  return m ? m[1] : "Today";
}

type TaskFilter = "today" | "scheduled" | "all";

export function GlanceTodoCalendarView({
  initialView,
  today,
  settings,
  todos,
  todoSynced,
  calEvents,
  calMonthOffset,
  setCalMonthOffset,
  selectedCalDay,
  setSelectedCalDay,
  addingTodo,
  setAddingTodo,
  newTodo,
  setNewTodo,
  newTodoDate,
  setNewTodoDate,
  onSaveTodos,
}: GlanceTodoCalendarViewProps) {
  const [view, setView] = React.useState<"tasks" | "calendar">(initialView);
  const [taskFilter, setTaskFilter] = React.useState<TaskFilter>("all");

  React.useEffect(() => {
    setView(initialView);
  }, [initialView]);

  const todayKey = toDateKey(today);
  const viewDate = new Date(today.getFullYear(), today.getMonth() + calMonthOffset, 1);
  const isCurrentMonth =
    viewDate.getFullYear() === today.getFullYear() && viewDate.getMonth() === today.getMonth();
  const grid = getMonthGrid(
    isCurrentMonth ? today : new Date(viewDate.getFullYear(), viewDate.getMonth(), 1),
    settings.weekStartsOn,
  );
  const monthPrefix = `${viewDate.getFullYear()}-${String(viewDate.getMonth() + 1).padStart(2, "0")}`;

  const activeDayNum = selectedCalDay ?? (isCurrentMonth ? today.getDate() : 1);
  const activeDateKey = `${monthPrefix}-${String(activeDayNum).padStart(2, "0")}`;
  const activeDateObj = new Date(viewDate.getFullYear(), viewDate.getMonth(), activeDayNum);

  const eventDayNums = new Set(
    calEvents.filter((ev) => ev.dateStr.startsWith(monthPrefix)).map((ev) => Number(ev.dateStr.slice(8, 10))),
  );
  const taskDayStatus = new Map<number, "pending" | "done">();
  for (const t of todos) {
    if (t.time && t.time.startsWith(monthPrefix)) {
      const dayNum = Number(t.time.slice(8, 10));
      if (dayNum >= 1 && dayNum <= 31) {
        const prev = taskDayStatus.get(dayNum);
        if (!t.done || !prev) taskDayStatus.set(dayNum, t.done ? "done" : "pending");
      }
    }
  }

  const pendingTodos = todos.filter((t) => !t.done);
  const todayTodos = todos.filter((t) => !t.time || t.time.startsWith(todayKey));
  const scheduledTodos = todos.filter((t) => Boolean(t.time));
  const shownTodos =
    taskFilter === "today" ? todayTodos : taskFilter === "scheduled" ? scheduledTodos : todos;

  const dayAgendaEvents = calEvents.filter((ev) => ev.dateStr === activeDateKey);
  const dayAgendaTasks = todos.filter((t) => t.time && t.time.startsWith(activeDateKey));
  const totalDayItems = dayAgendaEvents.length + dayAgendaTasks.length;

  const handleCreateTodo = (e: React.FormEvent) => {
    e.preventDefault();
    if (!newTodo.trim()) return;
    onSaveTodos([
      {
        id: String(Date.now()),
        text: newTodo.trim(),
        done: false,
        time: newTodoDate || (view === "calendar" ? activeDateKey : undefined),
        source: "local",
      },
      ...todos,
    ]);
    soundManager.playEvent("todo.add", settings);
    setNewTodo("");
    setAddingTodo(false);
  };

  if (view === "calendar") {
    return (
      <div className="fd-gt-layout">
        {/* Left: spacious month grid */}
        <div className="fd-gt-card fd-gt-cal-left">
          <div className="fd-row-between" style={{ marginBottom: 6 }}>
            <span className="fd-gt-month-title">{grid.label}</span>
            <div className="fd-row-gap" style={{ gap: 4 }}>
              <button
                type="button"
                className="fd-cal-nav-btn"
                onClick={() => {
                  setCalMonthOffset((o) => o - 1);
                  setSelectedCalDay(null);
                }}
                aria-label="Previous month"
              >
                <ChevronLeft size={11} />
              </button>
              <button
                type="button"
                className="fd-cal-nav-btn"
                onClick={() => {
                  setCalMonthOffset((o) => o + 1);
                  setSelectedCalDay(null);
                }}
                aria-label="Next month"
              >
                <ChevronRight size={11} />
              </button>
            </div>
          </div>

          <div className="fd-mini-cal-grid fd-gt-cal-grid">
            {(settings.weekStartsOn === "sunday"
              ? ["S", "M", "T", "W", "T", "F", "S"]
              : ["M", "T", "W", "T", "F", "S", "S"]
            ).map((h, i) => (
              <span key={i} className="fd-mini-cal-head">
                {h}
              </span>
            ))}
            {grid.cells.map((c, i) => {
              const isTodayCell = isCurrentMonth && c.isToday;
              const isSelected = c.inMonth && activeDayNum === c.day;
              const taskSt = c.inMonth ? taskDayStatus.get(c.day) : undefined;
              const hasEv = c.inMonth && eventDayNums.has(c.day);
              return (
                <button
                  key={i}
                  type="button"
                  disabled={!c.inMonth}
                  onClick={() => {
                    if (!c.inMonth) return;
                    setSelectedCalDay(c.day);
                    setNewTodoDate(`${monthPrefix}-${String(c.day).padStart(2, "0")}`);
                  }}
                  className={`fd-gt-day-cell ${isSelected ? "selected" : isTodayCell ? "today" : ""}`}
                >
                  <span>{c.inMonth ? c.day : ""}</span>
                  {(taskSt || hasEv) && (
                    <i
                      className={`fd-cal-dot ${
                        taskSt === "pending" ? "dot-pending" : taskSt === "done" ? "dot-done" : "dot-event"
                      }`}
                      aria-hidden="true"
                    />
                  )}
                </button>
              );
            })}
          </div>
        </div>

        {/* Right: selected day hero + vertical color-accented agenda */}
        <div className="fd-gt-card fd-gt-agenda-right">
          <div className="fd-row-between" style={{ gap: 8 }}>
            <div>
              <div className="fd-ga-kicker">
                {activeDateObj.toLocaleDateString("en-US", { weekday: "long" })}
                <br />
                {grid.label}
              </div>
            </div>
            <div className="fd-row-gap" style={{ gap: 6 }}>
              <div className="fd-gt-switch">
                <button type="button" onClick={() => setView("tasks")}>Tasks</button>
                <button type="button" className="active" onClick={() => setView("calendar")}>Calendar</button>
              </div>
              <button
                type="button"
                className="fd-gt-add-circle"
                onClick={() => {
                  setNewTodoDate(activeDateKey);
                  setAddingTodo((v) => !v);
                }}
                aria-label="Add task for day"
              >
                <Plus size={13} />
              </button>
            </div>
          </div>

          {addingTodo && (
            <form className="fd-todo-add-form" onSubmit={handleCreateTodo} style={{ marginTop: 6 }}>
              <input
                value={newTodo}
                onChange={(e) => setNewTodo(e.target.value)}
                placeholder={`New task for ${formatShortDueDate(activeDateKey)}…`}
                className="fd-input fd-todo-input"
                autoFocus
              />
            </form>
          )}

          <div className="fd-gt-agenda-body">
            <div className="fd-gt-day-hero">
              <div className="fd-gt-big-day">{activeDayNum}</div>
              <div className="fd-ga-num-sub">
                {totalDayItems} {totalDayItems === 1 ? "item" : "items"}
              </div>
            </div>

            <div className="fd-gt-agenda-list fd-chat-scroll">
              {totalDayItems === 0 ? (
                <div className="fd-gt-agenda-empty">No events or tasks due on this day.</div>
              ) : (
                <>
                  {dayAgendaEvents.map((ev) => (
                    <div key={ev.id} className="fd-gt-agenda-row accent-blue">
                      <span className="fd-gt-agenda-time">{ev.timeStr || "All day"}</span>
                      <div style={{ minWidth: 0, flex: 1 }}>
                        <div className="fd-gt-agenda-title fd-truncate">{ev.title}</div>
                        <div className="fd-gt-agenda-tag blue">Calendar</div>
                      </div>
                    </div>
                  ))}
                  {dayAgendaTasks.map((t) => (
                    <div key={t.id} className={`fd-gt-agenda-row ${t.done ? "accent-green" : "accent-purple"}`}>
                      <span className="fd-gt-agenda-time">{extractTimeLabel(t.time)}</span>
                      <div style={{ minWidth: 0, flex: 1 }}>
                        <div className={`fd-gt-agenda-title fd-truncate ${t.done ? "fd-done" : ""}`}>{t.text}</div>
                        <div className={`fd-gt-agenda-tag ${t.done ? "green" : "purple"}`}>
                          {t.source === "pocketdock" ? "PocketDock" : "Task"}
                        </div>
                      </div>
                      <button
                        type="button"
                        className={`fd-gt-ring sm ${t.done ? "checked green" : "purple"}`}
                        onClick={() => {
                          const nextDone = !t.done;
                          if (nextDone) soundManager.playEvent("todo.complete", settings);
                          onSaveTodos(todos.map((x) => (x.id === t.id ? { ...x, done: nextDone } : x)));
                        }}
                        aria-label={t.done ? "Mark incomplete" : "Mark complete"}
                      >
                        {t.done && <Check size={9} />}
                      </button>
                    </div>
                  ))}
                </>
              )}
            </div>
          </div>
        </div>
      </div>
    );
  }

  return (
    <div className="fd-gt-layout">
      {/* Left: Date + giant pending/total fraction */}
      <div className="fd-gt-card fd-gt-task-summary">
        <div className="fd-row-between" style={{ alignItems: "flex-start" }}>
          <div className="fd-ga-kicker">
            Today,
            <br />
            {today.toLocaleDateString("en-US", { weekday: "long", month: "long", day: "numeric" })}
          </div>
          <button
            type="button"
            className="fd-gt-add-circle"
            onClick={() => setAddingTodo((v) => !v)}
            aria-label="Add new task"
          >
            <Plus size={13} />
          </button>
        </div>
        <div className="fd-gt-fraction-wrap">
          <div className="fd-gt-big-num">
            {pendingTodos.length}
            <span className="fd-gt-denom">/{todos.length}</span>
          </div>
          <div className="fd-ga-num-sub">
            to do · {todoSynced === "synced" ? "PocketDock" : "Local"}
          </div>
        </div>
      </div>

      {/* Right: filter pills + ring-checkbox task rows + Calendar switcher */}
      <div className="fd-gs-right">
        <div className="fd-row-between" style={{ gap: 6 }}>
          <div className="fd-ga-filters">
            <button
              type="button"
              className={`fd-ga-pill ${taskFilter === "today" ? "active" : ""}`}
              onClick={() => setTaskFilter("today")}
            >
              Today · {todayTodos.length}
            </button>
            <button
              type="button"
              className={`fd-ga-pill ${taskFilter === "scheduled" ? "active" : ""}`}
              onClick={() => setTaskFilter("scheduled")}
            >
              Scheduled · {scheduledTodos.length}
            </button>
            <button
              type="button"
              className={`fd-ga-pill ${taskFilter === "all" ? "active" : ""}`}
              onClick={() => setTaskFilter("all")}
            >
              All · {todos.length}
            </button>
          </div>
          <div className="fd-gt-switch">
            <button type="button" className="active" onClick={() => setView("tasks")}>Tasks</button>
            <button type="button" onClick={() => setView("calendar")}>Calendar</button>
          </div>
        </div>

        {addingTodo && (
          <form className="fd-todo-add-form" onSubmit={handleCreateTodo}>
            <input
              value={newTodo}
              onChange={(e) => setNewTodo(e.target.value)}
              placeholder="Task title…"
              className="fd-input fd-todo-input"
              autoFocus
            />
            <button
              type="button"
              className="fd-todo-due"
              style={{ border: "none", cursor: "pointer" }}
              onClick={() => setNewTodoDate((cur) => (cur ? "" : todayKey))}
            >
              {newTodoDate ? formatShortDueDate(newTodoDate) : "No date"}
            </button>
          </form>
        )}

        <div className="fd-gt-task-card fd-chat-scroll">
          {shownTodos.length === 0 ? (
            <div className="fd-nc-empty fd-ga-empty">
              <CheckCircle2 size={16} className="fd-ok" />
              <span>All clear · No tasks in this view</span>
            </div>
          ) : (
            shownTodos.slice(0, 12).map((t, idx) => {
              const tone = t.done
                ? "green"
                : t.source === "pocketdock"
                  ? idx % 2 === 0
                    ? "blue"
                    : "amber"
                  : "amber";
              return (
                <div key={t.id} className={`fd-gt-task-row ${t.done ? "done" : ""}`}>
                  <button
                    type="button"
                    className={`fd-gt-ring ${tone} ${t.done ? "checked" : ""}`}
                    onClick={() => {
                      const nextDone = !t.done;
                      if (nextDone) {
                        soundManager.playEvent("todo.complete", settings);
                        window.dispatchEvent(
                          new CustomEvent("friday-mascot-event", { detail: { eventId: "activity.task_complete" } }),
                        );
                      }
                      onSaveTodos(todos.map((x) => (x.id === t.id ? { ...x, done: nextDone } : x)));
                    }}
                    aria-label={t.done ? "Mark incomplete" : "Mark complete"}
                  >
                    {t.done && <Check size={9} />}
                  </button>
                  <div
                    className="fd-gt-task-body"
                    onClick={() => {
                      const nextDone = !t.done;
                      if (nextDone) soundManager.playEvent("todo.complete", settings);
                      onSaveTodos(todos.map((x) => (x.id === t.id ? { ...x, done: nextDone } : x)));
                    }}
                  >
                    <div className={`fd-gt-task-title fd-truncate ${t.done ? "fd-done" : ""}`}>{t.text}</div>
                    <div className="fd-gt-task-sub">
                      {t.time ? formatShortDueDate(t.time) : "No due date"}
                    </div>
                  </div>
                  <span className={`fd-gt-tag ${tone}`}>
                    {t.done ? "Done" : t.source === "pocketdock" ? "PocketDock" : "Personal"}
                  </span>
                  <button
                    type="button"
                    className="fd-icon-btn fd-todo-del"
                    onClick={() => {
                      soundManager.playEvent("todo.delete", settings);
                      onSaveTodos(todos.filter((x) => x.id !== t.id));
                    }}
                    aria-label="Delete"
                  >
                    <Trash2 size={10} />
                  </button>
                </div>
              );
            })
          )}
        </div>
      </div>
    </div>
  );
}
