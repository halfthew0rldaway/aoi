import * as React from "react";
import { Bookmark, Check, Plus, Trash2 } from "lucide-react";

import { FilterPopover } from "@/components/filters/FilterPopover";

export interface SavedFilterView<T> {
  id: string;
  name: string;
  state: T;
  createdAt: number;
}

export function useSavedViews<T>(namespace: string) {
  const storageKey = `aoi.savedViews.v1.${namespace}`;

  const [views, setViews] = React.useState<SavedFilterView<T>[]>(() => {
    try {
      const raw = window.localStorage.getItem(storageKey);
      if (!raw) return [];
      const parsed: unknown = JSON.parse(raw);
      return Array.isArray(parsed) ? (parsed as SavedFilterView<T>[]) : [];
    } catch {
      return [];
    }
  });

  const persist = React.useCallback(
    (next: SavedFilterView<T>[]) => {
      setViews(next);
      try {
        window.localStorage.setItem(storageKey, JSON.stringify(next));
      } catch {
        // Ignore private browsing storage restrictions
      }
    },
    [storageKey],
  );

  const saveView = React.useCallback(
    (name: string, state: T) => {
      const trimmed = name.trim();
      if (!trimmed) return;
      const entry: SavedFilterView<T> = {
        id: `view-${Date.now()}-${Math.random().toString(36).slice(2, 6)}`,
        name: trimmed,
        state,
        createdAt: Date.now(),
      };
      persist([entry, ...views].slice(0, 12));
    },
    [views, persist],
  );

  const deleteView = React.useCallback(
    (id: string) => {
      persist(views.filter((v) => v.id !== id));
    },
    [views, persist],
  );

  return { views, saveView, deleteView };
}

export interface SavedViewsControlProps<T> {
  views: SavedFilterView<T>[];
  currentState: T;
  onApply: (state: T) => void;
  onSave: (name: string, state: T) => void;
  onDelete: (id: string) => void;
  onRestoreDefault?: () => void;
}

export function SavedViewsControl<T>({
  views,
  currentState,
  onApply,
  onSave,
  onDelete,
  onRestoreDefault,
}: SavedViewsControlProps<T>) {
  const [name, setName] = React.useState("");

  return (
    <FilterPopover
      label="Views"
      activeCount={views.length}
      icon={<Bookmark className="size-3.5" />}
      align="right"
      widthClassName="w-[min(90vw,320px)]"
    >
      {(close) => (
        <div className="space-y-3">
          <form
            onSubmit={(e) => {
              e.preventDefault();
              if (!name.trim()) return;
              onSave(name, currentState);
              setName("");
            }}
            className="flex items-center gap-1.5"
          >
            <input
              type="text"
              value={name}
              onChange={(e) => setName(e.target.value)}
              placeholder="Save current filters as..."
              aria-label="New saved view name"
              className="h-8 min-w-0 flex-1 rounded-md border border-[var(--border-default)] bg-[var(--surface-inset)] px-2.5 text-xs text-[var(--text-primary)] placeholder:text-[var(--text-muted)] focus:border-[var(--memphis-ink-border)] focus:outline-none"
            />
            <button
              type="submit"
              disabled={!name.trim()}
              aria-label="Save view"
              className="aoi-btn-primary h-8 px-2.5 text-xs disabled:opacity-40"
            >
              <Plus className="size-3.5" />
            </button>
          </form>

          {views.length === 0 ? (
            <p className="py-2 text-center text-xs text-[var(--text-muted)]">
              No saved views yet. Save your current filter combination above.
            </p>
          ) : (
            <div className="divide-y divide-[var(--border-subtle)] border-y border-[var(--border-subtle)]">
              {views.map((view) => (
                <div
                  key={view.id}
                  className="flex items-center justify-between gap-2 py-1.5"
                >
                  <button
                    type="button"
                    onClick={() => {
                      onApply(view.state);
                      close();
                    }}
                    className="flex min-w-0 flex-1 items-center gap-2 rounded px-1.5 py-1 text-left text-xs font-medium text-[var(--text-primary)] hover:bg-[var(--surface-2)]"
                  >
                    <Check className="size-3 shrink-0 text-[var(--status-success-text)] opacity-70" />
                    <span className="truncate">{view.name}</span>
                  </button>
                  <button
                    type="button"
                    onClick={() => onDelete(view.id)}
                    aria-label={`Delete saved view ${view.name}`}
                    className="rounded p-1 text-[var(--text-muted)] hover:bg-[var(--memphis-coral-bg)] hover:text-[var(--status-danger-text)]"
                  >
                    <Trash2 className="size-3" />
                  </button>
                </div>
              ))}
            </div>
          )}

          {onRestoreDefault && (
            <button
              type="button"
              onClick={() => {
                onRestoreDefault();
                close();
              }}
              className="w-full rounded-md border border-[var(--border-default)] py-1.5 font-mono text-[11px] font-semibold text-[var(--text-secondary)] hover:bg-[var(--surface-2)] hover:text-[var(--text-primary)]"
            >
              Restore default view
            </button>
          )}
        </div>
      )}
    </FilterPopover>
  );
}
