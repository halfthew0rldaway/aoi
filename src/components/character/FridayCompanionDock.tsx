import * as React from "react";
import { ExternalLink, Maximize2, MessageSquare, Minimize2, Sparkles, X } from "lucide-react";

import {
  fridayCharacterController,
  type CharacterControllerSnapshot,
  type FridayCharacterController,
} from "@/character/controller";
import {
  ALL_EXPRESSION_IDS,
  EXPRESSION_LIBRARY,
  type CharacterClipName,
  type ExpressionCategory,
  type ExpressionId,
} from "@/character/expressions";
import { FridayCharacterCanvas } from "@/components/character/FridayCharacterCanvas";
import { Badge } from "@/components/ui/badge";
import { ScrollArea } from "@/components/ui/scroll-area";
import { usePrefersReducedMotion } from "@/components/ui/tree-nav-utils/use-typewriter";
import { cn } from "@/lib/utils";

export interface FridayCompanionDockProps {
  controller?: FridayCharacterController;
  onAskAboutArticle?: (title: string, url?: string) => void;
  className?: string;
}

const CATEGORY_TABS: Array<{ id: ExpressionCategory; label: string }> = [
  { id: "everyday", label: "Everyday" },
  { id: "attitude", label: "Attitude" },
  { id: "reaction", label: "Reactions" },
  { id: "detail", label: "Details" },
];

const GESTURE_CLIPS: CharacterClipName[] = [
  "Greeting",
  "Thinking",
  "Speaking",
  "Celebrating",
  "Facepalm",
  "Idle",
];

const MASCOT_W = 136;
const MASCOT_H = 148;
const BUBBLE_W = 280;

