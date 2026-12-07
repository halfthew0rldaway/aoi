import * as React from "react";
import * as Dialog from "@radix-ui/react-dialog";
import { Download, ExternalLink, Eye, X } from "lucide-react";

import { Button } from "@/components/ui/button";
import { nexusApi } from "@/lib/api";
import type { ChatReference, ChatReferenceDetails } from "@/types/nexus";

const PREVIEWABLE_IMAGES = new Set(["image/jpeg", "image/png", "image/gif", "image/webp"]);

export function ChatReferenceDialog({
  reference, details, error, onClose, onAsk, onCalendar,
}: {
  reference: ChatReference;
  details?: ChatReferenceDetails;
  error?: string;
  onClose: () => void;
  onAsk: () => void;
  onCalendar?: () => void;
}) {
  const [preview, setPreview] = React.useState<string>();
  const [attachmentError, setAttachmentError] = React.useState("");
  const [busyAttachment, setBusyAttachment] = React.useState<string>();
  const abortRef = React.useRef<AbortController | null>(null);

  React.useEffect(() => () => abortRef.current?.abort(), []);
  React.useEffect(() => () => { if (preview) URL.revokeObjectURL(preview); }, [preview]);

  async function openAttachment(
    attachment: NonNullable<ChatReferenceDetails["attachment_details"]>[number],
    showPreview: boolean,
  ) {
    setBusyAttachment(attachment.id);
    setAttachmentError("");
    const abort = new AbortController();
    abortRef.current = abort;
    try {
      const data = await nexusApi.fetchGmailAttachment(reference.account_key, reference.source_id, attachment.id, abort.signal);
      if (abort.signal.aborted) return;
      if (showPreview && PREVIEWABLE_IMAGES.has(data.type)) {
        setPreview(URL.createObjectURL(data));
      } else if (!showPreview) {
        const url = URL.createObjectURL(data);
        const link = document.createElement("a");
        link.href = url;
        link.download = attachment.name;
        link.click();
        window.setTimeout(() => URL.revokeObjectURL(url), 30_000);
      } else {
        setAttachmentError("Preview is unavailable for this attachment. You can download it.");
      }
    } catch (err) {
      if (!abort.signal.aborted) setAttachmentError(err instanceof Error ? err.message : "Attachment unavailable.");
    } finally {
      if (!abort.signal.aborted) setBusyAttachment(undefined);
    }
  }

  return (
    <Dialog.Root open onOpenChange={(open) => { if (!open) onClose(); }}>
      <Dialog.Portal>
        <Dialog.Overlay className="fixed inset-0 z-[100] bg-black/60" />
        <Dialog.Content className="fixed top-1/2 left-1/2 z-[101] max-h-[85dvh] w-[min(92vw,40rem)] -translate-x-1/2 -translate-y-1/2 overflow-y-auto rounded-xl border border-[var(--border-subtle)] bg-[var(--surface-1)] p-4 shadow-xl">
          <div className="flex items-start justify-between gap-3">
            <div className="min-w-0">
              <Dialog.Title className="break-words text-base font-medium">{details?.subject ?? details?.title ?? reference.title}</Dialog.Title>
              <Dialog.Description className="mt-1 text-xs text-[var(--text-secondary)]">
                {[details?.account_label, details?.from, details?.date].filter(Boolean).join(" · ") || "Source reference"}
              </Dialog.Description>
            </div>
            <Dialog.Close className="rounded-md p-1.5 hover:bg-white/10" aria-label="Close reference"><X className="size-4" /></Dialog.Close>
          </div>
          {error && <p role="alert" className="mt-3 text-sm text-rose-200">{error}</p>}
          {!error && !details && <p role="status" className="mt-3 text-sm text-[var(--text-secondary)]">Checking source access…</p>}
          {details && (
            <div className="mt-3 space-y-3">
              {details.start_iso && (
                <p className="text-sm text-[var(--text-secondary)]">
                  {details.start_iso.slice(0, 10)} {details.start_iso.length > 10 ? details.start_iso.slice(11, 16) : ""}
                </p>
              )}
              {details.body && <div className="whitespace-pre-wrap break-words text-sm leading-relaxed">{details.body}</div>}
              {details.attachment_details?.map((attachment) => (
                <div key={attachment.id} className="flex flex-wrap items-center gap-2 border-t border-[var(--border-subtle)] pt-2 text-xs">
                  <span className="min-w-0 flex-1 break-words">{attachment.name}</span>
                  {PREVIEWABLE_IMAGES.has(attachment.mime_type) && (
                    <Button size="sm" variant="ghost" disabled={Boolean(busyAttachment)} onClick={() => void openAttachment(attachment, true)}>
                      <Eye className="size-3.5" /> Preview
                    </Button>
                  )}
                  <Button size="sm" variant="ghost" disabled={Boolean(busyAttachment)} onClick={() => void openAttachment(attachment, false)}>
                    <Download className="size-3.5" /> Download
                  </Button>
                </div>
              ))}
              {attachmentError && <p role="alert" className="text-xs text-rose-200">{attachmentError}</p>}
              {preview && <img src={preview} alt="Email attachment preview" className="max-h-64 max-w-full rounded-md object-contain" />}
              <div className="flex flex-wrap items-center gap-2 border-t border-[var(--border-subtle)] pt-3">
                {onCalendar && <Button size="sm" variant="secondary" onClick={onCalendar}>Open in Calendar</Button>}
                {details.url && <a href={details.url} target="_blank" rel="noreferrer" className="inline-flex items-center gap-1.5 text-xs text-[var(--accent-soft)]"><ExternalLink className="size-3.5" /> Open original</a>}
                {(reference.kind === "gmail_message" || reference.kind === "note" || reference.kind === "saved_content" || reference.kind === "knowledge" || reference.kind === "dossier" || reference.kind === "research") && (
                  <Button size="sm" variant="ghost" onClick={onAsk}>
                    {reference.kind === "gmail_message" ? "Ask Friday about this email" : "Ask Friday about this"}
                  </Button>
                )}
              </div>
            </div>
          )}
        </Dialog.Content>
      </Dialog.Portal>
    </Dialog.Root>
  );
}
