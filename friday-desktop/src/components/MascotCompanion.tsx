import * as React from "react";
import { ChevronDown, ChevronUp, X } from "lucide-react";
import { buildTypingSteps, type MascotActionKind, type MascotMessageItem } from "../lib/mascotEngine";
import type { DesktopSettings, MascotPose } from "../types";
import { Friday2DRig } from "./Friday2DRig";

export interface MascotSpeechBubbleProps {
  message: MascotMessageItem;
  settings: DesktopSettings;
  queueCount?: number;
  attachedPose?: boolean;
  onAction: (kind: MascotActionKind, message: MascotMessageItem) => void;
  onSnooze?: (minutes: number, message: MascotMessageItem) => void;
  onDismiss: (message: MascotMessageItem, isAuto?: boolean) => void;
  onTypingChange?: (isTyping: boolean) => void;
}

/**
 * Reusable speech bubble attached visually to the Friday Mk-II mascot.
 * Features punctuation-aware typing reveal, click-to-skip, expansion,
 * snooze/action controls, safe timer cleanup, and auto-dismissal.
 */
export function MascotSpeechBubble({
  message,
  settings,
  queueCount = 0,
  attachedPose = false,
  onAction,
  onSnooze,
  onDismiss,
  onTypingChange,
}: MascotSpeechBubbleProps) {
  const [revealed, setRevealed] = React.useState(message.instant ? message.text : "");
  const [isDone, setIsDone] = React.useState(message.instant);
  const [expanded, setExpanded] = React.useState(false);
  const typingGenRef = React.useRef(0);
  const isTypingRef = React.useRef(false);
  const onTypingChangeRef = React.useRef(onTypingChange);
  onTypingChangeRef.current = onTypingChange;

  const setTypingSync = React.useCallback((val: boolean) => {
    if (isTypingRef.current === val) return;
    isTypingRef.current = val;
    onTypingChangeRef.current?.(val);
  }, []);

  const [osReducedMotion, setOsReducedMotion] = React.useState(() =>
    typeof window !== "undefined" && typeof window.matchMedia === "function"
      ? window.matchMedia("(prefers-reduced-motion: reduce)").matches
      : false,
  );
  React.useEffect(() => {
    if (typeof window === "undefined" || typeof window.matchMedia !== "function") return;
    const mq = window.matchMedia("(prefers-reduced-motion: reduce)");
    const onChange = (e: MediaQueryListEvent) => setOsReducedMotion(e.matches);
    mq.addEventListener?.("change", onChange);
    return () => mq.removeEventListener?.("change", onChange);
  }, []);
  const effectiveReducedMotion = Boolean(settings.reducedMotion || osReducedMotion);

  const steps = React.useMemo(
    () =>
      buildTypingSteps(
        message.text,
        message.instant ? "instant" : settings.mascotTypingMode || "animated",
        settings.mascotTypingSpeed || "normal",
        effectiveReducedMotion,
      ),
    [message.text, message.instant, settings.mascotTypingMode, settings.mascotTypingSpeed, effectiveReducedMotion],
  );

  // Typing reveal timer (monotonic generation guard prevents stale callbacks & mid-swap idle flash!)
  React.useEffect(() => {
    const gen = ++typingGenRef.current;
    let timer: number | null = null;

    if (steps.length <= 1 || steps[0].delayMs === 0) {
      setRevealed(message.text);
      setIsDone(true);
      setTypingSync(false);
      return;
    }

    setExpanded(false);
    setRevealed(steps[0].text);
    setIsDone(false);
    setTypingSync(true);

    let idx = 0;
    const tick = () => {
      if (typingGenRef.current !== gen) return;
      const delay = steps[idx].delayMs;
      timer = window.setTimeout(() => {
        if (typingGenRef.current !== gen) return;
        idx += 1;
        if (idx >= steps.length) {
          setRevealed(message.text);
          setIsDone(true);
          setTypingSync(false);
          return;
        }
        setRevealed(steps[idx].text);
        if (idx === steps.length - 1) {
          setIsDone(true);
          setTypingSync(false);
          return;
        }
        tick();
      }, delay);
    };
    tick();

    return () => {
      if (timer !== null) window.clearTimeout(timer);
    };
  }, [message.id, message.text, steps, setTypingSync]);

  // Clear typing flag cleanly only when the bubble actually unmounts
  React.useEffect(() => {
    return () => {
      typingGenRef.current += 1;
      setTypingSync(false);
    };
  }, [setTypingSync]);

  // Auto-dismiss only AFTER typing finishes (keyed on message.id so unrelated re-renders never reset the timer)
  React.useEffect(() => {
    if (!isDone || expanded) return;
    const t = window.setTimeout(() => {
      onDismiss(message, true);
    }, Math.max(2500, message.durationMs));
    return () => window.clearTimeout(t);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [isDone, expanded, message.id, message.durationMs, onDismiss]);

  const skipTyping = () => {
    if (!isDone) {
      setRevealed(message.text);
      setIsDone(true);
      setTypingSync(false);
    } else if (message.expandable) {
      setExpanded((e) => !e);
    }
  };

  const bubblePose: MascotPose = !isDone ? "talking" : message.pose;
  const hasActions = Boolean(message.action || (message.snoozeMinutes && onSnooze));

  return (
    <div
      className={`fd-mascot-bubble-wrap ${attachedPose ? "attached" : "compact"} ${
        message.compactOnly ? "single-line" : ""
      } ${hasActions ? "has-actions" : "no-actions"} ${
        message.priority === "urgent" ? "urgent" : message.category === "reminder" ? "reminder" : ""
      }`}
      role={message.priority === "urgent" ? "alert" : "status"}
      aria-live="polite"
      onKeyDown={(e) => {
        if (e.key === "Escape") {
          e.stopPropagation();
          onDismiss(message, false);
        }
      }}
    >
      {/* Region 1: Reserved mascot slot (independent of text wrapping & typing shifts) */}
      {attachedPose && (
        <div className="fd-mascot-peek-avatar" aria-hidden="true">
          <div className="fd-mascot-optical-shift">
            <Friday2DRig
              size={34}
              compact
              showGestureHand
              pose={bubblePose}
              expression={message.expression}
              paused={settings.mascotPaused}
              reducedMotion={effectiveReducedMotion}
              intensity={settings.notchAnimationIntensity || "balanced"}
            />
          </div>
        </div>
      )}

      {/* Region 2: Flexible message region with ghost sizer for zero layout shift while typing */}
      <div className="fd-mascot-bubble-card">
        <button
          type="button"
          className={`fd-mascot-bubble-text ${expanded ? "expanded" : ""}`}
          onClick={skipTyping}
          title={!isDone ? "Click to show full message" : message.expandable ? "Click to expand" : undefined}
        >
          <span className="fd-mascot-bubble-sizer">
            <span className="fd-mascot-bubble-ghost" aria-hidden="true">
              {message.text}
            </span>
            <span className="fd-mascot-bubble-live">
              {revealed}
              {!isDone && <span className="fd-typing-caret" aria-hidden="true" />}
            </span>
          </span>
        </button>

        {hasActions && (
          <div className="fd-mascot-bubble-actions">
            {message.action && (
              <button
                type="button"
                className="fd-text-action primary"
                onClick={() => onAction(message.action!.kind, message)}
              >
                {message.action.label}
              </button>
            )}
            {message.snoozeMinutes && onSnooze && (
              <button
                type="button"
                className="fd-text-action"
                onClick={() => onSnooze(message.snoozeMinutes!, message)}
              >
                Snooze {message.snoozeMinutes}m
              </button>
            )}
          </div>
        )}
      </div>

      {/* Region 3: Dedicated dismissal / secondary controls region */}
      <div className="fd-mascot-bubble-top-actions">
        {queueCount > 0 && <span className="fd-mascot-queue-count">+{queueCount}</span>}
        {message.expandable && isDone && (
          <button
            type="button"
            className="fd-mascot-icon-btn"
            onClick={() => setExpanded((e) => !e)}
            aria-label={expanded ? "Collapse message" : "Expand message"}
          >
            {expanded ? <ChevronUp size={12} /> : <ChevronDown size={12} />}
          </button>
        )}
        <button
          type="button"
          className="fd-mascot-icon-btn"
          onClick={() => onDismiss(message, false)}
          aria-label="Dismiss message"
        >
          <X size={12} />
        </button>
      </div>
    </div>
  );
}

export interface MascotQuickPanelProps {
  moodLabel: string;
  modeLabel: string;
  continuousLabel: string;
  onAction: (action: "chat" | "focus" | "activity" | "snooze_break" | "wave" | "settings" | "hide") => void;
  onClose: () => void;
}

/**
 * Compact interactive menu opened by clicking the Friday mascot inside the Notch.
 */
export function MascotQuickPanel({
  moodLabel,
  modeLabel,
  continuousLabel,
  onAction,
  onClose,
}: MascotQuickPanelProps) {
  return (
    <div
      className="fd-mascot-popover"
      role="dialog"
      aria-label="Friday companion actions"
      onKeyDown={(e) => {
        if (e.key === "Escape") {
          e.stopPropagation();
          onClose();
        }
      }}
    >
      <div className="fd-mascot-popover-head">
        <div>
          <strong className="fd-mascot-popover-title">Friday</strong>
          <span className="fd-mascot-popover-sub">
            {moodLabel} · {modeLabel}
            {continuousLabel ? ` · ${continuousLabel}` : ""}
          </span>
        </div>
        <button type="button" className="fd-text-action dismiss" onClick={onClose} aria-label="Close menu">
          <X size={11} />
        </button>
      </div>
      <div className="fd-mascot-popover-grid">
        <button type="button" className="fd-util-btn" onClick={() => onAction("chat")}>Ask Friday</button>
        <button type="button" className="fd-util-btn" onClick={() => onAction("focus")}>Focus</button>
        <button type="button" className="fd-util-btn" onClick={() => onAction("activity")}>Activity</button>
        <button type="button" className="fd-util-btn" onClick={() => onAction("wave")}>Say Hi</button>
        <button type="button" className="fd-util-btn" onClick={() => onAction("snooze_break")}>Snooze 15m</button>
        <button type="button" className="fd-util-btn" onClick={() => onAction("settings")}>Personality</button>
      </div>
      <button type="button" className="fd-mascot-popover-foot" onClick={() => onAction("hide")}>
        Hide mascot (re-enable in Settings)
      </button>
    </div>
  );
}
