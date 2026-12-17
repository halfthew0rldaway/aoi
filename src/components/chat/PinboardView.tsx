import * as React from "react";
import {
  Check,
  ExternalLink,
  Heart,
  ImagePlus,
  LayoutGrid,
  Columns3,
  Plus,
  RotateCcw,
  Sparkles,
  Trash2,
} from "lucide-react";

import type { PinnableCardPayload } from "@/components/chat/AdaptiveResponseBlocks";
import {
  AsciiDitherBackdrop,
  getCustomBackdropImage,
  setCustomBackdropImage,
} from "@/components/ui/AsciiDitherBackdrop";
import { cn } from "@/lib/utils";

export interface PinboardCard extends PinnableCardPayload {
  id: string;
  lane: string;
  priority: boolean;
  done: boolean;
  createdAt: number;
}

export const PINBOARD_STORAGE_KEY = "aoi.pinboard.v1";
export const PINBOARD_LANES = ["Explore", "Riset", "Rencana", "Prioritas", "Arsip"] as const;

export function loadPinboardCards(): PinboardCard[] {
  try {
    const raw = window.localStorage.getItem(PINBOARD_STORAGE_KEY);
    if (!raw) return [];
    const parsed = JSON.parse(raw);
    if (!Array.isArray(parsed)) return [];
    return parsed.slice(0, 120) as PinboardCard[];
  } catch {
    return [];
  }
}

export function savePinboardCards(cards: PinboardCard[]): void {
  try {
    window.localStorage.setItem(PINBOARD_STORAGE_KEY, JSON.stringify(cards.slice(0, 120)));
    window.dispatchEvent(new Event("aoi:pinboard-change"));
  } catch {
    // ignore quota errors
  }
}

export function appendPinboardCard(payload: PinnableCardPayload): PinboardCard {
  const existing = loadPinboardCards();
  const nextCard: PinboardCard = {
    ...payload,
    id: `pin-${Date.now()}-${Math.random().toString(36).slice(2, 6)}`,
    lane: payload.lane || "Explore",
    priority: false,
    done: false,
    createdAt: Date.now(),
  };
  savePinboardCards([nextCard, ...existing]);
  return nextCard;
}

export interface PinboardViewProps {
  cards: PinboardCard[];
  onChangeCards: (next: PinboardCard[]) => void;
  onAskFriday: (prompt: string) => void;
  onBackToChat: () => void;
}

