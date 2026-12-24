import * as React from "react";
import { motion } from "motion/react";
import { Bell, Check, CheckSquare, Inbox, Plus } from "lucide-react";

import { Badge } from "@/components/ui/badge";
import { EmptyState } from "@/components/ui/empty-state";
import { PaginationControls } from "@/components/ui/pagination-controls";
import { ScrollArea } from "@/components/ui/scroll-area";
import { usePrefersReducedMotion } from "@/components/ui/tree-nav-utils/use-typewriter";
import { ApiAuthError, nexusApi } from "@/lib/api";
import { humanizeSlug, stripEmojis } from "@/lib/humanize";
import { cn } from "@/lib/utils";
import type { PocketDockTask } from "@/types/nexus";

export interface PocketDockPanelProps {
  tasks: PocketDockTask[];
  onTasksUpdated?: (tasks: PocketDockTask[]) => void;
  onRefresh?: () => void;
  onAuthRequired: () => void;
  embedded?: boolean;
}

type TaskFilter = "all" | "todo" | "done";

function parseTags(serializedTags: string): string[] {
  const raw = String(serializedTags || "").trim();
  if (!raw) return [];
  if (raw.startsWith("[")) {
    try {
      const parsed = JSON.parse(raw) as unknown;
      if (Array.isArray(parsed)) {
        return parsed.map((tag) => humanizeSlug(String(tag))).filter(Boolean);
      }
    } catch {
      // Fall through to contract v2 newline-delimited format
    }
  }
  return raw
    .split(/\r?\n/)
    .map((tag) => humanizeSlug(tag.trim()))
    .filter(Boolean);
}

