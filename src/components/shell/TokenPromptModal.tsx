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
        className="fixed inset-0 bg-black/70"
      />
      <div className="relative z-10 w-full max-w-md rounded-lg border border-white/[0.16] bg-[#0e0e12] p-5 text-[#ededec] shadow-2xl">
        <div className="flex items-start justify-between gap-3">
          <div className="flex items-center gap-2">
            <KeyRound className="size-4 text-[#8e8e93]" />
            <h2
              id="token-prompt-title"
              className="text-sm font-medium text-[#ededec]"
            >
              Bridge Authorization Required
            </h2>
          </div>
          <button
            type="button"
            onClick={onClose}
            aria-label="Close authorization prompt"
            className="inline-flex size-7 items-center justify-center rounded border border-white/[0.08] text-[#8e8e93] transition-colors duration-150 hover:border-white/[0.16] hover:text-[#ededec]"
          >
            <X className="size-3.5" />
          </button>
        </div>

        <p className="mt-2 text-xs leading-relaxed text-[#8e8e93]">
          The VPS bridge returned HTTP <span className="font-mono-tabular text-[#ededec]">401</span>.
          Enter your <code className="font-mono text-[#ededec]">FRIDAY_API_TOKEN</code> to
          authorize mutating actions. Stored only in browser{" "}
          <code className="font-mono text-[#ededec]">localStorage</code>.
        </p>

        <form onSubmit={handleSubmit} className="mt-4 space-y-4">
          <div className="space-y-1.5">
            <label
              htmlFor="nexus-bridge-token"
              className="block text-xs font-medium text-[#8e8e93]"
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
              className="w-full rounded border border-white/[0.16] bg-[#09090b] px-3 py-2 font-mono text-xs text-[#ededec] placeholder:text-[#52525b] focus:border-[#2b7fff] focus:outline-none"
            />
          </div>

          <div className="flex items-center justify-end gap-2">
            <button
              type="button"
              onClick={onClose}
              className="rounded border border-white/[0.08] bg-[#09090b] px-3 py-1.5 text-xs text-[#8e8e93] transition-colors duration-150 hover:border-white/[0.16] hover:text-[#ededec]"
            >
              Cancel
            </button>
            <button
              type="submit"
              disabled={!trimmed}
              className="rounded bg-[#ededec] px-3 py-1.5 text-xs font-medium text-[#09090b] transition-colors duration-150 hover:bg-white disabled:cursor-not-allowed disabled:opacity-40"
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