export function PinboardView({
  cards,
  onChangeCards,
  onAskFriday,
  onBackToChat,
}: PinboardViewProps) {
  const [viewMode, setViewMode] = React.useState<"kanvas" | "grid">("kanvas");
  const [filter, setFilter] = React.useState<"all" | "active" | "priority" | "done">("all");
  const [zoom, setZoom] = React.useState<number>(100);
  const [adding, setAdding] = React.useState(false);
  const [draftTitle, setDraftTitle] = React.useState("");
  const [draftNote, setDraftNote] = React.useState("");
  const [draftLane, setDraftLane] = React.useState<string>("Explore");
  const [hasCustomBackdrop, setHasCustomBackdrop] = React.useState<boolean>(() =>
    typeof window !== "undefined" ? Boolean(getCustomBackdropImage()) : false,
  );
  const [draggingCardId, setDraggingCardId] = React.useState<string | null>(null);
  const [dragOverLane, setDragOverLane] = React.useState<string | null>(null);
  const backdropInputRef = React.useRef<HTMLInputElement | null>(null);

  const handleBackdropFile = (file: File | undefined) => {
    if (!file || !file.type.startsWith("image/")) return;
    const reader = new FileReader();
    reader.onload = () => {
      if (typeof reader.result === "string") {
        setCustomBackdropImage(reader.result);
        setHasCustomBackdrop(true);
      }
    };
    reader.readAsDataURL(file);
  };
  const [editingNoteId, setEditingNoteId] = React.useState<string | null>(null);

  const filteredCards = React.useMemo(() => {
    return cards.filter((c) => {
      if (filter === "active") return !c.done;
      if (filter === "priority") return c.priority;
      if (filter === "done") return c.done;
      return true;
    });
  }, [cards, filter]);

  const doneCount = cards.filter((c) => c.done).length;
  const priorityCount = cards.filter((c) => c.priority).length;

  const updateCard = (id: string, patch: Partial<PinboardCard>) => {
    onChangeCards(cards.map((c) => (c.id === id ? { ...c, ...patch } : c)));
  };

  const removeCard = (id: string) => {
    onChangeCards(cards.filter((c) => c.id !== id));
  };

  const handleAddCard = (e: React.FormEvent) => {
    e.preventDefault();
    const title = draftTitle.trim();
    if (!title) return;
    const next: PinboardCard = {
      id: `pin-${Date.now()}-${Math.random().toString(36).slice(2, 6)}`,
      title,
      note: draftNote.trim() || undefined,
      lane: draftLane,
      tag: draftLane,
      priority: draftLane === "Prioritas",
      done: false,
      createdAt: Date.now(),
    };
    onChangeCards([next, ...cards]);
    setDraftTitle("");
    setDraftNote("");
    setAdding(false);
  };

  const activeLanes = React.useMemo(() => {
    const used = new Set(filteredCards.map((c) => c.lane || "Explore"));
    const ordered = PINBOARD_LANES.filter((l) => used.has(l));
    return ordered.length > 0 ? ordered : (["Explore", "Riset", "Rencana"] as const);
  }, [filteredCards]);

  const renderCard = (card: PinboardCard) => (
    <article
      key={card.id}
      draggable
      onDragStart={(e) => {
        setDraggingCardId(card.id);
        e.dataTransfer.setData("text/plain", card.id);
        e.dataTransfer.effectAllowed = "move";
      }}
      onDragEnd={() => {
        setDraggingCardId(null);
        setDragOverLane(null);
      }}
      className={cn(
        "group relative flex cursor-grab flex-col gap-2.5 rounded-xl border bg-[#111116] p-3.5 transition-all active:cursor-grabbing",
        draggingCardId === card.id && "scale-[0.98] opacity-55",
        card.done
          ? "border-[var(--border-subtle)] opacity-70"
          : card.priority
            ? "border-[var(--editorial-warm)]/40"
            : "border-[var(--border-subtle)] hover:border-[var(--border-strong)]",
      )}
    >
      <div className="flex items-center justify-between gap-2">
        <div className="flex items-center gap-2">
          <button
            type="button"
            onClick={() => updateCard(card.id, { done: !card.done })}
            aria-label={card.done ? `Mark ${card.title} incomplete` : `Mark ${card.title} done`}
            aria-pressed={card.done}
            className={cn(
              "inline-flex size-4 items-center justify-center rounded border transition-colors",
              card.done
                ? "border-[var(--editorial-warm)] bg-[var(--editorial-warm)] text-black"
                : "border-white/25 hover:border-white/50",
            )}
          >
            {card.done && <Check className="size-3" strokeWidth={2.5} />}
          </button>
          <span className="rounded bg-[var(--surface-2)] px-1.5 py-0.5 font-mono text-[10px] uppercase tracking-wider text-[var(--text-secondary)]">
            {card.tag || card.lane}
          </span>
        </div>

        <div className="flex items-center gap-1">
          <button
            type="button"
            onClick={() => updateCard(card.id, { priority: !card.priority })}
            aria-label={card.priority ? "Remove priority" : "Mark priority"}
            aria-pressed={card.priority}
            className={cn(
              "inline-flex size-6 items-center justify-center rounded transition-colors",
              card.priority
                ? "text-[var(--accent-soft)]"
                : "text-[var(--text-muted)] hover:text-[var(--text-primary)]",
            )}
          >
            <Heart className="size-3.5" fill={card.priority ? "currentColor" : "none"} />
          </button>
          <button
            type="button"
            onClick={() => removeCard(card.id)}
            aria-label={`Delete ${card.title}`}
            className="inline-flex size-6 items-center justify-center rounded text-[var(--text-muted)] opacity-0 transition-opacity hover:text-red-400 group-hover:opacity-100 focus:opacity-100"
          >
            <Trash2 className="size-3.5" />
          </button>
        </div>
      </div>

      {card.imageUrl && (
        <img
          src={card.imageUrl}
          alt={card.title}
          loading="lazy"
          className="aspect-[16/10] w-full rounded-lg border border-[var(--border-subtle)] object-cover"
        />
      )}

      <div>
        <h4
          className={cn(
            "text-[13.5px] font-semibold leading-snug text-[var(--text-primary)]",
            card.done && "line-through text-[var(--text-muted)]",
          )}
        >
          {card.title}
        </h4>
        {card.subtitle && (
          <p className="mt-1 line-clamp-3 text-xs leading-relaxed text-[var(--text-secondary)]">
            {card.subtitle}
          </p>
        )}
      </div>

      {/* Handwritten margin annotation */}
      {editingNoteId === card.id ? (
        <input
          type="text"
          autoFocus
          defaultValue={card.note || ""}
          placeholder="Tulis catatan singkat..."
          onBlur={(e) => {
            updateCard(card.id, { note: e.target.value.trim() || undefined });
            setEditingNoteId(null);
          }}
          onKeyDown={(e) => {
            if (e.key === "Enter") {
              updateCard(card.id, { note: e.currentTarget.value.trim() || undefined });
              setEditingNoteId(null);
            } else if (e.key === "Escape") {
              setEditingNoteId(null);
            }
          }}
          className="w-full rounded border border-[var(--editorial-warm)]/40 bg-[var(--bg-base)] px-2 py-1 text-xs text-[var(--editorial-warm)] focus:outline-none"
        />
      ) : (
        <button
          type="button"
          onClick={() => setEditingNoteId(card.id)}
          className="text-left font-hand text-[17px] leading-snug text-[var(--editorial-warm)]/90 hover:text-[var(--editorial-warm)]"
        >
          {card.note ? `↳ ${card.note}` : "↳ + tambah catatan..."}
        </button>
      )}

      <div className="flex flex-wrap items-center justify-between gap-2 border-t border-[var(--border-subtle)] pt-2 text-[11px]">
        <div className="flex items-center gap-1.5">
          <button
            type="button"
            onClick={() => {
              onAskFriday(
                `Dalami topik dari kartu Pinboard "${card.title}"${card.note ? ` (catatan: ${card.note})` : ""}.`,
              );
              onBackToChat();
            }}
            className="inline-flex items-center gap-1 rounded-md border border-[var(--border-subtle)] bg-[var(--surface-2)]/60 px-2 py-0.5 text-[10.5px] text-[var(--text-primary)] hover:border-[var(--editorial-warm)]/50"
          >
            <Sparkles className="size-2.5 text-[var(--editorial-warm)]" />
            <span>Dalami</span>
          </button>
          {card.sourceUrl && (
            <a
              href={card.sourceUrl}
              target="_blank"
              rel="noopener noreferrer"
              aria-label={`Open source for ${card.title}`}
              className="inline-flex size-6 items-center justify-center rounded-md border border-[var(--border-subtle)] text-[var(--text-muted)] hover:text-[var(--text-primary)]"
            >
              <ExternalLink className="size-3" />
            </a>
          )}
        </div>

        <select
          aria-label={`Move ${card.title} to lane`}
          value={card.lane}
          onChange={(e) => updateCard(card.id, { lane: e.target.value })}
          className="rounded border border-[var(--border-subtle)] bg-[var(--bg-base)] px-1.5 py-0.5 font-mono text-[10px] text-[var(--text-secondary)] focus:outline-none"
        >
          {PINBOARD_LANES.map((lane) => (
            <option key={lane} value={lane}>
              {lane}
            </option>
          ))}
        </select>
      </div>
    </article>
  );

  return (
    <div className="bg-studio-grid relative flex min-h-0 flex-1 flex-col overflow-hidden">
      <AsciiDitherBackdrop opacity={0.52} />
      {/* Pinboard Header */}
      <div className="relative z-10 flex flex-wrap items-center justify-between gap-3 border-b border-[var(--border-subtle)] bg-[var(--surface-inset)]/90 px-4 py-3 sm:px-6">
        <div className="space-y-0.5">
          <div className="flex items-center gap-2">
            <h2 className="font-hand text-[26px] leading-none text-[var(--editorial-warm)]">
              Session Pinboard
            </h2>
            <span className="rounded-full border border-[var(--border-subtle)] bg-[var(--surface-2)]/75 px-2 py-0.5 font-mono text-[10px] text-[var(--text-secondary)]">
              {cards.length} item · {priorityCount} prioritas · {doneCount}/{cards.length} selesai
            </span>
          </div>
          <p className="text-xs text-[var(--text-muted)]">
            Kartu yang kamu pin dari Friday Chat tersimpan lokal — instan dibuka ulang tanpa token tambahan.
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <div className="inline-flex rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-base)] p-0.5 text-xs">
            <button
              type="button"
              onClick={() => setViewMode("kanvas")}
              className={cn(
                "inline-flex items-center gap-1 rounded-md px-2.5 py-1",
                viewMode === "kanvas" ? "bg-white/10 text-white" : "text-[var(--text-muted)]",
              )}
            >
              <Columns3 className="size-3.5" />
              <span>Kanvas</span>
            </button>
            <button
              type="button"
              onClick={() => setViewMode("grid")}
              className={cn(
                "inline-flex items-center gap-1 rounded-md px-2.5 py-1",
                viewMode === "grid" ? "bg-white/10 text-white" : "text-[var(--text-muted)]",
              )}
            >
              <LayoutGrid className="size-3.5" />
              <span>Grid</span>
            </button>
          </div>

          {viewMode === "kanvas" && (
            <div className="hidden items-center gap-1 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-base)] px-2 py-1 font-mono text-[11px] text-[var(--text-secondary)] sm:inline-flex">
              <button type="button" onClick={() => setZoom((z) => Math.max(75, z - 12))} aria-label="Zoom out board">
                -
              </button>
              <span className="min-w-[36px] text-center">{zoom}%</span>
              <button type="button" onClick={() => setZoom((z) => Math.min(112, z + 12))} aria-label="Zoom in board">
                +
              </button>
              <button
                type="button"
                onClick={() => setZoom(100)}
                aria-label="Reset canvas zoom"
                className="ml-1 text-[var(--text-muted)] hover:text-[var(--text-primary)]"
              >
                <RotateCcw className="size-3" />
              </button>
            </div>
          )}

          <button
            type="button"
            onClick={() => setAdding((a) => !a)}
            className="inline-flex h-8 items-center gap-1 rounded-lg border border-[var(--editorial-warm)]/45 bg-[var(--editorial-warm-soft)] px-3 text-xs font-medium text-[var(--editorial-warm)] hover:border-[var(--editorial-warm)]"
          >
            <Plus className="size-3.5" />
            <span>Tambah Kartu</span>
          </button>
        </div>
      </div>

      {/* Filter Pills + Quick Creator */}
      <div className="relative z-10 flex flex-wrap items-center justify-between gap-2 border-b border-[var(--border-subtle)] px-4 py-2 sm:px-6">
        <div className="flex flex-wrap items-center gap-1.5 text-xs">
          {(
            [
              ["all", "Semua"],
              ["active", "Aktif"],
              ["priority", "Prioritas"],
              ["done", "Selesai"],
            ] as const
          ).map(([key, label]) => (
            <button
              key={key}
              type="button"
              onClick={() => setFilter(key)}
              aria-pressed={filter === key}
              className={cn(
                "rounded-full border px-2.5 py-0.5 transition-colors",
                filter === key
                  ? "border-[var(--editorial-warm)]/60 bg-[var(--editorial-warm-soft)] text-[var(--editorial-warm)]"
                  : "border-[var(--border-subtle)] text-[var(--text-secondary)] hover:text-[var(--text-primary)]",
              )}
            >
              {label}
            </button>
          ))}
        </div>

        <div className="flex items-center gap-1.5 text-[11px]">
          <input
            ref={backdropInputRef}
            type="file"
            accept="image/*"
            className="hidden"
            onChange={(e) => {
              handleBackdropFile(e.target.files?.[0]);
              e.target.value = "";
            }}
          />
          <button
            type="button"
            onClick={() => backdropInputRef.current?.click()}
            title="Upload custom photo for the ASCII dither backdrop"
            className="inline-flex items-center gap-1 rounded-full border border-[var(--border-subtle)] bg-[var(--surface-2)]/60 px-2.5 py-0.5 text-[var(--text-secondary)] transition-colors hover:border-white/20 hover:text-[var(--text-primary)]"
          >
            <ImagePlus className="size-3" />
            <span>Swap Backdrop</span>
          </button>
          {hasCustomBackdrop && (
            <button
              type="button"
              onClick={() => {
                setCustomBackdropImage(null);
                setHasCustomBackdrop(false);
              }}
              className="rounded-full border border-[var(--border-subtle)] px-2 py-0.5 text-[var(--text-muted)] hover:text-[var(--text-primary)]"
            >
              Reset
            </button>
          )}
        </div>
      </div>

      {adding && (
        <form
          onSubmit={handleAddCard}
          className="relative z-10 flex flex-wrap items-center gap-2 border-b border-[var(--border-subtle)] bg-[#101016] px-4 py-3 sm:px-6"
        >
          <input
            type="text"
            value={draftTitle}
            onChange={(e) => setDraftTitle(e.target.value)}
            placeholder="Judul kartu..."
            aria-label="Card title"
            className="min-w-[200px] flex-1 rounded-lg border border-white/15 bg-[var(--bg-base)] px-3 py-1.5 text-xs text-white focus:border-[var(--editorial-warm)] focus:outline-none"
          />
          <input
            type="text"
            value={draftNote}
            onChange={(e) => setDraftNote(e.target.value)}
            placeholder="Catatan singkat (opsional)..."
            aria-label="Card note"
            className="min-w-[180px] flex-1 rounded-lg border border-white/15 bg-[var(--bg-base)] px-3 py-1.5 text-xs text-white focus:border-[var(--editorial-warm)] focus:outline-none"
          />
          <select
            aria-label="Card lane"
            value={draftLane}
            onChange={(e) => setDraftLane(e.target.value)}
            className="rounded-lg border border-white/15 bg-[var(--bg-base)] px-2.5 py-1.5 text-xs text-white"
          >
            {PINBOARD_LANES.map((lane) => (
              <option key={lane} value={lane}>
                {lane}
              </option>
            ))}
          </select>
          <button
            type="submit"
            className="rounded-lg bg-[var(--editorial-warm)] px-3 py-1.5 text-xs font-semibold text-black hover:opacity-90"
          >
            Simpan
          </button>
        </form>
      )}

      {/* Board Canvas / Grid */}
      <div className="relative z-10 min-h-0 flex-1 overflow-auto p-4 sm:p-6">
        <span aria-hidden="true" className="pointer-events-none absolute left-3 top-2 select-none font-mono text-[11px] text-white/15">
          +
        </span>
        <span aria-hidden="true" className="pointer-events-none absolute right-3 top-2 select-none font-mono text-[11px] text-white/15">
          +
        </span>
        {filteredCards.length === 0 ? (
          <div className="mx-auto flex max-w-md flex-col items-center justify-center rounded-2xl border border-dashed border-[var(--border-default)] bg-[#0e0e13]/70 p-8 text-center">
            <span className="font-hand text-[24px] text-[var(--editorial-warm)]">
              Pinboard masih kosong
            </span>
            <p className="mt-1.5 text-xs leading-relaxed text-[var(--text-secondary)]">
              Klik tombol <strong>Pin</strong> di kartu riset/jawaban Friday Chat atau tekan{" "}
              <strong>+ Tambah Kartu</strong> untuk mulai menyusun ide.
            </p>
          </div>
        ) : viewMode === "grid" ? (
          <div className="mx-auto grid max-w-[1760px] grid-cols-1 gap-3.5 sm:grid-cols-2 xl:grid-cols-4">
            {filteredCards.map(renderCard)}
          </div>
        ) : (
          <div
            style={{
              transform: `scale(${zoom / 100})`,
              transformOrigin: "top left",
              width: `${Math.round((10000 / zoom))}%`,
            }}
            className="flex items-start gap-4 pb-6"
          >
            {activeLanes.map((lane) => {
              const laneCards = filteredCards.filter((c) => (c.lane || "Explore") === lane);
              return (
                <section
                  key={lane}
                  aria-label={`Lane ${lane}`}
                  onDragOver={(e) => {
                    e.preventDefault();
                    e.dataTransfer.dropEffect = "move";
                    if (dragOverLane !== lane) setDragOverLane(lane);
                  }}
                  onDragLeave={() => {
                    if (dragOverLane === lane) setDragOverLane(null);
                  }}
                  onDrop={(e) => {
                    e.preventDefault();
                    const droppedId = draggingCardId || e.dataTransfer.getData("text/plain");
                    if (droppedId) {
                      updateCard(droppedId, { lane });
                    }
                    setDraggingCardId(null);
                    setDragOverLane(null);
                  }}
                  className={cn(
                    "flex w-[300px] shrink-0 flex-col gap-3 rounded-2xl border bg-[#0d0d12]/85 p-3 transition-colors",
                    dragOverLane === lane
                      ? "border-[var(--accent-signal)]/75 bg-[#111522]/90"
                      : "border-[var(--border-subtle)]",
                  )}
                >
                  <div className="flex items-center justify-between px-1">
                    <h3 className="font-editorial text-[21px] leading-none text-[var(--text-primary)]">
                      {lane}
                    </h3>
                    <span className="font-mono text-[10.5px] text-[var(--text-muted)]">
                      {laneCards.length}
                    </span>
                  </div>
                  <div className="flex flex-col gap-2.5">
                    {laneCards.map(renderCard)}
                  </div>
                </section>
              );
            })}
          </div>
        )}
      </div>
    </div>
  );
}
