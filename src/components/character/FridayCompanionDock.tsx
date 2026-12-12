import * as React from "react";
import { Maximize2, Minimize2, Sparkles, X } from "lucide-react";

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
  isStreaming?: boolean;
  isListening?: boolean;
  isSpeaking?: boolean;
  audioLevel?: number;
  isOnline?: boolean;
  streamError?: string | null;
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

export function FridayCompanionDock({
  controller = fridayCharacterController,
  isStreaming = false,
  isListening = false,
  isSpeaking = false,
  audioLevel = 0,
  isOnline = true,
  streamError = null,
  className,
}: FridayCompanionDockProps) {
  const reducedMotion = usePrefersReducedMotion();
  const [snap, setSnap] = React.useState<CharacterControllerSnapshot>(() => controller.getSnapshot());
  const [expanded, setExpanded] = React.useState(false);
  const [hidden, setHidden] = React.useState(false);
  const [activeCat, setActiveCat] = React.useState<ExpressionCategory>("attitude");
  const speechIdRef = React.useRef<string | null>(null);

  React.useEffect(() => controller.subscribe(setSnap), [controller]);
  React.useEffect(() => {
    controller.setReducedMotion(reducedMotion);
  }, [controller, reducedMotion]);

  // Trigger subtle session greeting once per browser session
  React.useEffect(() => {
    const timer = window.setTimeout(() => {
      controller.triggerGreetingOncePerSession();
    }, 500);
    return () => window.clearTimeout(timer);
  }, [controller]);

  // Sync live AOI chat & voice states into the single authoritative controller
  React.useEffect(() => {
    if (!isOnline) {
      controller.transition("offline", { expression: "sleepy", force: true, note: "Offline" });
      return;
    }
    if (isSpeaking) {
      if (!speechIdRef.current) {
        speechIdRef.current = `voice-${Date.now()}`;
        controller.startSpeaking(speechIdRef.current);
      }
      return;
    }
    if (speechIdRef.current) {
      controller.stopSpeaking(speechIdRef.current, isListening ? "listening" : "idle");
      speechIdRef.current = null;
    }
    if (isListening) {
      controller.transition("listening", { expression: "interested", force: true, note: "Listening" });
    } else if (isStreaming) {
      controller.transition("thinking", { expression: "thinking", clip: "Thinking", force: true, note: "Thinking" });
    } else if (streamError) {
      controller.transition("concerned", {
        expression: "concerned",
        durationMs: 3600,
        force: true,
        note: "Stream error",
      });
    } else if (snap.state === "thinking" || snap.state === "listening" || snap.state === "offline") {
      controller.transition("idle", { force: true, note: "Ready" });
    }
  }, [controller, isOnline, isSpeaking, isListening, isStreaming, streamError, snap.state]);

  // Pipe live audio level to lip-sync viseme driver while speaking
  React.useEffect(() => {
    if (isSpeaking && speechIdRef.current) {
      controller.updateSpeechLevel(speechIdRef.current, audioLevel);
    }
  }, [controller, isSpeaking, audioLevel]);

  if (hidden) {
    return (
      <button
        type="button"
        onClick={() => setHidden(false)}
        title="Show Friday companion"
        className={cn(
          "inline-flex items-center gap-1.5 rounded-full border border-white/[0.12] bg-[#0c0d12]/90 px-3 py-1.5 text-xs text-[var(--text-secondary)] shadow-lg backdrop-blur-md hover:border-[var(--accent-signal)]/50 hover:text-[var(--text-primary)]",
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

  return (
    <>
      {/* Compact Interactive Companion Dock */}
      {!expanded && (
        <div
          className={cn(
            "group relative flex flex-col items-center rounded-2xl border border-white/[0.1] bg-[#0c0d12]/88 p-2 shadow-2xl backdrop-blur-md transition-colors hover:border-[var(--accent-signal)]/40",
            className,
          )}
        >
          <div className="flex w-full items-center justify-between gap-1 px-1 pb-1">
            <span className="truncate font-mono text-[10px] uppercase tracking-wider text-[var(--accent-soft)]">
              {EXPRESSION_LIBRARY[snap.expression]?.label || snap.state}
            </span>
            <div className="flex items-center gap-0.5">
              <button
                type="button"
                onClick={() => setExpanded(true)}
                title="Expand Friday character studio"
                aria-label="Expand Friday character"
                className="inline-flex size-6 items-center justify-center rounded-md text-[var(--text-muted)] hover:bg-white/[0.06] hover:text-[var(--text-primary)]"
              >
                <Maximize2 className="size-3" />
              </button>
              <button
                type="button"
                onClick={() => setHidden(true)}
                title="Hide companion"
                aria-label="Hide Friday companion"
                className="inline-flex size-6 items-center justify-center rounded-md text-[var(--text-muted)] hover:bg-white/[0.06] hover:text-[var(--text-primary)]"
              >
                <X className="size-3" />
              </button>
            </div>
          </div>

          <FridayCharacterCanvas
            controller={controller}
            paused={expanded}
            className="h-[116px] w-[124px] rounded-xl bg-gradient-to-b from-white/[0.02] to-transparent"
          />

          <div className="mt-1 flex w-full items-center justify-between px-1 font-mono text-[10px] text-[var(--text-muted)]">
            <span className="truncate">{snap.lastReactionNote}</span>
            <span className="size-1.5 shrink-0 rounded-full bg-[var(--accent-signal)]" />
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
            <div className="relative flex min-h-[300px] flex-1 flex-col items-center justify-center bg-[radial-gradient(circle_at_50%_35%,rgba(59,130,246,0.14),transparent_68%)] p-6">
              <div className="absolute top-4 left-4 flex items-center gap-2">
                <h2 className="font-editorial text-2xl text-[var(--text-primary)]">Friday</h2>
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
                Move cursor to guide gaze · Click Friday for contextual reactions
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
                  Hand & Body Gestures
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
