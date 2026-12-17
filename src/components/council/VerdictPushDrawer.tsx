import * as React from "react";
import { Plus, Send, X } from "lucide-react";

import { ScrollArea } from "@/components/ui/scroll-area";
import { ApiAuthError, nexusApi } from "@/lib/api";
import { stripEmojis } from "@/lib/humanize";
import { extractVerdictTasks } from "@/lib/verdict-parser";
import type { CouncilStagePayload, PocketDockTask } from "@/types/nexus";

export interface VerdictPushDrawerProps {
  open: boolean;
  verdict: CouncilStagePayload | null;
  onClose: () => void;
  onTasksPushed: () => void;
  onAuthRequired: () => void;
}

interface EditableChecklistItem {
  key: string;
  checked: boolean;
  title: string;
  notes: string;
}

function buildInitialItems(
  verdict: CouncilStagePayload | null,
): EditableChecklistItem[] {
  if (!verdict) {
    return [];
  }
  return extractVerdictTasks(verdict.response).map((draft, index) => ({
    key: `verdict-task-${index}`,
    checked: true,
    title: stripEmojis(draft.title),
    notes: stripEmojis(draft.notes),
  }));
}

export function VerdictPushDrawer({
  open,
  verdict,
  onClose,
  onTasksPushed,
  onAuthRequired,
}: VerdictPushDrawerProps) {
  const [items, setItems] = React.useState<EditableChecklistItem[]>([]);
  const [submitting, setSubmitting] = React.useState(false);
  const [errorMessage, setErrorMessage] = React.useState<string | null>(null);
  const nextCustomKeyRef = React.useRef(0);
  const onCloseRef = React.useRef(onClose);

  React.useEffect(() => {
    onCloseRef.current = onClose;
  }, [onClose]);

  React.useEffect(() => {
    if (!open) {
      setErrorMessage(null);
      setSubmitting(false);
      return;
    }
    setItems(buildInitialItems(verdict));
    setErrorMessage(null);
  }, [open, verdict]);

  React.useEffect(() => {
    if (!open) {
      return;
    }
    const handleKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        event.preventDefault();
        onCloseRef.current();
      }
    };
    window.addEventListener("keydown", handleKeyDown);
    return () => window.removeEventListener("keydown", handleKeyDown);
  }, [open]);

  if (!open || !verdict) {
    return null;
  }

  const checkedItems = items.filter(
    (item) => item.checked && item.title.trim().length > 0,
  );

  const handleToggleItem = (key: string) => {
    setItems((prev) =>
      prev.map((item) =>
        item.key === key ? { ...item, checked: !item.checked } : item,
      ),
    );
  };

  const handleTitleChange = (key: string, nextTitle: string) => {
    setItems((prev) =>
      prev.map((item) =>
        item.key === key ? { ...item, title: nextTitle } : item,
      ),
    );
  };

  const handleAddItem = () => {
    nextCustomKeyRef.current += 1;
    setItems((prev) => [
      ...prev,
      {
        key: `custom-task-${nextCustomKeyRef.current}`,
        checked: true,
        title: "",
        notes: "",
      },
    ]);
  };

  const handleConfirmPush = async () => {
    if (checkedItems.length === 0 || submitting) {
      return;
    }

    setSubmitting(true);
    setErrorMessage(null);

    const now = Date.now();
    const payload: PocketDockTask[] = checkedItems.map((item) => ({
      id: crypto.randomUUID(),
      title: item.title.trim(),
      notes: item.notes.trim().length > 0 ? item.notes.trim() : null,
      statusName: "TODO",
      priorityWeight: 2,
      dueAt: null,
      serializedTags: '["council"]',
      sourcePocketItemId: null,
      createdAt: now,
      updatedAt: now,
      completedAt: null,
    }));

    try {
      await nexusApi.pushPocketDockTasks(payload);
      onTasksPushed();
      onClose();
    } catch (error) {
      if (error instanceof ApiAuthError) {
        onAuthRequired();
      } else {
        setErrorMessage(
          error instanceof Error ? error.message : "Failed to push tasks",
        );
      }
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <div
      role="dialog"
      aria-modal="true"
      aria-labelledby="verdict-push-title"
      className="fixed inset-0 z-50 flex justify-end"
    >
      <div
        aria-hidden="true"
        onClick={onClose}
        className="fixed inset-0 bg-[var(--overlay-backdrop)]"
      />
      <aside className="relative z-10 flex h-full w-full max-w-md flex-col border-l border-[var(--border-default)] bg-[var(--surface-1)] text-[var(--text-primary)] shadow-2xl">
        <div className="flex h-14 shrink-0 items-center justify-between gap-3 border-b border-[var(--border-subtle)] px-5">
          <h2
            id="verdict-push-title"
            className="text-sm font-medium text-[var(--text-primary)]"
          >
            Push Verdict to PocketDock
          </h2>
          <button
            type="button"
            onClick={onClose}
            aria-label="Close push drawer"
            className="inline-flex size-9 items-center justify-center rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-base)] text-[var(--text-secondary)] transition-colors duration-150 hover:border-[var(--border-default)] hover:text-[var(--text-primary)]"
          >
            <X className="size-4" strokeWidth={1.5} />
          </button>
        </div>

        <ScrollArea className="min-h-0 flex-1">
          <div className="space-y-4 p-5">
            <p className="text-[13px] leading-relaxed text-[var(--text-secondary)]">
              Review and edit extracted checklist items before pushing them to
              PocketDock with tag{" "}
              <code className="font-mono text-[var(--text-primary)]">
                council
              </code>
              .
            </p>

            {items.length === 0 ? (
              <div className="rounded-lg border border-dashed border-[var(--border-default)] bg-[var(--bg-base)] px-4 py-5 text-[13px] text-[var(--text-secondary)]">
                No bulleted action items were detected in the verdict. Add an
                item manually to push to PocketDock.
              </div>
            ) : (
              <ul className="divide-y divide-[var(--border-subtle)] overflow-hidden rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-base)]">
                {items.map((item, idx) => (
                  <li
                    key={item.key}
                    className="flex items-start gap-3 px-3.5 py-3"
                  >
                    <input
                      type="checkbox"
                      checked={item.checked}
                      onChange={() => handleToggleItem(item.key)}
                      aria-label={`Include task ${idx + 1}`}
                      className="mt-2 size-4 shrink-0 accent-[var(--accent-signal)]"
                    />
                    <div className="min-w-0 flex-1 space-y-1.5">
                      <input
                        type="text"
                        value={item.title}
                        onChange={(event) =>
                          handleTitleChange(item.key, event.target.value)
                        }
                        aria-label={`Task title ${idx + 1}`}
                        placeholder="Task title..."
                        className="h-9 w-full rounded-lg border border-[var(--border-default)] bg-[var(--surface-1)] px-3 text-[13px] text-[var(--text-primary)] placeholder:text-[var(--text-muted)] focus:border-[var(--accent-signal)] focus:outline-none"
                      />
                      {item.notes && (
                        <p className="text-xs leading-snug text-[var(--text-secondary)]">
                          {item.notes}
                        </p>
                      )}
                    </div>
                  </li>
                ))}
              </ul>
            )}

            <button
              type="button"
              onClick={handleAddItem}
              className="inline-flex h-9 items-center gap-1.5 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-base)] px-3 text-[13px] text-[var(--text-secondary)] transition-colors duration-150 hover:border-[var(--border-default)] hover:text-[var(--text-primary)]"
            >
              <Plus className="size-4" strokeWidth={1.5} />
              <span>Add action item</span>
            </button>

            {errorMessage && (
              <div
                role="alert"
                className="rounded-lg border border-[var(--status-danger)]/40 bg-[var(--status-danger-bg)] px-3.5 py-2.5 text-[13px] text-[#fca5a5]"
              >
                {errorMessage}
              </div>
            )}
          </div>
        </ScrollArea>

        <footer className="flex shrink-0 items-center justify-between gap-3 border-t border-[var(--border-subtle)] px-5 py-3.5">
          <span className="font-mono-tabular text-xs text-[var(--text-secondary)]">
            {checkedItems.length} selected
          </span>
          <div className="flex items-center gap-2">
            <button
              type="button"
              onClick={onClose}
              className="h-9 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-base)] px-3.5 text-[13px] text-[var(--text-secondary)] transition-colors duration-150 hover:border-[var(--border-default)] hover:text-[var(--text-primary)]"
            >
              Cancel
            </button>
            <button
              type="button"
              disabled={submitting || checkedItems.length === 0}
              onClick={handleConfirmPush}
              className="inline-flex h-9 items-center gap-1.5 rounded-lg border border-[var(--border-default)] bg-[var(--surface-2)] px-3.5 text-[13px] font-medium text-[var(--text-primary)] transition-colors duration-150 hover:border-[var(--border-strong)] hover:bg-[var(--surface-3)] disabled:cursor-not-allowed disabled:opacity-40"
            >
              <Send className="size-3.5" strokeWidth={1.5} />
              <span>{submitting ? "Pushing..." : "Confirm Push"}</span>
            </button>
          </div>
        </footer>
      </aside>
    </div>
  );
}

export default VerdictPushDrawer;
