import * as React from "react";
import * as DialogPrimitive from "@radix-ui/react-dialog";
import { X } from "lucide-react";
import { cn } from "@/lib/utils";

export const Sheet = DialogPrimitive.Root;
export const SheetTrigger = DialogPrimitive.Trigger;
export const SheetClose = DialogPrimitive.Close;

export function SheetContent({
  side = "left",
  title,
  children,
  className,
}: {
  side?: "left" | "right";
  title: string;
  children: React.ReactNode;
  className?: string;
}) {
  return (
    <DialogPrimitive.Portal>
      <DialogPrimitive.Overlay className="fixed inset-0 z-50 bg-[var(--overlay-backdrop)]" />
      <DialogPrimitive.Content
        aria-describedby={undefined}
        className={cn(
          "fixed inset-y-0 z-50 flex w-[280px] max-w-[85vw] flex-col bg-[var(--surface-1)] text-[var(--text-primary)] shadow-2xl outline-none",
          side === "left"
            ? "left-0 border-r border-[var(--border-default)]"
            : "right-0 border-l border-[var(--border-default)]",
          className,
        )}
      >
        <div className="flex h-14 shrink-0 items-center justify-between border-b border-[var(--border-subtle)] px-4">
          <DialogPrimitive.Title className="font-mono text-xs font-medium tracking-wider text-[var(--text-primary)]">
            {title}
          </DialogPrimitive.Title>
          <DialogPrimitive.Close
            aria-label="Close panel"
            className="inline-flex size-11 items-center justify-center rounded-lg text-[var(--text-secondary)] transition-colors duration-150 hover:bg-[var(--surface-2)] hover:text-[var(--text-primary)]"
          >
            <X className="size-4" strokeWidth={1.5} />
          </DialogPrimitive.Close>
        </div>
        {children}
      </DialogPrimitive.Content>
    </DialogPrimitive.Portal>
  );
}