export function PocketDockPanel({
  tasks,
  onTasksUpdated,
  onRefresh,
  onAuthRequired,
  embedded = false,
}: PocketDockPanelProps) {
  const reducedMotion = usePrefersReducedMotion();
  const [draftTitle, setDraftTitle] = React.useState("");
  const [draftDueLocal, setDraftDueLocal] = React.useState("");
  const [draftPriority, setDraftPriority] = React.useState<number>(2);
  const [remindedTaskId, setRemindedTaskId] = React.useState<string | null>(null);
  const [filterMode, setFilterMode] = React.useState<TaskFilter>("all");
  const [taskPage, setTaskPage] = React.useState(1);
  const [busyId, setBusyId] = React.useState<string | null>(null);
  const [submittingNew, setSubmittingNew] = React.useState(false);
  const [errorMessage, setErrorMessage] = React.useState<string | null>(null);
  const inputRef = React.useRef<HTMLInputElement>(null);

  const sortedTasks = React.useMemo(() => {
    const filtered = tasks.filter((t) => {
      if (filterMode === "todo") return t.statusName === "TODO";
      if (filterMode === "done") return t.statusName === "DONE";
      return true;
    });
    return filtered.sort((a, b) => {
      if (a.statusName !== b.statusName) {
        return a.statusName === "TODO" ? -1 : 1;
      }
      if (b.priorityWeight !== a.priorityWeight) {
        return b.priorityWeight - a.priorityWeight;
      }
      return b.updatedAt - a.updatedAt;
    });
  }, [filterMode, tasks]);

  const TASK_PAGE_SIZE = 6;
  const pagedTasks = React.useMemo(() => {
    const start = (taskPage - 1) * TASK_PAGE_SIZE;
    return sortedTasks.slice(start, start + TASK_PAGE_SIZE);
  }, [sortedTasks, taskPage]);

  React.useEffect(() => {
    setTaskPage(1);
  }, [filterMode]);

  const handleToggle = async (task: PocketDockTask) => {
    setBusyId(task.id);
    setErrorMessage(null);
    const now = Date.now();
    const nextStatus: "TODO" | "DONE" =
      task.statusName === "DONE" ? "TODO" : "DONE";
    const updatedTask: PocketDockTask = {
      ...task,
      statusName: nextStatus,
      updatedAt: now,
      completedAt: nextStatus === "DONE" ? now : null,
    };

    try {
      const response = await nexusApi.pushPocketDockTasks([updatedTask]);
      if (nextStatus === "DONE") {
        // Cancel any active canonical reminders linked to this completed task
        try {
          const linked = await nexusApi.fetchReminders({ task_id: task.id, include_muted: false, page_size: 20 });
          await Promise.all(
            linked.items
              .filter((r) => !["completed", "cancelled", "expired"].includes(r.lifecycle_state))
              .map((r) => nexusApi.cancelReminder(r.id, { scope: "series", source_interface: "pocketdock" })),
          );
        } catch {
          // Non-fatal if canonical reminder cleanup fails offline
        }
      }
      onTasksUpdated?.(response.tasks);
      onRefresh?.();
    } catch (error) {
      if (error instanceof ApiAuthError) {
        onAuthRequired();
      } else {
        setErrorMessage(
          error instanceof Error ? error.message : "Failed to update task",
        );
      }
    } finally {
      setBusyId(null);
    }
  };

  const handleQuickAdd = async (event: React.FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const trimmed = draftTitle.trim();
    if (!trimmed) {
      return;
    }

    setSubmittingNew(true);
    setErrorMessage(null);
    const now = Date.now();
    const parsedDueMs = draftDueLocal ? new Date(draftDueLocal).getTime() : null;
    const dueMs = parsedDueMs && Number.isFinite(parsedDueMs) ? parsedDueMs : null;
    const newTask: PocketDockTask = {
      id: crypto.randomUUID(),
      title: trimmed,
      notes: null,
      statusName: "TODO",
      priorityWeight: draftPriority,
      dueAt: dueMs,
      serializedTags: '["nexus"]',
      sourcePocketItemId: null,
      createdAt: now,
      updatedAt: now,
      completedAt: null,
    };

    try {
      const response = await nexusApi.pushPocketDockTasks([newTask]);
      if (dueMs) {
        try {
          await nexusApi.createReminder({
            title: trimmed,
            task_id: newTask.id,
            scheduled_at_ms: dueMs,
            priority: draftPriority >= 3 ? "high" : draftPriority === 1 ? "low" : "normal",
            source_interface: "pocketdock",
            idempotency_key: `pd-add:${newTask.id}:${dueMs}`,
          });
        } catch (remErr) {
          if (remErr instanceof ApiAuthError) {
            onAuthRequired();
          } else {
            setErrorMessage(
              `Task saved, but linked reminder could not be scheduled: ${
                remErr instanceof Error ? remErr.message : "unknown error"
              }`,
            );
          }
        }
      }
      setDraftTitle("");
      setDraftDueLocal("");
      onTasksUpdated?.(response.tasks);
      onRefresh?.();
    } catch (error) {
      if (error instanceof ApiAuthError) {
        onAuthRequired();
      } else {
        setErrorMessage(
          error instanceof Error ? error.message : "Failed to add task",
        );
      }
    } finally {
      setSubmittingNew(false);
    }
  };

  const handleQuickRemindTask = async (task: PocketDockTask) => {
    setBusyId(task.id);
    setErrorMessage(null);
    try {
      const targetMs = task.dueAt && task.dueAt > Date.now() ? task.dueAt : Date.now() + 60 * 60_000;
      const bucket = Math.floor(targetMs / 60_000);
      await nexusApi.createReminder({
        title: stripEmojis(task.title),
        task_id: task.id,
        scheduled_at_ms: targetMs,
        priority: task.priorityWeight >= 3 ? "high" : "normal",
        source_interface: "pocketdock",
        idempotency_key: `pd-quick:${task.id}:${bucket}`,
      });
      setRemindedTaskId(task.id);
      window.setTimeout(() => setRemindedTaskId((cur) => (cur === task.id ? null : cur)), 2500);
    } catch (error) {
      if (error instanceof ApiAuthError) {
        onAuthRequired();
      } else {
        setErrorMessage(error instanceof Error ? error.message : "Failed to create linked reminder");
      }
    } finally {
      setBusyId(null);
    }
  };

  const todoCount = tasks.filter((t) => t.statusName === "TODO").length;
  const doneCount = tasks.length - todoCount;
  const completionPct =
    tasks.length > 0 ? Math.round((doneCount / tasks.length) * 100) : 0;

  return (
    <motion.section
      initial={reducedMotion ? false : { opacity: 0, y: 8 }}
      animate={{ opacity: 1, y: 0 }}
      transition={{ duration: 0.24, delay: 0.18, ease: "easeOut" }}
      aria-label="PocketDock Tasks"
      className={cn(
        "@container flex min-w-0 flex-col overflow-hidden",
        embedded
          ? "rounded-lg border border-[var(--border-subtle)] bg-[var(--surface-1)]/60"
          : "surface-card transition-colors duration-200 hover:border-[var(--border-default)] lg:h-[540px]",
      )}
    >
      {!embedded && (
        <header className="flex h-12 shrink-0 items-center justify-between gap-2 border-b border-[var(--border-subtle)] px-4">
          <div className="flex min-w-0 items-center gap-2">
            <CheckSquare
              className="size-4 shrink-0 text-[var(--text-secondary)]"
              strokeWidth={1.5}
            />
            <h2 className="truncate text-sm font-medium text-[var(--text-primary)]">
              PocketDock
            </h2>
          </div>
          <Badge variant="neutral" className="font-mono-tabular">
            {todoCount} open / {tasks.length}
          </Badge>
        </header>
      )}

      <form
        onSubmit={handleQuickAdd}
        className="space-y-2 border-b border-[var(--border-subtle)] px-4 py-3"
      >
        <div className="flex items-center gap-2">
          <input
            ref={inputRef}
            type="text"
            value={draftTitle}
            onChange={(event) => setDraftTitle(event.target.value)}
            placeholder="Quick add PocketDock task..."
            aria-label="Quick add PocketDock task"
            disabled={submittingNew}
            className="h-9 min-w-0 flex-1 rounded-lg border border-[var(--border-default)] bg-[var(--bg-base)] px-3 text-[13px] text-[var(--text-primary)] placeholder:text-[var(--text-muted)] focus:border-[var(--accent-signal)] focus:outline-none disabled:opacity-50"
          />
          <button
            type="submit"
            disabled={submittingNew || draftTitle.trim().length === 0}
            aria-label="Add task"
            className="inline-flex h-9 shrink-0 items-center gap-1.5 rounded-lg border border-[var(--border-default)] bg-[var(--surface-2)] px-3 text-[13px] font-medium text-[var(--text-primary)] transition-colors duration-150 hover:border-[var(--border-strong)] hover:bg-[var(--surface-3)] disabled:cursor-not-allowed disabled:opacity-40"
          >
            <Plus className="size-4" strokeWidth={1.5} />
            <span>Add</span>
          </button>
        </div>

        <div className="flex flex-wrap items-center justify-between gap-2 text-[11px]">
          <div className="flex flex-wrap items-center gap-1.5">
            <span className="text-[var(--text-muted)]">Priority:</span>
            {[1, 2, 3].map((pw) => (
              <button
                key={pw}
                type="button"
                onClick={() => setDraftPriority(pw)}
                className={cn(
                  "rounded border px-1.5 py-0.5 font-mono-tabular transition-colors",
                  draftPriority === pw
                    ? "border-[var(--accent-signal)] bg-[var(--accent-signal)]/20 text-[var(--text-primary)]"
                    : "border-[var(--border-subtle)] text-[var(--text-secondary)] hover:text-[var(--text-primary)]",
                )}
              >
                P{pw}
              </button>
            ))}
            <input
              type="datetime-local"
              value={draftDueLocal}
              onChange={(e) => setDraftDueLocal(e.target.value)}
              aria-label="Optional task reminder time"
              title="Optional due & canonical reminder time"
              className="h-6 rounded border border-[var(--border-default)] bg-[var(--bg-base)] px-1.5 font-mono text-[10px] text-[var(--text-secondary)]"
            />
          </div>

          <div className="flex items-center gap-1">
            {(["all", "todo", "done"] as const).map((mode) => (
              <button
                key={mode}
                type="button"
                onClick={() => setFilterMode(mode)}
                className={cn(
                  "rounded px-1.5 py-0.5 capitalize transition-colors",
                  filterMode === mode
                    ? "bg-[var(--surface-2)] font-medium text-[var(--text-primary)]"
                    : "text-[var(--text-muted)] hover:text-[var(--text-secondary)]",
                )}
              >
                {mode}
              </button>
            ))}
          </div>
        </div>
      </form>

      {tasks.length > 0 && (
        <div className="flex shrink-0 items-center gap-2 border-b border-[var(--border-subtle)] bg-[var(--bg-base)]/40 px-4 py-1.5 text-[11px] text-[var(--text-muted)]">
          <div className="h-1.5 flex-1 overflow-hidden rounded-full bg-[var(--surface-3)]">
            <div
              className="h-full rounded-full bg-[var(--status-success)] transition-all duration-300"
              style={{ width: `${completionPct}%` }}
            />
          </div>
          <span className="font-mono-tabular">{completionPct}% done</span>
        </div>
      )}

      {errorMessage && (
        <div
          role="alert"
          className="flex shrink-0 items-center justify-between gap-2 border-b border-[var(--status-danger)]/30 bg-[var(--status-danger-bg)] px-4 py-2 text-xs text-[#fca5a5]"
        >
          <span className="min-w-0 truncate">{errorMessage}</span>
          <button
            type="button"
            onClick={() => setErrorMessage(null)}
            className="shrink-0 font-medium underline underline-offset-2 hover:text-[var(--text-primary)]"
          >
            Dismiss
          </button>
        </div>
      )}

      <ScrollArea className="min-h-0 flex-1">
        {sortedTasks.length === 0 ? (
          <div className="p-4">
            <EmptyState
              icon={<Inbox className="size-4" strokeWidth={1.5} />}
              title={
                tasks.length === 0
                  ? "No PocketDock tasks synced yet"
                  : `No ${filterMode} tasks`
              }
              description={
                tasks.length === 0
                  ? "Add your first priority above or refresh when PocketDock is reachable."
                  : "Switch filter above to view your remaining priorities."
              }
              action={
                tasks.length === 0
                  ? {
                      label: "Add first task",
                      onClick: () => inputRef.current?.focus(),
                    }
                  : {
                      label: "Show all",
                      onClick: () => setFilterMode("all"),
                    }
              }
            />
          </div>
        ) : (
          <div className="flex flex-col">
            <ul className="divide-y divide-[var(--border-subtle)]">
              {pagedTasks.map((task) => {
              const isDone = task.statusName === "DONE";
              const nextStatus = isDone ? "TODO" : "DONE";
              const tags = parseTags(task.serializedTags);
              const isBusy = busyId === task.id;
              const cleanTitle = stripEmojis(task.title);
              const cleanNotes = task.notes ? stripEmojis(task.notes) : null;

              return (
                <li
                  key={task.id}
                  className="flex items-start gap-3 px-4 py-3 transition-colors duration-150 hover:bg-[var(--surface-2)]/50"
                >
                  <button
                    type="button"
                    disabled={isBusy}
                    onClick={() => void handleToggle(task)}
                    aria-label={`Mark ${cleanTitle} as ${nextStatus}`}
                    aria-pressed={isDone}
                    className={cn(
                      "mt-0.5 inline-flex size-5 shrink-0 items-center justify-center rounded-md border transition-colors duration-150 disabled:opacity-40",
                      isDone
                        ? "border-[var(--accent-signal)] bg-[var(--accent-signal)] text-white"
                        : "border-[var(--border-strong)] bg-[var(--bg-base)] text-transparent hover:border-[var(--accent-soft)]",
                    )}
                  >
                    <Check className="size-3.5" strokeWidth={2} />
                  </button>

                  <div className="min-w-0 flex-1">
                    <div className="flex items-baseline justify-between gap-2">
                      <span
                        className={cn(
                          "text-[13px] leading-snug",
                          isDone
                            ? "text-[var(--text-muted)] line-through"
                            : "font-medium text-[var(--text-primary)]",
                        )}
                      >
                        {cleanTitle}
                      </span>
                      <div className="flex shrink-0 items-center gap-1.5">
                        {!isDone && (
                          <button
                            type="button"
                            disabled={isBusy}
                            onClick={() => void handleQuickRemindTask(task)}
                            title={task.dueAt ? "Create reminder at task due time" : "Create reminder in +1 hour"}
                            aria-label={`Set reminder for ${cleanTitle}`}
                            className={cn(
                              "inline-flex h-5 items-center gap-0.5 rounded border px-1.5 font-mono text-[10px] transition-colors disabled:opacity-40",
                              remindedTaskId === task.id
                                ? "border-[var(--memphis-ink-border)] bg-[var(--memphis-mint)] font-bold text-[#171717]"
                                : "border-[var(--border-subtle)] text-[var(--text-muted)] hover:border-[var(--border-strong)] hover:text-[var(--text-primary)]",
                            )}
                          >
                            <Bell className="size-2.5" />
                            <span>{remindedTaskId === task.id ? "Set" : "Remind"}</span>
                          </button>
                        )}
                        <span className="font-mono-tabular text-xs text-[var(--text-muted)]">
                          P{task.priorityWeight}
                        </span>
                      </div>
                    </div>
                    {(cleanNotes || tags.length > 0) && (
                      <div className="mt-1.5 flex flex-wrap items-center gap-1.5">
                        {cleanNotes && (
                          <span className="truncate text-xs text-[var(--text-secondary)]">
                            {cleanNotes}
                          </span>
                        )}
                        {tags.map((tag) => (
                          <Badge key={tag} variant="neutral">
                            {tag}
                          </Badge>
                        ))}
                      </div>
                    )}
                  </div>
                </li>
              );
            })}
            </ul>
          </div>
        )}
      </ScrollArea>
      {sortedTasks.length > TASK_PAGE_SIZE && (
        <div className="shrink-0 border-t border-[var(--border-subtle)] bg-[var(--surface-inset)]/45">
          <PaginationControls
            page={taskPage}
            pageSize={TASK_PAGE_SIZE}
            totalItems={sortedTasks.length}
            onPageChange={setTaskPage}
            itemLabel="tasks"
            className="px-4 py-2.5"
          />
        </div>
      )}
    </motion.section>
  );
}

export default PocketDockPanel;
