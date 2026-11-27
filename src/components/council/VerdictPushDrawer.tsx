import * as React from "react";
import { Plus, Send, X } from "lucide-react";

import { ApiAuthError, nexusApi } from "@/lib/api";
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

function buildInitialItems(verdict: CouncilStagePayload | null): EditableChecklistItem[] {
  if (!verdict) {
    return [];
  }
  return extractVerdictTasks(verdict.response).map((draft, index) => ({
    key: `verdict-task-${index}`,
    checked: true,
    title: draft.title,
    notes: draft.notes,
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
        className="fixed inset-0 bg-black/65"
      />
      <aside className="relative z-10 flex h-full w-full max-w-md flex-col border-l border-white/[0.16] bg-[#0e0e12] text-[#ededec]">
        <div className="flex items-start justify-between gap-3 border-b border-white/[0.08] px-5 py-4">
          <div className="space-y-1">
            <p className="font-mono-tabular text-[10px] tracking-wider text-[#8e8e93]">
              POCKETDOCK SYNC // COUNCIL
            </p>
            <h2
              id="verdict-push-title"
              className="text-sm font-medium text-[#ededec]"
            >
              Push Verdict to PocketDock
            </h2>
          </div>
          <button
            type="button"
            onClick={onClose}
            aria-label="Close push drawer"
            className="inline-flex size-7 items-center justify-center rounded border border-white/[0.08] text-[#8e8e93] transition-colors duration-150 hover:border-white/[0.16] hover:text-[#ededec]"
          >
            <X className="size-3.5" />
          </button>
        </div>

        <div className="flex-1 space-y-3 overflow-y-auto px-5 py-4">
          <p className="text-xs leading-relaxed text-[#8e8e93]">
            Review and edit the extracted checklist items before pushing them to
            PocketDock with tag{" "}
            <code className="font-mono text-[#ededec]">council</code>.
          </p>

          {items.length === 0 ? (
            <div className="rounded border border-white/[0.08] bg-[#09090b] px-3.5 py-4 text-xs text-[#8e8e93]">
              No bulleted action items were detected in the verdict. Add an item
              manually to push to PocketDock.
            </div>
          ) : (
            <ul className="divide-y divide-white/[0.08] overflow-hidden rounded border border-white/[0.08] bg-[#09090b]">
              {items.map((item, idx) => (
                <li key={item.key} className="flex items-start gap-2.5 px-3 py-2.5">
                  <input
                    type="checkbox"
                    checked={item.checked}
                    onChange={() => handleToggleItem(item.key)}
                    aria-label={`Include task ${idx + 1}`}
                    className="mt-1.5 size-3.5 shrink-0 accent-[#2b7fff]"
                  />
                  <div className="min-w-0 flex-1 space-y-1">
                    <input
                      type="text"
                      value={item.title}
                      onChange={(event) =>
                        handleTitleChange(item.key, event.target.value)
                      }
                      aria-label={`Task title ${idx + 1}`}
                      placeholder="Task title..."
                      className="w-full rounded border border-white/[0.08] bg-[#0e0e12] px-2.5 py-1 text-xs text-[#ededec] placeholder:text-[#52525b] focus:border-[#2b7fff] focus:outline-none"
                    />
                    {item.notes && (
                      <p className="text-[11px] leading-snug text-[#8e8e93]">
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
            className="inline-flex h-7 items-center gap-1.5 rounded border border-white/[0.08] bg-[#09090b] px-2.5 text-xs text-[#8e8e93] transition-colors duration-150 hover:border-white/[0.16] hover:text-[#ededec]"
          >
            <Plus className="size-3.5" />
            <span>Add action item</span>
          </button>

          {errorMessage && (
            <div
              role="alert"
              className="rounded border border-[#dc2626]/40 bg-[#dc2626]/10 px-3 py-2 text-xs text-[#ededec]"
            >
              {errorMessage}
            </div>
          )}
        </div>

        <footer className="flex items-center justify-between gap-3 border-t border-white/[0.08] px-5 py-3.5">
          <span className="font-mono-tabular text-xs text-[#8e8e93]">
            {checkedItems.length} selected
          </span>
          <div className="flex items-center gap-2">
            <button
              type="button"
              onClick={onClose}
              className="rounded border border-white/[0.08] bg-[#09090b] px-3 py-1.5 text-xs text-[#8e8e93] transition-colors duration-150 hover:border-white/[0.16] hover:text-[#ededec]"
            >
              Cancel
            </button>
            <button
              type="button"
              disabled={submitting || checkedItems.length === 0}
              onClick={handleConfirmPush}
              className="inline-flex items-center gap-1.5 rounded border border-white/[0.16] bg-[#141419] px-3 py-1.5 text-xs font-medium text-[#ededec] transition-colors duration-150 hover:border-white/[0.32] disabled:cursor-not-allowed disabled:opacity-40"
            >
              <Send className="size-3" />
              <span>{submitting ? "Pushing..." : "Confirm Push"}</span>
            </button>
          </div>
        </footer>
      </aside>
    </div>
  );
}

export default VerdictPushDrawer;
