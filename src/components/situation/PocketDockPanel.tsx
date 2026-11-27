import * as React from "react";
import { Check, Plus } from "lucide-react";

import { ApiAuthError, nexusApi } from "@/lib/api";
import { cn } from "@/lib/utils";
import type { PocketDockTask } from "@/types/nexus";

export interface PocketDockPanelProps {
  tasks: PocketDockTask[];
  onTasksUpdated?: (tasks: PocketDockTask[]) => void;
  onRefresh?: () => void;
  onAuthRequired: () => void;
}

function parseTags(serializedTags: string): string[] {
  try {
    const parsed = JSON.parse(serializedTags) as unknown;
    return Array.isArray(parsed) ? parsed.map(String) : [];
  } catch {
    return [];
  }
}

export function PocketDockPanel({
  tasks,
  onTasksUpdated,
  onRefresh,
  onAuthRequired,
}: PocketDockPanelProps) {
  const [draftTitle, setDraftTitle] = React.useState("");
  const [busyId, setBusyId] = React.useState<string | null>(null);
  const [submittingNew, setSubmittingNew] = React.useState(false);
  const [errorMessage, setErrorMessage] = React.useState<string | null>(null);

  const sortedTasks = React.useMemo(() => {
    return [...tasks].sort((a, b) => {
      if (a.statusName !== b.statusName) {
        return a.statusName === "TODO" ? -1 : 1;
      }
      if (b.priorityWeight !== a.priorityWeight) {
        return b.priorityWeight - a.priorityWeight;
      }
      return b.updatedAt - a.updatedAt;
    });
  }, [tasks]);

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
    const newTask: PocketDockTask = {
      id: crypto.randomUUID(),
      title: trimmed,
      notes: null,
      statusName: "TODO",
      priorityWeight: 2,
      dueAt: null,
      serializedTags: '["nexus"]',
      sourcePocketItemId: null,
      createdAt: now,
      updatedAt: now,
      completedAt: null,
    };

    try {
      const response = await nexusApi.pushPocketDockTasks([newTask]);
      setDraftTitle("");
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

  const todoCount = tasks.filter((t) => t.statusName === "TODO").length;

  return (
    <section
      aria-label="PocketDock Tasks"
      className="flex flex-col overflow-hidden rounded-md border border-white/[0.08] bg-[#0e0e12]"
    >
      <div className="flex items-baseline justify-between gap-2 border-b border-white/[0.08] px-4 py-3">
        <h2 className="text-sm font-medium text-[#ededec]">PocketDock</h2>
        <span className="font-mono-tabular text-xs text-[#8e8e93]">
          {todoCount} open / {tasks.length}
        </span>
      </div>

      <form
        onSubmit={handleQuickAdd}
        className="flex items-center gap-2 border-b border-white/[0.08] px-4 py-2.5"
      >
        <input
          type="text"
          value={draftTitle}
          onChange={(event) => setDraftTitle(event.target.value)}
          placeholder="Quick add PocketDock task..."
          aria-label="Quick add PocketDock task"
          disabled={submittingNew}
          className="min-w-0 flex-1 rounded border border-white/[0.08] bg-[#09090b] px-2.5 py-1.5 text-xs text-[#ededec] placeholder:text-[#52525b] focus:border-[#2b7fff] focus:outline-none disabled:opacity-50"
        />
        <button
          type="submit"
          disabled={submittingNew || draftTitle.trim().length === 0}
          aria-label="Add task"
          className="inline-flex h-7 shrink-0 items-center gap-1 rounded border border-white/[0.16] bg-[#141419] px-2.5 text-xs font-medium text-[#ededec] transition-colors duration-150 hover:border-white/[0.32] disabled:cursor-not-allowed disabled:opacity-40"
        >
          <Plus className="size-3.5" />
          <span>Add</span>
        </button>
      </form>

      {errorMessage && (
        <div
          role="alert"
          className="border-b border-white/[0.08] px-4 py-2 text-xs text-[#dc2626]"
        >
          {errorMessage}
        </div>
      )}

      {sortedTasks.length === 0 ? (
        <p className="px-4 py-6 text-xs text-[#8e8e93]">
          No PocketDock tasks synced yet.
        </p>
      ) : (
        <ul className="divide-y divide-white/[0.08]">
          {sortedTasks.map((task) => {
            const isDone = task.statusName === "DONE";
            const nextStatus = isDone ? "TODO" : "DONE";
            const tags = parseTags(task.serializedTags);
            const isBusy = busyId === task.id;

            return (
              <li
                key={task.id}
                className="flex items-start gap-3 px-4 py-2.5 transition-colors duration-150 hover:bg-[#141419]/60"
              >
                <button
                  type="button"
                  disabled={isBusy}
                  onClick={() => void handleToggle(task)}
                  aria-label={`Mark ${task.title} as ${nextStatus}`}
                  aria-pressed={isDone}
                  className={cn(
                    "mt-0.5 inline-flex size-4 shrink-0 items-center justify-center rounded border transition-colors duration-150 disabled:opacity-40",
                    isDone
                      ? "border-[#ededec] bg-[#ededec] text-[#09090b]"
                      : "border-white/[0.24] bg-[#09090b] text-transparent hover:border-white/[0.45]",
                  )}
                >
                  <Check className="size-3" />
                </button>

                <div className="min-w-0 flex-1">
                  <div className="flex items-baseline justify-between gap-2">
                    <span
                      className={cn(
                        "text-xs",
                        isDone
                          ? "text-[#52525b] line-through"
                          : "text-[#ededec]",
                      )}
                    >
                      {task.title}
                    </span>
                    <span className="shrink-0 font-mono-tabular text-[11px] text-[#52525b]">
                      P{task.priorityWeight}
                    </span>
                  </div>
                  {(task.notes || tags.length > 0) && (
                    <div className="mt-1 flex flex-wrap items-center gap-1.5 text-[11px] text-[#8e8e93]">
                      {task.notes && (
                        <span className="truncate">{task.notes}</span>
                      )}
                      {tags.map((tag) => (
                        <span
                          key={tag}
                          className="rounded border border-white/[0.08] bg-[#09090b] px-1.5 py-0 font-mono text-[10px] text-[#8e8e93]"
                        >
                          {tag}
                        </span>
                      ))}
                    </div>
                  )}
                </div>
              </li>
            );
          })}
        </ul>
      )}
    </section>
  );
}

export default PocketDockPanel;
