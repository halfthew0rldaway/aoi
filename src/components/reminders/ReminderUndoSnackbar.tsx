import * as React from "react";
import { RotateCcw, X } from "lucide-react";

export interface UndoReminderPayload {
  reminderId: string;
  title: string;
  action: "done" | "dismiss";
  previousState: string;
  revision: number;
  expiresAtMs: number;
}

export interface ReminderUndoSnackbarProps {
  item: UndoReminderPayload | null;
  onUndo: (item: UndoReminderPayload) => Promise<void>;
  onExpire: () => void;
}

/**
 * Crisp 5-second Undo snackbar for accidental Done or Dismiss actions.
 * Preserves canonical revision safety; expires cleanly without modal fatigue.
 */
export function ReminderUndoSnackbar({ item, onUndo, onExpire }: ReminderUndoSnackbarProps) {
  const [busy, setBusy] = React.useState(false);
  const [err, setErr] = React.useState<string | null>(null);
  const [remainingSec, setRemainingSec] = React.useState(5);

  React.useEffect(() => {
    if (!item) {
      setErr(null);
      return;
    }
    const tick = () => {
      const rem = Math.max(0, Math.ceil((item.expiresAtMs - Date.now()) / 1000));
      setRemainingSec(rem);
      if (rem <= 0) onExpire();
    };
    tick();
    const id = window.setInterval(tick, 250);
    return () => window.clearInterval(id);
  }, [item, onExpire]);

  if (!item) return null;

  return (
    <div
      role="status"
      aria-live="polite"
      data-testid="reminder-undo-snackbar"
      className="fixed bottom-16 left-1/2 z-[85] flex w-[min(420px,calc(100vw-24px))] -translate-x-1/2 items-center justify-between gap-3 rounded-[10px] border-2 border-[var(--memphis-ink-border)] bg-[var(--surface-1)] px-3.5 py-2.5 text-xs text-[var(--text-primary)] shadow-[var(--shadow-memphis-md)]"
    >
      <div className="min-w-0 flex-1">
        <p className="truncate font-display font-bold">
          {item.action === "done" ? "Completed" : "Dismissed"}: {item.title}
        </p>
        <p className="font-mono text-[10px] text-[var(--text-secondary)]">
          {err ? err : `Undo available for ${remainingSec}s`}
        </p>
      </div>
      <div className="flex shrink-0 items-center gap-1.5">
        <button
          type="button"
          disabled={busy}
          onClick={() => {
            setBusy(true);
            setErr(null);
            void onUndo(item)
              .then(() => onExpire())
              .catch((e) => setErr(e instanceof Error ? e.message : "Could not undo (state changed)."))
              .finally(() => setBusy(false));
          }}
          className="inline-flex h-7 items-center gap-1 rounded-[5px] border-2 border-[var(--memphis-ink-border)] bg-[var(--memphis-mustard)] px-2.5 font-mono text-[10.5px] font-bold text-[#171717] disabled:opacity-45"
        >
          <RotateCcw className="size-3" />
          <span>Undo</span>
        </button>
        <button
          type="button"
          aria-label="Close undo bar"
          onClick={onExpire}
          className="inline-flex size-7 items-center justify-center rounded-[5px] border border-[var(--border-default)] text-[var(--text-muted)] hover:text-[var(--text-primary)]"
        >
          <X className="size-3.5" />
        </button>
      </div>
    </div>
  );
}

export default ReminderUndoSnackbar;