export function FridayCompanionDock({
  controller = fridayCharacterController,
  onAskAboutArticle,
  className,
}: FridayCompanionDockProps) {
  const reducedMotion = usePrefersReducedMotion();
  const [snap, setSnap] = React.useState<CharacterControllerSnapshot>(() => controller.getSnapshot());
  const [expanded, setExpanded] = React.useState(false);
  const [hidden, setHidden] = React.useState(false);
  const [activeCat, setActiveCat] = React.useState<ExpressionCategory>("attitude");
  const [viewport, setViewport] = React.useState<{ w: number; h: number }>(() => ({
    w: typeof window !== "undefined" ? window.innerWidth : 1280,
    h: typeof window !== "undefined" ? window.innerHeight : 800,
  }));

  React.useEffect(() => controller.subscribe(setSnap), [controller]);
  React.useEffect(() => {
    controller.setReducedMotion(reducedMotion);
  }, [controller, reducedMotion]);

  React.useEffect(() => {
    const onResize = () => setViewport({ w: window.innerWidth, h: window.innerHeight });
    window.addEventListener("resize", onResize);
    return () => window.removeEventListener("resize", onResize);
  }, []);

  // Trigger subtle welcome greeting once per browser session
  React.useEffect(() => {
    const timer = window.setTimeout(() => {
      controller.triggerGreetingOncePerSession();
    }, 600);
    return () => window.clearTimeout(timer);
  }, [controller]);

  // Compute collision-aware floating position: idle corner OR smoothly gliding beside hovered article
  const floatingLayout = React.useMemo(() => {
    const pad = 16;
    const defaultX = Math.max(pad, viewport.w - MASCOT_W - 22);
    const defaultY = Math.max(pad, viewport.h - MASCOT_H - 94);

    const art = snap.hoveredArticle;
    if (!art || expanded || viewport.w < 720) {
      return {
        x: defaultX,
        y: defaultY,
        bubbleSide: "left" as const,
        orientX: 0,
        orientY: 0,
      };
    }

    // Prefer placing Friday cleanly to the right of the article card; if not enough room, place to the left
    const roomRight = viewport.w - art.rect.right;
    const placeRight = roomRight >= MASCOT_W + 24;
    const rawX = placeRight ? art.rect.right + 14 : art.rect.left - MASCOT_W - 14;
    const clampedX = Math.max(pad, Math.min(viewport.w - MASCOT_W - pad, rawX));
    const rawY = art.rect.top + Math.min(24, Math.max(0, (art.rect.height - MASCOT_H) * 0.35));
    const clampedY = Math.max(64, Math.min(viewport.h - MASCOT_H - 96, rawY));

    // Direction vector from mascot toward article center so Friday turns its head & eyes toward the article
    const artCx = art.rect.left + art.rect.width * 0.5;
    const artCy = art.rect.top + art.rect.height * 0.5;
    const mascotCx = clampedX + MASCOT_W * 0.5;
    const mascotCy = clampedY + MASCOT_H * 0.5;
    const orientX = Math.max(-0.85, Math.min(0.85, (artCx - mascotCx) / 260));
    const orientY = Math.max(-0.6, Math.min(0.6, -(artCy - mascotCy) / 260));

    const bubbleSide: "left" | "right" = clampedX + MASCOT_W + BUBBLE_W + 20 < viewport.w ? "right" : "left";

    return {
      x: clampedX,
      y: clampedY,
      bubbleSide,
      orientX,
      orientY,
    };
  }, [snap.hoveredArticle, viewport, expanded]);

  // Orient Friday's gaze toward the hovered article while active
  React.useEffect(() => {
    if (snap.hoveredArticle) {
      controller.setPointer(floatingLayout.orientX, floatingLayout.orientY);
    } else {
      controller.setPointer(0, 0);
    }
  }, [controller, snap.hoveredArticle, floatingLayout.orientX, floatingLayout.orientY]);

  if (hidden) {
    return (
      <button
        type="button"
        onClick={() => setHidden(false)}
        title="Show Friday robotic companion"
        className={cn(
          "fixed right-5 bottom-24 z-30 inline-flex items-center gap-1.5 rounded-full border border-white/[0.12] bg-[#0c0d12]/90 px-3 py-1.5 text-xs text-[var(--text-secondary)] shadow-lg backdrop-blur-md hover:border-[var(--accent-signal)]/50 hover:text-[var(--text-primary)]",
          className,
        )}
      >
        <Sparkles className="size-3.5 text-[var(--accent-soft)]" />
        <span>Friday</span>
      </button>
    );
  }

  const exprList: ExpressionId[] = ALL_EXPRESSION_IDS.filter(
    (id) => EXPRESSION_LIBRARY[id].category === activeCat,
  );
  const activeArticle = snap.hoveredArticle;

  return (
    <>
      {/* Floating Spatial Robotic Companion */}
      {!expanded && (
        <div
          style={{
            transform: `translate3d(${Math.round(floatingLayout.x)}px, ${Math.round(floatingLayout.y)}px, 0)`,
            transition: reducedMotion
              ? "none"
              : "transform 520ms cubic-bezier(0.22, 1, 0.36, 1)",
          }}
          className={cn(
            "pointer-events-none fixed top-0 left-0 z-30 hidden sm:block",
            className,
          )}
        >
          <div className="relative flex items-start">
            {/* Floating Contextual Article Summary Speech Bubble */}
            {activeArticle && (
              <div
                onMouseEnter={() =>
                  controller.dispatchEvent({ type: "article.hover_enter", article: activeArticle })
                }
                onMouseLeave={() =>
                  controller.dispatchEvent({ type: "article.hover_leave", articleId: activeArticle.id })
                }
                style={{ width: BUBBLE_W }}
                className={cn(
                  "pointer-events-auto absolute top-1 z-40 rounded-2xl border border-[var(--accent-signal)]/35 bg-[#0d1018]/96 p-3.5 shadow-2xl backdrop-blur-xl",
                  floatingLayout.bubbleSide === "left" ? "right-[146px]" : "left-[146px]",
                )}
              >
                <div className="flex items-start justify-between gap-2">
                  <div className="flex items-center gap-1.5 font-mono text-[10px] uppercase tracking-wider text-[var(--accent-soft)]">
                    <Sparkles className="size-3" />
                    <span className="truncate">{activeArticle.source || "Friday Brief"}</span>
                  </div>
                  <button
                    type="button"
                    onClick={() => controller.clearHoveredArticle()}
                    aria-label="Close summary bubble"
                    className="rounded p-0.5 text-[var(--text-muted)] hover:bg-white/[0.06] hover:text-white"
                  >
                    <X className="size-3" />
                  </button>
                </div>

                <h4 className="mt-1.5 line-clamp-2 text-xs font-semibold leading-snug text-[var(--text-primary)]">
                  {activeArticle.title}
                </h4>

                <p className="mt-1.5 max-h-28 overflow-y-auto text-[11.5px] leading-relaxed text-[var(--text-secondary)]">
                  {activeArticle.summary || "Hover summary unavailable — open the article or ask Friday to analyze it."}
                </p>

                <div className="mt-2.5 flex items-center justify-between gap-2 border-t border-white/[0.08] pt-2">
                  {onAskAboutArticle && (
                    <button
                      type="button"
                      onClick={() => {
                        const t = activeArticle.title;
                        const u = activeArticle.url;
                        controller.clearHoveredArticle();
                        onAskAboutArticle(t, u);
                      }}
                      className="inline-flex items-center gap-1 rounded-md bg-[var(--accent-muted)] px-2 py-1 text-[10.5px] font-medium text-[var(--accent-soft)] hover:bg-[var(--accent-signal)]/25"
                    >
                      <MessageSquare className="size-3" />
                      <span>Ask Friday</span>
                    </button>
                  )}
                  {activeArticle.url && (
                    <a
                      href={activeArticle.url}
                      target="_blank"
                      rel="noopener noreferrer"
                      className="inline-flex items-center gap-1 text-[10.5px] text-[var(--text-muted)] hover:text-[var(--text-primary)]"
                    >
                      <span>Source</span>
                      <ExternalLink className="size-3" />
                    </a>
                  )}
                </div>
              </div>
            )}

            {/* Floating Robotic Mascot Pod */}
            <div className="pointer-events-auto group relative flex w-[136px] flex-col items-center rounded-2xl border border-white/[0.1] bg-[#0c0d12]/82 p-1.5 shadow-2xl backdrop-blur-md transition-colors hover:border-[var(--accent-signal)]/45">
              <div className="flex w-full items-center justify-between gap-1 px-1 pb-0.5">
                <span className="truncate font-mono text-[9.5px] uppercase tracking-wider text-[var(--accent-soft)]">
                  {EXPRESSION_LIBRARY[snap.expression]?.label || snap.state}
                </span>
                <div className="flex items-center gap-0.5">
                  <button
                    type="button"
                    onClick={() => {
                      controller.clearHoveredArticle();
                      setExpanded(true);
                    }}
                    title="Expand Friday character studio"
                    aria-label="Expand Friday character"
                    className="inline-flex size-5 items-center justify-center rounded-md text-[var(--text-muted)] hover:bg-white/[0.06] hover:text-[var(--text-primary)]"
                  >
                    <Maximize2 className="size-3" />
                  </button>
                  <button
                    type="button"
                    onClick={() => {
                      controller.clearHoveredArticle();
                      setHidden(true);
                    }}
                    title="Hide companion"
                    aria-label="Hide Friday companion"
                    className="inline-flex size-5 items-center justify-center rounded-md text-[var(--text-muted)] hover:bg-white/[0.06] hover:text-[var(--text-primary)]"
                  >
                    <X className="size-3" />
                  </button>
                </div>
              </div>

              <FridayCharacterCanvas
                controller={controller}
                paused={expanded}
                className="h-[108px] w-[122px] rounded-xl bg-gradient-to-b from-white/[0.02] to-transparent"
              />

              <div className="mt-0.5 flex w-full items-center justify-between px-1 font-mono text-[9.5px] text-[var(--text-muted)]">
                <span className="truncate">{snap.lastReactionNote}</span>
                <span className="size-1.5 shrink-0 rounded-full bg-[var(--accent-signal)]" />
              </div>
            </div>
          </div>
        </div>
      )}

      {/* Expanded Character Studio & Expression Playground */}
      {expanded && (
        <div
          role="dialog"
          aria-modal="true"
          aria-label="Friday Character Studio"
          className="fixed inset-0 z-50 flex items-center justify-center bg-black/75 p-4 backdrop-blur-sm"
        >
          <div className="flex max-h-[88vh] w-full max-w-4xl flex-col overflow-hidden rounded-2xl border border-white/[0.12] bg-[#0c0d12] shadow-2xl lg:flex-row">
            {/* Left 3D Stage */}
            <div className="relative flex min-h-[300px] flex-1 flex-col items-center justify-center bg-[radial-gradient(circle_at_50%_35%,rgba(59,130,246,0.16),transparent_68%)] p-6">
              <div className="absolute top-4 left-4 flex items-center gap-2">
                <h2 className="font-editorial text-2xl text-[var(--text-primary)]">Friday Mk-II</h2>
                <Badge variant="accent" className="font-mono text-[10px] uppercase">
                  {snap.state}
                </Badge>
              </div>
              <button
                type="button"
                onClick={() => setExpanded(false)}
                aria-label="Collapse Friday character"
                className="absolute top-4 right-4 inline-flex size-8 items-center justify-center rounded-lg border border-white/[0.12] bg-[#09090b] text-[var(--text-secondary)] hover:text-white"
              >
                <Minimize2 className="size-4" />
              </button>

              <FridayCharacterCanvas
                controller={controller}
                className="h-[320px] w-[320px] sm:h-[360px] sm:w-[360px]"
              />

              <p className="mt-2 font-mono text-xs text-[var(--text-secondary)]">
                Expression: <span className="text-[var(--accent-soft)]">{EXPRESSION_LIBRARY[snap.expression]?.label}</span> ·
                Gesture: <span className="text-[var(--text-primary)]">{snap.clip}</span>
              </p>
              <p className="mt-1 text-[11px] text-[var(--text-muted)]">
                Move cursor to guide optical gaze · Click Friday for personality reactions
              </p>
            </div>

            {/* Right Expression & Gesture Controls */}
            <div className="flex w-full flex-col border-t border-white/[0.08] bg-[#09090b] lg:w-[340px] lg:border-t-0 lg:border-l">
              <div className="border-b border-white/[0.08] p-3.5">
                <div className="flex flex-wrap gap-1.5">
                  {CATEGORY_TABS.map((cat) => (
                    <button
                      key={cat.id}
                      type="button"
                      onClick={() => setActiveCat(cat.id)}
                      className={cn(
                        "rounded-lg px-2.5 py-1 text-xs font-medium transition-colors",
                        activeCat === cat.id
                          ? "bg-[var(--accent-muted)] text-[var(--accent-soft)]"
                          : "text-[var(--text-secondary)] hover:bg-white/[0.05] hover:text-white",
                      )}
                    >
                      {cat.label}
                    </button>
                  ))}
                </div>
              </div>

              <ScrollArea className="max-h-[260px] flex-1 lg:max-h-none">
                <div className="grid grid-cols-2 gap-1.5 p-3.5">
                  {exprList.map((id) => {
                    const active = snap.expression === id;
                    return (
                      <button
                        key={id}
                        type="button"
                        onClick={() => controller.previewExpression(id, 6000)}
                        className={cn(
                          "rounded-lg border px-2.5 py-2 text-left text-xs transition-colors",
                          active
                            ? "border-[var(--accent-signal)]/60 bg-[var(--accent-muted)] font-medium text-[var(--accent-soft)]"
                            : "border-white/[0.08] bg-[var(--surface-1)] text-[var(--text-secondary)] hover:border-white/[0.2] hover:text-white",
                        )}
                      >
                        {EXPRESSION_LIBRARY[id].label}
                      </button>
                    );
                  })}
                </div>
              </ScrollArea>

              <div className="border-t border-white/[0.08] p-3.5">
                <p className="mb-2 font-mono text-[10px] uppercase tracking-wider text-[var(--text-muted)]">
                  Robotic Gestures
                </p>
                <div className="flex flex-wrap gap-1.5">
                  {GESTURE_CLIPS.map((clip) => (
                    <button
                      key={clip}
                      type="button"
                      onClick={() =>
                        controller.transition("curious", {
                          expression: snap.expression,
                          clip,
                          durationMs: 4000,
                          force: true,
                          note: `Gesture: ${clip}`,
                        })
                      }
                      className={cn(
                        "rounded-md border px-2 py-1 text-[11px] transition-colors",
                        snap.clip === clip
                          ? "border-[var(--accent-signal)]/50 bg-[var(--accent-muted)] text-[var(--accent-soft)]"
                          : "border-white/[0.1] bg-[var(--surface-1)] text-[var(--text-secondary)] hover:text-white",
                      )}
                    >
                      {clip}
                    </button>
                  ))}
                </div>
              </div>
            </div>
          </div>
        </div>
      )}
    </>
  );
}

export default FridayCompanionDock;
