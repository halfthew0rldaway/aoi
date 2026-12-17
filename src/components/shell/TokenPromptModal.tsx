import * as React from "react";
import { KeyRound, X } from "lucide-react";

export interface TokenPromptModalProps {
  open: boolean;
  onSubmit: (token: string) => void;
  onClose: () => void;
}

export function TokenPromptModal({
  open,
  onSubmit,
  onClose,
}: TokenPromptModalProps) {
  const [token, setToken] = React.useState("");
  const inputRef = React.useRef<HTMLInputElement>(null);

  React.useEffect(() => {
    if (!open) {
      setToken("");
      return;
    }
    inputRef.current?.focus();

    const handleKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        event.preventDefault();
        onClose();
      }
    };
    window.addEventListener("keydown", handleKeyDown);
    return () => window.removeEventListener("keydown", handleKeyDown);
  }, [open, onClose]);

  if (!open) {
    return null;
  }

  const trimmed = token.trim();

  const handleSubmit = (event: React.FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (!trimmed) {
      return;
    }
    onSubmit(trimmed);
    setToken("");
  };

  return (
    <div
      role="dialog"
      aria-modal="true"
      aria-labelledby="token-prompt-title"
      className="fixed inset-0 z-50 flex items-center justify-center px-4"
    >
      <div
        aria-hidden="true"
        onClick={onClose}
        className="fixed inset-0 bg-[var(--overlay-backdrop)]"
      />
      <div className="relative z-10 w-full max-w-md rounded-xl border border-[var(--border-default)] bg-[var(--surface-1)] p-5 text-[var(--text-primary)] shadow-2xl">
        <div className="flex items-start justify-between gap-3">
          <div className="flex items-center gap-2">
            <KeyRound
              className="size-4 text-[var(--text-secondary)]"
              strokeWidth={1.5}
            />
            <h2
              id="token-prompt-title"
              className="text-sm font-medium text-[var(--text-primary)]"
            >
              Bridge Authorization Required
            </h2>
          </div>
          <button
            type="button"
            onClick={onClose}
            aria-label="Close authorization prompt"
            className="inline-flex size-8 items-center justify-center rounded-lg border border-[var(--border-subtle)] text-[var(--text-secondary)] transition-colors duration-150 hover:border-[var(--border-default)] hover:text-[var(--text-primary)]"
          >
            <X className="size-4" strokeWidth={1.5} />
          </button>
        </div>

        <p className="mt-2.5 text-[13px] leading-relaxed text-[var(--text-secondary)]">
          The VPS bridge returned HTTP{" "}
          <span className="font-mono-tabular text-[var(--text-primary)]">
            401
          </span>
          . Enter your{" "}
          <code className="font-mono text-[var(--text-primary)]">
            FRIDAY_API_TOKEN
          </code>{" "}
          to authorize mutating actions. Stored only in browser{" "}
          <code className="font-mono text-[var(--text-primary)]">
            localStorage
          </code>
          .
        </p>

        <form onSubmit={handleSubmit} className="mt-4 space-y-4">
          <div className="space-y-1.5">
            <label
              htmlFor="nexus-bridge-token"
              className="block text-xs font-medium text-[var(--text-secondary)]"
            >
              Bridge API token
            </label>
            <input
              ref={inputRef}
              id="nexus-bridge-token"
              type="password"
              value={token}
              onChange={(event) => setToken(event.target.value)}
              placeholder="Paste token..."
              autoComplete="off"
              className="h-10 w-full rounded-lg border border-[var(--border-default)] bg-[var(--bg-base)] px-3 font-mono text-[13px] text-[var(--text-primary)] placeholder:text-[var(--text-muted)] focus:border-[var(--accent-signal)] focus:outline-none"
            />
          </div>

          <div className="flex items-center justify-end gap-2">
            <button
              type="button"
              onClick={onClose}
              className="h-9 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-base)] px-3.5 text-[13px] text-[var(--text-secondary)] transition-colors duration-150 hover:border-[var(--border-default)] hover:text-[var(--text-primary)]"
            >
              Cancel
            </button>
            <button
              type="submit"
              disabled={!trimmed}
              className="h-9 rounded-lg bg-[var(--text-primary)] px-3.5 text-[13px] font-medium text-[var(--bg-base)] transition-colors duration-150 hover:bg-white disabled:cursor-not-allowed disabled:opacity-40"
            >
              Save Token
            </button>
          </div>
        </form>
      </div>
    </div>
  );
}

export default TokenPromptModal;
