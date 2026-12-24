import * as React from "react";
import { ChevronDown, ChevronLeft, ChevronRight, X } from "lucide-react";

export interface SubTabOption<T extends string = string> {
  id: T;
  label: string;
  count?: number;
}

export function SubTabs<T extends string>({
  tabs,
  active,
  onChange,
  ariaLabel,
}: {
  tabs: SubTabOption<T>[];
  active: T;
  onChange: (next: T) => void;
  ariaLabel: string;
}) {
  if (tabs.length === 0) return null;
  return (
    <div className="fd-sw-subtabs" role="tablist" aria-label={ariaLabel}>
      {tabs.map((tab, idx) => {
        const isSelected = active === tab.id;
        return (
          <button
            key={tab.id}
            type="button"
            role="tab"
            aria-selected={isSelected}
            tabIndex={isSelected ? 0 : -1}
            className={`fd-sw-subtab ${isSelected ? "active" : ""}`}
            onClick={() => onChange(tab.id)}
            onKeyDown={(e) => {
              if (e.key === "ArrowRight") {
                e.preventDefault();
                onChange(tabs[(idx + 1) % tabs.length].id);
              } else if (e.key === "ArrowLeft") {
                e.preventDefault();
                onChange(tabs[(idx - 1 + tabs.length) % tabs.length].id);
              }
            }}
          >
            <span>{tab.label}</span>
            {typeof tab.count === "number" && (
              <span className="fd-sw-subtab-count">{tab.count}</span>
            )}
          </button>
        );
      })}
    </div>
  );
}

export function ModalDialog({
  open,
  title,
  description,
  onClose,
  footer,
  width = 420,
  children,
}: {
  open: boolean;
  title: string;
  description?: string;
  onClose: () => void;
  footer?: React.ReactNode;
  width?: number;
  children: React.ReactNode;
}) {
  const prevFocusRef = React.useRef<HTMLElement | null>(null);
  const dialogRef = React.useRef<HTMLDivElement | null>(null);

  React.useEffect(() => {
    if (!open) return;
    prevFocusRef.current = document.activeElement as HTMLElement | null;
    const focusTimer = window.setTimeout(() => {
      const firstInput = dialogRef.current?.querySelector<HTMLElement>(
        "input, select, textarea, button:not([aria-label='Close dialog'])",
      );
      firstInput?.focus();
    }, 10);
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        e.stopPropagation();
        onClose();
      }
    };
    window.addEventListener("keydown", onKey, true);
    return () => {
      window.clearTimeout(focusTimer);
      window.removeEventListener("keydown", onKey, true);
      prevFocusRef.current?.focus?.();
    };
  }, [open, onClose]);

  if (!open) return null;
  return (
    <div
      className="fd-sw-modal-backdrop"
      onClick={(e) => {
        if (e.target === e.currentTarget) onClose();
      }}
    >
      <div
        ref={dialogRef}
        className="fd-sw-modal"
        role="dialog"
        aria-modal="true"
        aria-label={title}
        style={{ maxWidth: width }}
      >
        <div className="fd-sw-modal-head">
          <div>
            <h2 className="fd-sw-modal-title">{title}</h2>
            {description && <p className="fd-sw-modal-desc">{description}</p>}
          </div>
          <button
            type="button"
            className="fd-text-action dismiss"
            aria-label="Close dialog"
            onClick={onClose}
          >
            <X size={14} />
          </button>
        </div>
        <div className="fd-sw-modal-body">{children}</div>
        {footer && <div className="fd-sw-modal-foot">{footer}</div>}
      </div>
    </div>
  );
}

export function ConfirmDialog({
  open,
  title,
  message,
  confirmLabel = "Confirm",
  danger = false,
  onConfirm,
  onCancel,
}: {
  open: boolean;
  title: string;
  message: string;
  confirmLabel?: string;
  danger?: boolean;
  onConfirm: () => void;
  onCancel: () => void;
}) {
  return (
    <ModalDialog
      open={open}
      title={title}
      onClose={onCancel}
      width={360}
      footer={
        <>
          <button type="button" className="fd-sw-btn" onClick={onCancel}>
            Cancel
          </button>
          <button
            type="button"
            className={`fd-sw-btn ${danger ? "danger-solid" : "primary"}`}
            onClick={onConfirm}
          >
            {confirmLabel}
          </button>
        </>
      }
    >
      <p className="fd-sw-row-sub" style={{ margin: 0, lineHeight: 1.5 }}>{message}</p>
    </ModalDialog>
  );
}

export function PaginationBar({
  page,
  pageSize,
  total,
  onPageChange,
}: {
  page: number;
  pageSize: number;
  total: number;
  onPageChange: (next: number) => void;
}) {
  const totalPages = Math.max(1, Math.ceil(total / pageSize));
  if (total <= pageSize) return null;
  const start = (page - 1) * pageSize + 1;
  const end = Math.min(total, page * pageSize);
  return (
    <div className="fd-sw-pagination">
      <span className="fd-sw-row-sub">
        {start}–{end} of {total}
      </span>
      <div className="fd-sw-page-controls">
        <button
          type="button"
          className="fd-sw-order-btn"
          disabled={page <= 1}
          aria-label="Previous page"
          onClick={() => onPageChange(Math.max(1, page - 1))}
        >
          <ChevronLeft size={13} />
        </button>
        <span className="fd-sw-page-meta">
          {page} / {totalPages}
        </span>
        <button
          type="button"
          className="fd-sw-order-btn"
          disabled={page >= totalPages}
          aria-label="Next page"
          onClick={() => onPageChange(Math.min(totalPages, page + 1))}
        >
          <ChevronRight size={13} />
        </button>
      </div>
    </div>
  );
}

export function AdvancedSection({
  title,
  defaultOpen = false,
  children,
}: {
  title: string;
  defaultOpen?: boolean;
  children: React.ReactNode;
}) {
  const [open, setOpen] = React.useState(defaultOpen);
  return (
    <div className="fd-sw-advanced">
      <button
        type="button"
        className="fd-sw-advanced-trigger"
        aria-expanded={open}
        onClick={() => setOpen((o) => !o)}
      >
        <span>{title}</span>
        <ChevronDown
          size={13}
          style={{
            transform: open ? "rotate(180deg)" : "rotate(0deg)",
            transition: "transform 160ms var(--fd-ease-out)",
          }}
        />
      </button>
      {open && <div className="fd-sw-advanced-body">{children}</div>}
    </div>
  );
}

export function SettingsHeader({
  title,
  description,
  action,
}: {
  title: string;
  description?: string;
  action?: React.ReactNode;
}) {
  return (
    <div className="fd-sw-head">
      <div style={{ minWidth: 0 }}>
        <h1 className="fd-sw-title">{title}</h1>
        {description && <p className="fd-sw-subtitle">{description}</p>}
      </div>
      {action && <div style={{ flexShrink: 0 }}>{action}</div>}
    </div>
  );
}
