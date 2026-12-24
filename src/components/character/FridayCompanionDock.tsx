import * as React from "react";
import {
  Bell,
  BellOff,
  Calendar,
  ExternalLink,
  Home,
  MessageSquare,
  Minimize2,
  Palette,
  RotateCcw,
  SlidersHorizontal,
  Sparkles,
  Target,
  Volume2,
  VolumeX,
  X,
} from "lucide-react";

import {
  FRIDAY_SKINS,
  FRIDAY_SKIN_ORDER,
  getFridaySkinSpec,
  type FridaySkinId,
  type MascotVisibilityMode,
  type ReducedMotionMode,
} from "@/character/behaviorConfig";
import {
  SAFE_WANDER_ANCHORS,
  findAnchorById,
  findNearestSafeAnchor,
  resolveObstacleFreePosition,
  type ObstacleRect,
} from "@/character/locomotionEngine";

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
import { FridayAmbientProps, FridayVfxOverlay } from "@/components/character/FridayVfxOverlay";
import { Badge } from "@/components/ui/badge";
import { ScrollArea } from "@/components/ui/scroll-area";
import { usePrefersReducedMotion } from "@/components/ui/tree-nav-utils/use-typewriter";
import { cn } from "@/lib/utils";

export interface FridayCompanionDockProps {
  controller?: FridayCharacterController;
  onAskAboutArticle?: (title: string, url?: string) => void;
  onNavigateSurface?: (surface: "chat" | "situation" | "reminders" | "intel") => void;
  onFocusChat?: () => void;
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

const BUBBLE_W = 284;
const SAFE_PAD_X = 16;
const SAFE_TOP = 64;
const SAFE_BOTTOM = 88;
const DRAG_THRESHOLD_PX = 6;
const POS_STORAGE_KEY = "aoi.friday.floatPos.v1";

interface SavedFloatRatio {
  rx: number;
  ry: number;
}

function readSavedRatio(): SavedFloatRatio | null {
  if (typeof window === "undefined") return null;
  try {
    const raw = window.localStorage.getItem(POS_STORAGE_KEY);
    if (!raw) return null;
    const parsed = JSON.parse(raw) as Partial<SavedFloatRatio>;
    if (
      typeof parsed.rx === "number" &&
      typeof parsed.ry === "number" &&
      Number.isFinite(parsed.rx) &&
      Number.isFinite(parsed.ry)
    ) {
      return {
        rx: Math.max(0, Math.min(1, parsed.rx)),
        ry: Math.max(0, Math.min(1, parsed.ry)),
      };
    }
  } catch {
    // ignore storage errors
  }
  return null;
}

function writeSavedRatio(ratio: SavedFloatRatio | null): void {
  if (typeof window === "undefined") return;
  try {
    if (ratio) {
      window.localStorage.setItem(POS_STORAGE_KEY, JSON.stringify(ratio));
    } else {
      window.localStorage.removeItem(POS_STORAGE_KEY);
    }
  } catch {
    // ignore storage errors
  }
}

export function FridayCompanionDock({
  controller = fridayCharacterController,
  onAskAboutArticle,
  onNavigateSurface,
  onFocusChat,
  className,
}: FridayCompanionDockProps) {
  const osReducedMotion = usePrefersReducedMotion();
  const [snap, setSnap] = React.useState<CharacterControllerSnapshot>(() => controller.getSnapshot());
  const [expanded, setExpanded] = React.useState(false);
  const [menuOpen, setMenuOpen] = React.useState(false);
  const [hidden, setHidden] = React.useState(() => controller.getConfig().visibilityMode === "hidden");
  const [activeCat, setActiveCat] = React.useState<ExpressionCategory>("attitude");
  const [viewport, setViewport] = React.useState<{ w: number; h: number }>(() => ({
    w: typeof window !== "undefined" ? window.innerWidth : 1280,
    h: typeof window !== "undefined" ? window.innerHeight : 800,
  }));
  const [savedRatio, setSavedRatio] = React.useState<SavedFloatRatio | null>(() => readSavedRatio());
  const [behaviorCfg, setBehaviorCfg] = React.useState(() => controller.getConfig());
  const [dragPos, setDragPos] = React.useState<{ x: number; y: number } | null>(null);
  const [isDragging, setIsDragging] = React.useState(false);
  const [isHovered, setIsHovered] = React.useState(false);
  const [obstacles, setObstacles] = React.useState<ObstacleRect[]>([]);
  const [travelTiltDeg, setTravelTiltDeg] = React.useState(0);
  const prevPosRef = React.useRef<{ x: number; y: number } | null>(null);
  const dockRef = React.useRef<HTMLDivElement | null>(null);

  const reducedMotion =
    behaviorCfg.reducedMotionMode === "on"
      ? true
      : behaviorCfg.reducedMotionMode === "off"
        ? false
        : osReducedMotion;

  const dragStateRef = React.useRef<{
    pointerId: number;
    startClientX: number;
    startClientY: number;
    originX: number;
    originY: number;
    moved: boolean;
  } | null>(null);

  React.useEffect(() => controller.subscribe(setSnap), [controller]);
  React.useEffect(() => {
    controller.setReducedMotion(reducedMotion);
  }, [controller, reducedMotion]);

  // Snapshot real UI obstacle rectangles on resize / module switch (zero polling)
  const measureObstacles = React.useCallback(() => {
    if (typeof document === "undefined") return;
    const selectors = [
      "[data-chat-composer]",
      "textarea[placeholder*='Friday']",
      "nav[aria-label='Mobile navigation']",
      "[data-mobile-nav]",
    ];
    const rects: ObstacleRect[] = [];
    for (const sel of selectors) {
      document.querySelectorAll<HTMLElement>(sel).forEach((el) => {
        const r = el.getBoundingClientRect();
        if (r.width > 40 && r.height > 20) {
          rects.push({ left: r.left - 8, top: r.top - 8, right: r.right + 8, bottom: r.bottom + 8 });
        }
      });
    }
    setObstacles(rects);
  }, []);

  React.useEffect(() => {
    measureObstacles();
    const timer = window.setTimeout(measureObstacles, 250);
    return () => window.clearTimeout(timer);
  }, [measureObstacles, snap.currentModule, viewport.w, viewport.h]);

  React.useEffect(() => {
    const onResize = () => setViewport({ w: window.innerWidth, h: window.innerHeight });
    const onVisibility = () => controller.handleVisibilityChange(document.visibilityState === "visible");
    window.addEventListener("resize", onResize);
    document.addEventListener("visibilitychange", onVisibility);
    return () => {
      window.removeEventListener("resize", onResize);
      document.removeEventListener("visibilitychange", onVisibility);
    };
  }, [controller]);

  // Close mini-menu on outside click or Escape; Alt+Shift+F toggles Studio
  React.useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.altKey && e.shiftKey && e.key.toLowerCase() === "f") {
        e.preventDefault();
        setHidden(false);
        setMenuOpen(false);
        controller.setInteracting(false);
        setExpanded((prev) => !prev);
      } else if (e.key === "Escape") {
        if (menuOpen) {
          setMenuOpen(false);
          controller.setInteracting(false);
        } else if (expanded) {
          setExpanded(false);
        }
      }
    };
    const onDocPointerDown = (e: PointerEvent) => {
      if (menuOpen && dockRef.current && !dockRef.current.contains(e.target as Node)) {
        setMenuOpen(false);
        controller.setInteracting(false);
      }
    };
    window.addEventListener("keydown", onKeyDown);
    document.addEventListener("pointerdown", onDocPointerDown);
    return () => {
      window.removeEventListener("keydown", onKeyDown);
      document.removeEventListener("pointerdown", onDocPointerDown);
    };
  }, [controller, expanded, menuOpen]);

  // Trigger subtle welcome greeting once per browser session + unlock audio on first user gesture
  React.useEffect(() => {
    const unlock = () => controller.unlockAudio();
    window.addEventListener("pointerdown", unlock, { once: true, passive: true });
    window.addEventListener("keydown", unlock, { once: true, passive: true });
    const timer = window.setTimeout(() => {
      controller.triggerGreetingOncePerSession();
    }, 600);
    return () => {
      window.clearTimeout(timer);
      window.removeEventListener("pointerdown", unlock);
      window.removeEventListener("keydown", unlock);
    };
  }, [controller]);

  // Responsive mascot stage size (smaller footprint on mobile w/ safe-area clearance)
  const isMobile = viewport.w < 640;
  const mascotSize = isMobile ? 96 : viewport.w < 1024 ? 128 : 150;
  const safeBottom = isMobile ? 148 : SAFE_BOTTOM;

  const clampToSafeBounds = React.useCallback(
    (x: number, y: number) => {
      const minX = SAFE_PAD_X;
      const maxX = Math.max(minX, viewport.w - mascotSize - SAFE_PAD_X);
      const minY = SAFE_TOP;
      const maxY = Math.max(minY, viewport.h - mascotSize - safeBottom);
      return {
        x: Math.max(minX, Math.min(maxX, x)),
        y: Math.max(minY, Math.min(maxY, y)),
      };
    },
    [viewport.w, viewport.h, mascotSize, safeBottom],
  );

  // Compute collision-aware floating position:
  // 1) Active drag position, 2) Contextual hovered article approach, 3) Context perch / autonomous wander / saved or preferred perch
  const floatingLayout = React.useMemo(() => {
    const minX = SAFE_PAD_X;
    const maxX = Math.max(minX, viewport.w - mascotSize - SAFE_PAD_X);
    const minY = SAFE_TOP;
    const maxY = Math.max(minY, viewport.h - mascotSize - safeBottom);
    const bounds = { minX, maxX, minY, maxY };

    const preferredAnchor = findAnchorById(behaviorCfg.preferredPerchId);
    const restX = savedRatio
      ? minX + savedRatio.rx * (maxX - minX)
      : preferredAnchor
        ? minX + preferredAnchor.rx * (maxX - minX)
        : maxX - 6;
    const restY = savedRatio
      ? minY + savedRatio.ry * (maxY - minY)
      : preferredAnchor
        ? minY + preferredAnchor.ry * (maxY - minY)
        : maxY - 6;

    if (dragPos) {
      const clamped = clampToSafeBounds(dragPos.x, dragPos.y);
      return {
        x: clamped.x,
        y: clamped.y,
        bubbleSide: clamped.x > viewport.w * 0.5 ? ("left" as const) : ("right" as const),
        orientX: 0,
        orientY: 0,
        peekOffsetX: 0,
      };
    }

    const art = snap.hoveredArticle;
    if (!art || expanded || viewport.w < 720) {
      let targetX = restX;
      let targetY = restY;
      let orientX = 0;
      let orientY = 0;
      let peekOffsetX = 0;

      // Autonomous idle wander or contextual perch (reduced roaming range on mobile)
      const intent = snap.movementIntent;
      const useAnchor =
        !expanded &&
        !menuOpen &&
        intent.anchor &&
        ((intent.mode === "idle_wander" && !savedRatio && !isMobile) ||
          intent.mode === "context_perch");
      if (useAnchor && intent.anchor) {
        targetX = minX + intent.anchor.rx * (maxX - minX);
        targetY = minY + intent.anchor.ry * (maxY - minY);
        if (intent.anchor.kind === "peek" && !isHovered && !isMobile) {
          peekOffsetX = intent.anchor.id === "peek_right" ? mascotSize * 0.34 : -mascotSize * 0.34;
        }
      }

      // Coordinated media spatial awareness: subtle recoil on loud media, gentle glance on normal playback
      if (!expanded && intent.rect && (intent.mode === "media_recoil" || intent.mode === "media_glance")) {
        const mediaCx = intent.rect.left + intent.rect.width * 0.5;
        const mediaCy = intent.rect.top + intent.rect.height * 0.5;
        const restCx = restX + mascotSize * 0.5;
        const restCy = restY + mascotSize * 0.5;
        const dx = mediaCx - restCx;
        const dy = mediaCy - restCy;

        if (intent.mode === "media_recoil") {
          const recoilX = dx >= 0 ? -38 : 38;
          const recoilY = dy >= 0 ? -24 : 20;
          targetX = restX + recoilX;
          targetY = restY + recoilY;
          orientX = Math.max(-0.55, Math.min(0.55, -dx / 340));
          orientY = 0.08;
        } else {
          orientX = Math.max(-0.65, Math.min(0.65, dx / 320));
          orientY = Math.max(-0.45, Math.min(0.45, -dy / 320));
        }
      }

      const avoided = resolveObstacleFreePosition(
        { x: targetX, y: targetY },
        mascotSize,
        bounds,
        obstacles,
      );
      return {
        x: avoided.x,
        y: avoided.y,
        bubbleSide: avoided.x > viewport.w * 0.5 ? ("left" as const) : ("right" as const),
        orientX,
        orientY,
        peekOffsetX,
      };
    }

    // Glide smoothly beside the hovered article card
    const roomRight = viewport.w - art.rect.right;
    const placeRight = roomRight >= mascotSize + 20;
    const rawX = placeRight ? art.rect.right + 10 : art.rect.left - mascotSize - 10;
    const rawY = art.rect.top + Math.min(20, Math.max(0, (art.rect.height - mascotSize) * 0.35));
    const clamped = clampToSafeBounds(rawX, rawY);

    const artCx = art.rect.left + art.rect.width * 0.5;
    const artCy = art.rect.top + art.rect.height * 0.5;
    const mascotCx = clamped.x + mascotSize * 0.5;
    const mascotCy = clamped.y + mascotSize * 0.5;
    const orientX = Math.max(-0.85, Math.min(0.85, (artCx - mascotCx) / 260));
    const orientY = Math.max(-0.6, Math.min(0.6, -(artCy - mascotCy) / 260));

    const bubbleSide: "left" | "right" =
      clamped.x + mascotSize + BUBBLE_W + 20 < viewport.w ? "right" : "left";

    return {
      x: clamped.x,
      y: clamped.y,
      bubbleSide,
      orientX,
      orientY,
      peekOffsetX: 0,
    };
  }, [
    snap.hoveredArticle,
    snap.movementIntent,
    viewport.w,
    viewport.h,
    mascotSize,
    safeBottom,
    expanded,
    menuOpen,
    savedRatio,
    behaviorCfg.preferredPerchId,
    dragPos,
    isHovered,
    isMobile,
    obstacles,
    clampToSafeBounds,
  ]);

  // Subtle direction-aware tilt while moving between perches (settles smoothly back to 0)
  React.useEffect(() => {
    if (reducedMotion || isDragging) {
      setTravelTiltDeg(0);
      prevPosRef.current = { x: floatingLayout.x, y: floatingLayout.y };
      return;
    }
    const prev = prevPosRef.current;
    prevPosRef.current = { x: floatingLayout.x, y: floatingLayout.y };
    if (!prev) return;
    const dx = floatingLayout.x - prev.x;
    if (Math.abs(dx) < 28) return;
    setTravelTiltDeg(Math.max(-8, Math.min(8, dx > 0 ? 6 : -6)));
    const t = window.setTimeout(() => setTravelTiltDeg(0), 620);
    return () => window.clearTimeout(t);
  }, [floatingLayout.x, floatingLayout.y, reducedMotion, isDragging]);

  // Orient Friday's contextual gaze toward hovered article or active media target via unified GazeResolver
  React.useEffect(() => {
    if (snap.hoveredArticle) {
      controller.setGazeTarget("article", floatingLayout.orientX, floatingLayout.orientY, { proximity: 0.9 });
      controller.clearGazeTarget("media");
    } else {
      controller.clearGazeTarget("article");
      if (snap.movementIntent.mode === "media_glance" || snap.movementIntent.mode === "media_recoil") {
        controller.setGazeTarget("media", floatingLayout.orientX, floatingLayout.orientY, { proximity: 0.75 });
      } else {
        controller.clearGazeTarget("media");
      }
    }
  }, [
    controller,
    snap.hoveredArticle,
    snap.movementIntent.mode,
    floatingLayout.orientX,
    floatingLayout.orientY,
  ]);

  // Viewport-wide passive cursor gaze tracking (zero React re-renders; eyes lead, head follows subtly)
  const layoutPosRef = React.useRef({
    x: floatingLayout.x,
    y: floatingLayout.y,
    size: mascotSize,
    vw: viewport.w,
    vh: viewport.h,
  });
  layoutPosRef.current = {
    x: floatingLayout.x,
    y: floatingLayout.y,
    size: mascotSize,
    vw: viewport.w,
    vh: viewport.h,
  };

  React.useEffect(() => {
    if (hidden || expanded || reducedMotion || isDragging) return;
    let raf = 0;
    let pending: { cx: number; cy: number } | null = null;

    const flush = () => {
      raf = 0;
      if (!pending) return;
      const { x, y, size, vw, vh } = layoutPosRef.current;
      const fx = x + size * 0.5;
      const fy = y + size * 0.48;
      controller.setCursorPosition(pending.cx, pending.cy, fx, fy, vw, vh);
      pending = null;
    };

    const onMove = (e: MouseEvent) => {
      pending = { cx: e.clientX, cy: e.clientY };
      if (!raf) raf = window.requestAnimationFrame(flush);
    };

    const onLeaveViewport = () => {
      pending = null;
      controller.clearCursorPosition();
    };

    window.addEventListener("mousemove", onMove, { passive: true });
    document.addEventListener("mouseleave", onLeaveViewport);
    window.addEventListener("blur", onLeaveViewport);
    return () => {
      window.removeEventListener("mousemove", onMove);
      document.removeEventListener("mouseleave", onLeaveViewport);
      window.removeEventListener("blur", onLeaveViewport);
      if (raf) window.cancelAnimationFrame(raf);
    };
  }, [controller, hidden, expanded, reducedMotion, isDragging]);

  // Smooth drag handlers on Friday's tight silhouette hitbox
  const handleHitPointerDown = (e: React.PointerEvent<HTMLDivElement>) => {
    if (e.button !== 0) return;
    e.currentTarget.setPointerCapture(e.pointerId);
    dragStateRef.current = {
      pointerId: e.pointerId,
      startClientX: e.clientX,
      startClientY: e.clientY,
      originX: floatingLayout.x,
      originY: floatingLayout.y,
      moved: false,
    };
  };

  const handleHitPointerMove = (e: React.PointerEvent<HTMLDivElement>) => {
    const st = dragStateRef.current;
    if (!st || st.pointerId !== e.pointerId) return;
    const dx = e.clientX - st.startClientX;
    const dy = e.clientY - st.startClientY;
    if (!st.moved && Math.hypot(dx, dy) >= DRAG_THRESHOLD_PX) {
      st.moved = true;
      setIsDragging(true);
      controller.clearHoveredArticle();
    }
    if (st.moved) {
      const next = clampToSafeBounds(st.originX + dx, st.originY + dy);
      setDragPos(next);
    }
  };

  const finishDrag = (e: React.PointerEvent<HTMLDivElement>) => {
    const st = dragStateRef.current;
    if (!st || st.pointerId !== e.pointerId) return;
    if (e.currentTarget.hasPointerCapture(e.pointerId)) {
      e.currentTarget.releasePointerCapture(e.pointerId);
    }
    dragStateRef.current = null;

    if (st.moved) {
      const finalPos = clampToSafeBounds(
        st.originX + (e.clientX - st.startClientX),
        st.originY + (e.clientY - st.startClientY),
      );
      const minX = SAFE_PAD_X;
      const maxX = Math.max(minX + 1, viewport.w - mascotSize - SAFE_PAD_X);
      const minY = SAFE_TOP;
      const maxY = Math.max(minY + 1, viewport.h - mascotSize - safeBottom);
      let rx = Math.max(0, Math.min(1, (finalPos.x - minX) / (maxX - minX)));
      let ry = Math.max(0, Math.min(1, (finalPos.y - minY) / (maxY - minY)));
      // Gentle magnetic snap to nearby resting perch zone when dropped close to an anchor
      const nearest = findNearestSafeAnchor(rx, ry);
      if (Math.hypot(nearest.rx - rx, nearest.ry - ry) < 0.14) {
        rx = nearest.rx;
        ry = nearest.ry;
      }
      const ratio: SavedFloatRatio = { rx, ry };
      setSavedRatio(ratio);
      writeSavedRatio(ratio);
      setDragPos(null);
      setIsDragging(false);
    } else {
      setIsDragging(false);
      setMenuOpen((prev) => {
        const next = !prev;
        controller.setInteracting(next);
        if (next) controller.clearHoveredArticle();
        return next;
      });
      controller.handleUserClick();
    }
  };

  const handleResetPosition = () => {
    setSavedRatio(null);
    setDragPos(null);
    writeSavedRatio(null);
    const next = controller.updateConfig({ preferredPerchId: null });
    setBehaviorCfg(next);
  };

  const handleToggleReactions = () => {
    const next = controller.updateConfig({ reactionsEnabled: !behaviorCfg.reactionsEnabled });
    setBehaviorCfg(next);
  };

  const handleVisibilityModeChange = (visibilityMode: MascotVisibilityMode) => {
    const next = controller.updateConfig({ visibilityMode });
    setBehaviorCfg(next);
    if (visibilityMode === "hidden") {
      setMenuOpen(false);
      setExpanded(false);
      controller.setInteracting(false);
      setHidden(true);
    } else {
      setHidden(false);
    }
  };

  const handleReducedMotionModeChange = (reducedMotionMode: ReducedMotionMode) => {
    const next = controller.updateConfig({ reducedMotionMode });
    setBehaviorCfg(next);
  };

  const handlePreferredPerchChange = (preferredPerchId: string | null) => {
    setSavedRatio(null);
    writeSavedRatio(null);
    const next = controller.updateConfig({ preferredPerchId });
    setBehaviorCfg(next);
  };

  const handleToggleAmbientProps = () => {
    const next = controller.updateConfig({ ambientPropsEnabled: !behaviorCfg.ambientPropsEnabled });
    setBehaviorCfg(next);
  };

  const handleIdleFrequencyChange = (val: number) => {
    const next = controller.updateConfig({ idleFrequency: val / 100 });
    setBehaviorCfg(next);
  };

  const handleMovementIntensityChange = (val: number) => {
    const next = controller.updateConfig({ movementIntensity: val / 100 });
    setBehaviorCfg(next);
  };

  const handleToggleFocus = () => {
    controller.setFocusMode(!snap.focusMode);
    setMenuOpen(false);
    controller.setInteracting(false);
  };

  const handleLoudThresholdChange = (val: number) => {
    const next = controller.updateConfig({ loudVolumeThreshold: val });
    setBehaviorCfg(next);
  };

  const handleToggleMediaReactions = () => {
    const next = controller.updateConfig({ mediaReactionsEnabled: !behaviorCfg.mediaReactionsEnabled });
    setBehaviorCfg(next);
  };

  const handleToggleSound = () => {
    controller.unlockAudio();
    const next = controller.updateConfig({ soundEnabled: !behaviorCfg.soundEnabled });
    setBehaviorCfg(next);
  };

  const handleSoundVolumeChange = (val: number) => {
    controller.unlockAudio();
    const next = controller.updateConfig({ soundVolume: val / 100 });
    setBehaviorCfg(next);
  };

  const handleToggleVfx = () => {
    const next = controller.updateConfig({ vfxEnabled: !behaviorCfg.vfxEnabled });
    setBehaviorCfg(next);
  };

  const handleSelectSkin = (skin: FridaySkinId) => {
    const next = controller.updateConfig({ skin });
    setBehaviorCfg(next);
  };

  const handleCycleSkin = () => {
    handleSelectSkin(behaviorCfg.skin === "memphis" ? "classic" : "memphis");
  };

  const activeSkin = getFridaySkinSpec(behaviorCfg.skin);
  const shadowVariant = activeSkin.id === "memphis" ? "memphis" : "soft";

  const isContextuallyActive =
    expanded ||
    menuOpen ||
    Boolean(snap.hoveredArticle) ||
    snap.focusMode ||
    snap.companionPhase === "thinking" ||
    snap.companionPhase === "alert" ||
    snap.companionPhase === "celebrating" ||
    snap.companionPhase === "greeting";

  if (hidden || (behaviorCfg.visibilityMode === "contextual" && !isContextuallyActive)) {
    return (
      <button
        type="button"
        onClick={() => {
          setHidden(false);
          if (behaviorCfg.visibilityMode === "hidden") {
            const next = controller.updateConfig({ visibilityMode: "always" });
            setBehaviorCfg(next);
          }
          setMenuOpen(true);
          controller.setInteracting(true);
        }}
        title="Summon Friday companion"
        aria-label="Summon Friday companion"
        className={cn(
          "fixed right-3 bottom-36 z-30 inline-flex items-center gap-1.5 rounded-full border-2 border-[var(--memphis-ink-border)] bg-[var(--surface-1)] px-3 py-1.5 font-display text-xs font-semibold text-[var(--text-primary)] shadow-[3px_3px_0_var(--memphis-shadow)] transition-transform hover:-translate-y-0.5 sm:right-5 sm:bottom-24",
          className,
        )}
      >
        <Sparkles className="size-3.5 text-[#F04432]" />
        <span>Friday</span>
      </button>
    );
  }

  const exprList: ExpressionId[] = ALL_EXPRESSION_IDS.filter(
    (id) => EXPRESSION_LIBRARY[id].category === activeCat,
  );
  const activeArticle = snap.hoveredArticle;

  // Compute safe vertical offset for the independent speech bubble so it never clips offscreen
  const bubbleTopOffset =
    floatingLayout.y + 210 > viewport.h - 24
      ? Math.max(-140, viewport.h - 24 - (floatingLayout.y + 210))
      : 4;

  return (
    <>
      {/* True Floating Boxless Robotic Companion Overlay */}
      {!expanded && (
        <div
          ref={dockRef}
          data-testid="friday-living-mascot"
          data-phase={snap.companionPhase}
          style={{
            width: mascotSize,
            height: mascotSize,
            transform: `translate3d(${Math.round(floatingLayout.x + floatingLayout.peekOffsetX)}px, ${Math.round(floatingLayout.y)}px, 0) rotate(${travelTiltDeg}deg)`,
            transition:
              isDragging || reducedMotion
                ? "none"
                : snap.movementIntent.mode === "idle_wander"
                  ? "transform 1100ms cubic-bezier(0.22, 1, 0.36, 1)"
                  : "transform 520ms cubic-bezier(0.22, 1, 0.36, 1)",
          }}
          className={cn(
            "pointer-events-none fixed top-0 left-0 z-30 isolate select-none",
            className,
          )}
        >
          {/* Compact Memphis Interactive Mini-Menu (click to open, Escape/outside to close) */}
          {menuOpen && !isDragging && (
            <div
              role="menu"
              aria-label="Friday companion quick menu"
              data-testid="friday-mascot-menu"
              style={{
                width: isMobile ? 228 : 244,
                bottom: isMobile ? mascotSize + 6 : 8,
                ...(isMobile
                  ? { right: 0 }
                  : floatingLayout.bubbleSide === "left"
                    ? { right: mascotSize + 8 }
                    : { left: mascotSize + 8 }),
              }}
              className="pointer-events-auto absolute z-50 overflow-hidden rounded-2xl border-2 border-[var(--memphis-ink-border)] bg-[var(--surface-1)] text-[var(--text-primary)] shadow-[5px_5px_0_var(--memphis-shadow)]"
            >
              <div className="flex h-1.5 w-full" aria-hidden="true">
                <div className="flex-1 bg-[#F04432]" />
                <div className="flex-1 bg-[#FFD400]" />
                <div className="flex-1 bg-[#16A995]" />
                <div className="flex-1 bg-[#315BEA]" />
              </div>
              <div className="flex items-center justify-between border-b border-[var(--border-subtle)] px-3 py-2">
                <div className="min-w-0">
                  <div className="flex items-center gap-1.5">
                    <span className="font-display text-xs font-bold">Friday</span>
                    <span className="rounded border border-[var(--memphis-ink-border)] bg-[var(--memphis-mustard)] px-1.5 py-0.5 font-mono text-[9px] font-bold uppercase tracking-wider text-[#171717]">
                      {snap.companionPhase}
                    </span>
                  </div>
                  <p className="mt-0.5 truncate font-mono text-[10px] text-[var(--text-muted)]">
                    {snap.lastReactionNote}
                  </p>
                </div>
                <button
                  type="button"
                  onClick={() => {
                    setMenuOpen(false);
                    controller.setInteracting(false);
                  }}
                  aria-label="Close companion menu"
                  className="rounded-md p-1 text-[var(--text-muted)] hover:bg-[var(--surface-2)] hover:text-[var(--text-primary)]"
                >
                  <X className="size-3.5" />
                </button>
              </div>
              <div className="grid grid-cols-1 gap-0.5 p-1.5 text-xs">
                <button
                  type="button"
                  role="menuitem"
                  onClick={() => {
                    setMenuOpen(false);
                    controller.setInteracting(false);
                    onFocusChat?.();
                  }}
                  className="flex items-center gap-2 rounded-lg px-2.5 py-2 text-left font-medium hover:bg-[var(--surface-2)]"
                >
                  <MessageSquare className="size-3.5 text-[#315BEA]" />
                  <span>Chat with Friday</span>
                </button>
                <button
                  type="button"
                  role="menuitem"
                  onClick={() => {
                    setMenuOpen(false);
                    controller.setInteracting(false);
                    onNavigateSurface?.("situation");
                  }}
                  className="flex items-center gap-2 rounded-lg px-2.5 py-2 text-left font-medium hover:bg-[var(--surface-2)]"
                >
                  <Home className="size-3.5 text-[#16A995]" />
                  <span>Open Today</span>
                </button>
                <button
                  type="button"
                  role="menuitem"
                  onClick={() => {
                    setMenuOpen(false);
                    controller.setInteracting(false);
                    onNavigateSurface?.("reminders");
                  }}
                  className="flex items-center gap-2 rounded-lg px-2.5 py-2 text-left font-medium hover:bg-[var(--surface-2)]"
                >
                  <Calendar className="size-3.5 text-[#F04432]" />
                  <span>View Reminders</span>
                </button>
                <button
                  type="button"
                  role="menuitem"
                  onClick={handleToggleFocus}
                  className="flex items-center gap-2 rounded-lg px-2.5 py-2 text-left font-medium hover:bg-[var(--surface-2)]"
                >
                  <Target className="size-3.5 text-[#B58900] dark:text-[#FFD400]" />
                  <span>{snap.focusMode ? "End Focus Session" : "Start Focus Session"}</span>
                </button>
                <div className="my-1 border-t border-[var(--border-subtle)]" />
                <button
                  type="button"
                  role="menuitem"
                  onClick={handleToggleReactions}
                  className="flex items-center justify-between rounded-lg px-2.5 py-1.5 text-left hover:bg-[var(--surface-2)]"
                >
                  <span className="flex items-center gap-2">
                    {behaviorCfg.reactionsEnabled ? <Bell className="size-3.5" /> : <BellOff className="size-3.5 text-[#F04432]" />}
                    <span>Quiet Mode</span>
                  </span>
                  <span className="font-mono text-[10px] text-[var(--text-muted)]">
                    {behaviorCfg.reactionsEnabled ? "Off" : "On"}
                  </span>
                </button>
                <button
                  type="button"
                  role="menuitem"
                  onClick={() => {
                    setMenuOpen(false);
                    controller.setInteracting(false);
                    setExpanded(true);
                  }}
                  className="flex items-center gap-2 rounded-lg px-2.5 py-1.5 text-left hover:bg-[var(--surface-2)]"
                >
                  <SlidersHorizontal className="size-3.5" />
                  <span>Behavior &amp; Studio</span>
                </button>
                {(savedRatio || behaviorCfg.preferredPerchId) && (
                  <button
                    type="button"
                    role="menuitem"
                    onClick={() => {
                      handleResetPosition();
                      setMenuOpen(false);
                      controller.setInteracting(false);
                    }}
                    className="flex items-center gap-2 rounded-lg px-2.5 py-1.5 text-left hover:bg-[var(--surface-2)]"
                  >
                    <RotateCcw className="size-3.5" />
                    <span>Reset Position</span>
                  </button>
                )}
                <button
                  type="button"
                  role="menuitem"
                  onClick={() => handleVisibilityModeChange("hidden")}
                  className="flex items-center gap-2 rounded-lg px-2.5 py-1.5 text-left text-[var(--text-muted)] hover:bg-[var(--surface-2)] hover:text-[var(--text-primary)]"
                >
                  <X className="size-3.5" />
                  <span>Hide Mascot</span>
                </button>
              </div>
            </div>
          )}

          {/* Independently positioned Floating Contextual Article Speech Bubble (only shown when relevant) */}
          {activeArticle && !isDragging && !menuOpen && (
            <div
              onMouseEnter={() =>
                controller.dispatchEvent({ type: "article.hover_enter", article: activeArticle })
              }
              onMouseLeave={() =>
                controller.dispatchEvent({ type: "article.hover_leave", articleId: activeArticle.id })
              }
              style={{
                width: BUBBLE_W,
                top: bubbleTopOffset,
                [floatingLayout.bubbleSide === "left" ? "right" : "left"]: mascotSize + 6,
              }}
              className="pointer-events-auto absolute z-40 rounded-2xl border-2 border-[var(--memphis-ink-border)] bg-[var(--surface-1)] p-3.5 shadow-[4px_4px_0_var(--memphis-shadow)]"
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
                  className="rounded p-0.5 text-[var(--text-muted)] hover:bg-[var(--surface-2)] hover:text-[var(--text-primary)]"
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

              <div className="mt-2.5 flex items-center justify-between gap-2 border-t border-[var(--border-subtle)] pt-2">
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

          {/* Lightweight Memphis Ambient Geometric Props */}
          <FridayAmbientProps
            phase={snap.companionPhase}
            enabled={behaviorCfg.ambientPropsEnabled && behaviorCfg.reactionsEnabled}
            reducedMotion={reducedMotion}
          />

          {/* Transparent Behind-Character VFX Layer (shock bursts, pulse rings) */}
          <FridayVfxOverlay cues={snap.activeVfx} layer="behind" reducedMotion={reducedMotion} />

          {/* Pure Transparent 3D WebGL Canvas — Zero Box, Zero Border, Zero Background */}
          <FridayCharacterCanvas
            controller={controller}
            glbUrl={activeSkin.glbUrl}
            fallbackUrl={activeSkin.fallbackUrl}
            paused={expanded}
            passThrough
            silhouetteShadow
            shadowVariant={shadowVariant}
            className="relative z-10 h-full w-full"
          />

          {/* Transparent Front-Character VFX Layer (Zzz, sparkles, irritation, thought dots) */}
          <FridayVfxOverlay cues={snap.activeVfx} layer="front" reducedMotion={reducedMotion} />

          {/* Tight Elliptical Silhouette Hitbox — Corners Stay 100% Click-Through */}
          <div
            role="button"
            tabIndex={0}
            aria-expanded={menuOpen}
            aria-haspopup="menu"
            aria-label="Friday floating companion — click for quick menu, drag to move, double-click to reset position"
            onPointerEnter={() => setIsHovered(true)}
            onPointerLeave={() => setIsHovered(false)}
            onPointerDown={handleHitPointerDown}
            onPointerMove={handleHitPointerMove}
            onPointerUp={finishDrag}
            onPointerCancel={finishDrag}
            onDoubleClick={handleResetPosition}
            onKeyDown={(e) => {
              if (e.key === "Enter" || e.key === " ") {
                e.preventDefault();
                setMenuOpen((prev) => {
                  const next = !prev;
                  controller.setInteracting(next);
                  return next;
                });
                controller.handleUserClick();
              }
            }}
            style={{
              width: "66%",
              height: "58%",
              left: "17%",
              top: "21%",
              touchAction: "none",
            }}
            className={cn(
              "pointer-events-auto absolute rounded-full focus:outline-none focus-visible:ring-2 focus-visible:ring-[var(--accent-signal)]/60",
              isDragging ? "cursor-grabbing" : "cursor-grab",
            )}
          />

          {/* Whisper-Quiet Hover-Only Micro Controls (Desktop convenience; mobile uses tap menu) */}
          <div
            onPointerEnter={() => setIsHovered(true)}
            onPointerLeave={() => setIsHovered(false)}
            className={cn(
              "absolute -top-1 right-2 z-40 hidden items-center gap-1 transition-opacity duration-200 sm:flex",
              isHovered && !isDragging && !menuOpen
                ? "pointer-events-auto opacity-100"
                : "pointer-events-none opacity-0",
            )}
          >
            {savedRatio && (
              <button
                type="button"
                onClick={handleResetPosition}
                title="Return Friday to default position"
                aria-label="Reset Friday position"
                className="inline-flex size-6 items-center justify-center rounded-full border border-[var(--memphis-ink-border)] bg-[var(--surface-1)] text-[var(--text-primary)] shadow-[2px_2px_0_var(--memphis-shadow)] transition-transform hover:-translate-y-0.5"
              >
                <RotateCcw className="size-3" />
              </button>
            )}
            <button
              type="button"
              onClick={handleToggleSound}
              title={behaviorCfg.soundEnabled ? "Mute Friday SFX" : "Unmute Friday SFX"}
              aria-label={behaviorCfg.soundEnabled ? "Mute Friday SFX" : "Unmute Friday SFX"}
              className={cn(
                "inline-flex size-6 items-center justify-center rounded-full border border-[var(--memphis-ink-border)] bg-[var(--surface-1)] shadow-[2px_2px_0_var(--memphis-shadow)] transition-transform hover:-translate-y-0.5",
                behaviorCfg.soundEnabled ? "text-[var(--text-primary)]" : "text-[var(--text-muted)]",
              )}
            >
              {behaviorCfg.soundEnabled ? <Volume2 className="size-3" /> : <VolumeX className="size-3" />}
            </button>
            <button
              type="button"
              onClick={handleToggleReactions}
              title={behaviorCfg.reactionsEnabled ? "Pause autonomous reactions (quiet mode)" : "Resume autonomous reactions"}
              aria-label={behaviorCfg.reactionsEnabled ? "Pause autonomous reactions" : "Resume autonomous reactions"}
              className={cn(
                "inline-flex size-6 items-center justify-center rounded-full border border-[var(--memphis-ink-border)] bg-[var(--surface-1)] shadow-[2px_2px_0_var(--memphis-shadow)] transition-transform hover:-translate-y-0.5",
                behaviorCfg.reactionsEnabled ? "text-[var(--text-primary)]" : "text-[#F04432]",
              )}
            >
              {behaviorCfg.reactionsEnabled ? <Bell className="size-3" /> : <BellOff className="size-3" />}
            </button>
            <button
              type="button"
              onClick={handleCycleSkin}
              title={`Skin: ${activeSkin.label} (click to switch)`}
              aria-label={`Switch Friday skin from ${activeSkin.label}`}
              className="inline-flex size-6 items-center justify-center rounded-full border border-[var(--memphis-ink-border)] bg-[var(--surface-1)] text-[var(--text-primary)] shadow-[2px_2px_0_var(--memphis-shadow)] transition-transform hover:-translate-y-0.5"
            >
              <Palette className="size-3" />
            </button>
            <button
              type="button"
              onClick={() => {
                controller.clearHoveredArticle();
                setExpanded(true);
              }}
              title="Open Friday expression studio (Alt+Shift+F)"
              aria-label="Open Friday expression studio"
              className="inline-flex size-6 items-center justify-center rounded-full border border-[var(--memphis-ink-border)] bg-[var(--surface-1)] text-[var(--text-primary)] shadow-[2px_2px_0_var(--memphis-shadow)] transition-transform hover:-translate-y-0.5"
            >
              <SlidersHorizontal className="size-3" />
            </button>
            <button
              type="button"
              onClick={() => handleVisibilityModeChange("hidden")}
              title="Hide Friday companion"
              aria-label="Hide Friday companion"
              className="inline-flex size-6 items-center justify-center rounded-full border border-[var(--memphis-ink-border)] bg-[var(--surface-1)] text-[var(--text-primary)] shadow-[2px_2px_0_var(--memphis-shadow)] transition-transform hover:-translate-y-0.5"
            >
              <X className="size-3" />
            </button>
          </div>
        </div>
      )}

      {/* Optional On-Demand Expression Studio (only when explicitly opened) */}
      {expanded && (
        <div
          role="dialog"
          aria-modal="true"
          aria-label="Friday Character Studio"
          className="fixed inset-0 z-50 flex items-center justify-center bg-[var(--overlay-backdrop)] p-4 backdrop-blur-sm"
        >
          <div className="flex max-h-[88vh] w-full max-w-4xl flex-col overflow-hidden rounded-2xl border border-[var(--border-default)] bg-[var(--bg-elevated)] shadow-2xl lg:flex-row">
            {/* Left 3D Stage */}
            <div
              className={cn(
                "relative flex min-h-[300px] flex-1 flex-col items-center justify-center p-6",
                activeSkin.id === "memphis"
                  ? "bg-[radial-gradient(circle_at_50%_35%,rgba(255,212,0,0.12),transparent_68%)]"
                  : "bg-[radial-gradient(circle_at_50%_35%,rgba(59,130,246,0.16),transparent_68%)]",
              )}
            >
              <div className="absolute top-4 left-4 flex items-center gap-2">
                <h2 className="font-editorial text-2xl text-[var(--text-primary)]">Friday Mk-II</h2>
                <Badge variant="accent" className="font-mono text-[10px] uppercase">
                  {snap.state}
                </Badge>
                <Badge variant={activeSkin.id === "memphis" ? "warning" : "neutral"} className="font-mono text-[10px]">
                  {activeSkin.label}
                </Badge>
              </div>
              <button
                type="button"
                onClick={() => setExpanded(false)}
                aria-label="Close Friday studio"
                className="absolute top-4 right-4 inline-flex size-8 items-center justify-center rounded-lg border border-[var(--border-default)] bg-[var(--bg-base)] text-[var(--text-secondary)] hover:text-[var(--text-primary)]"
              >
                <Minimize2 className="size-4" />
              </button>

              <div className="relative h-[320px] w-[320px] sm:h-[360px] sm:w-[360px]">
                <FridayVfxOverlay cues={snap.activeVfx} layer="behind" reducedMotion={reducedMotion} />
                <FridayCharacterCanvas
                  controller={controller}
                  glbUrl={activeSkin.glbUrl}
                  fallbackUrl={activeSkin.fallbackUrl}
                  shadowVariant={shadowVariant}
                  className="relative z-10 h-full w-full"
                />
                <FridayVfxOverlay cues={snap.activeVfx} layer="front" reducedMotion={reducedMotion} />
              </div>

              <p className="mt-2 font-mono text-xs text-[var(--text-secondary)]">
                Expression:{" "}
                <span className="text-[var(--accent-soft)]">
                  {EXPRESSION_LIBRARY[snap.expression]?.label}
                </span>{" "}
                · Gesture: <span className="text-[var(--text-primary)]">{snap.clip}</span>
              </p>
              <p className="mt-1 text-[11px] text-[var(--text-muted)]">
                Move cursor to guide optical gaze · Click Friday for personality reactions
              </p>
            </div>

            {/* Right Expression & Gesture Controls (scrollable as one unified pane) */}
            <div className="flex w-full flex-col overflow-y-auto border-t border-[var(--border-subtle)] bg-[var(--bg-base)] lg:w-[360px] lg:border-t-0 lg:border-l">
              <div className="sticky top-0 z-10 border-b border-[var(--border-subtle)] bg-[var(--bg-base)] p-3.5">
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
                          : "text-[var(--text-secondary)] hover:bg-[var(--surface-2)] hover:text-[var(--text-primary)]",
                      )}
                    >
                      {cat.label}
                    </button>
                  ))}
                </div>
              </div>

              <ScrollArea className="max-h-[240px] shrink-0">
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
                            : "border-[var(--border-subtle)] bg-[var(--surface-1)] text-[var(--text-secondary)] hover:border-[var(--border-strong)] hover:text-[var(--text-primary)]",
                        )}
                      >
                        {EXPRESSION_LIBRARY[id].label}
                      </button>
                    );
                  })}
                </div>
              </ScrollArea>

              <div className="border-t border-[var(--border-subtle)] p-3.5 space-y-3">
                <div>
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
                            : "border-[var(--border-subtle)] bg-[var(--surface-1)] text-[var(--text-secondary)] hover:text-[var(--text-primary)]",
                        )}
                      >
                        {clip}
                      </button>
                    ))}
                  </div>
                </div>

                <div className="border-t border-[var(--border-subtle)] pt-3 space-y-2">
                  <p className="font-mono text-[10px] uppercase tracking-wider text-[var(--text-muted)]">
                    Mascot Skin
                  </p>
                  <div className="grid grid-cols-2 gap-1.5">
                    {FRIDAY_SKIN_ORDER.map((skinId) => {
                      const spec = FRIDAY_SKINS[skinId];
                      const selected = activeSkin.id === skinId;
                      return (
                        <button
                          key={skinId}
                          type="button"
                          onClick={() => handleSelectSkin(skinId)}
                          aria-pressed={selected}
                          className={cn(
                            "rounded-lg border px-2.5 py-2 text-left transition-colors",
                            selected
                              ? "border-[var(--accent-signal)]/70 bg-[var(--accent-muted)] text-[var(--text-primary)]"
                              : "border-[var(--border-subtle)] bg-[var(--surface-1)] text-[var(--text-secondary)] hover:border-[var(--border-strong)] hover:text-[var(--text-primary)]",
                          )}
                        >
                          <div className="flex items-center justify-between gap-1.5">
                            <span className="text-xs font-medium leading-none">{spec.label}</span>
                            <span className="flex items-center -space-x-1" aria-hidden="true">
                              {spec.swatches.map((hex) => (
                                <span
                                  key={hex}
                                  className="size-2.5 rounded-full border border-black/40"
                                  style={{ backgroundColor: hex }}
                                />
                              ))}
                            </span>
                          </div>
                          <p className="mt-1 line-clamp-1 text-[10px] text-[var(--text-muted)]">
                            {spec.subtitle}
                          </p>
                        </button>
                      );
                    })}
                  </div>
                </div>

                <div className="border-t border-[var(--border-subtle)] pt-3 space-y-2">
                  <p className="font-mono text-[10px] uppercase tracking-wider text-[var(--text-muted)]">
                    Autonomous Behavior
                  </p>
                  <div className="flex items-center justify-between gap-2 text-xs text-[var(--text-secondary)]">
                    <span>Idle &amp; contextual reactions</span>
                    <button
                      type="button"
                      onClick={handleToggleReactions}
                      className={cn(
                        "rounded-md border px-2 py-0.5 text-[11px] font-medium transition-colors",
                        behaviorCfg.reactionsEnabled
                          ? "border-[var(--accent-signal)]/50 bg-[var(--accent-muted)] text-[var(--accent-soft)]"
                          : "border-[var(--border-subtle)] bg-[var(--surface-1)] text-[var(--text-muted)]",
                      )}
                    >
                      {behaviorCfg.reactionsEnabled ? "Active" : "Quiet"}
                    </button>
                  </div>
                  <div className="flex items-center justify-between gap-2 text-xs text-[var(--text-secondary)]">
                    <span>YouTube / media reactions</span>
                    <button
                      type="button"
                      onClick={handleToggleMediaReactions}
                      className={cn(
                        "rounded-md border px-2 py-0.5 text-[11px] font-medium transition-colors",
                        behaviorCfg.mediaReactionsEnabled
                          ? "border-[var(--accent-signal)]/50 bg-[var(--accent-muted)] text-[var(--accent-soft)]"
                          : "border-[var(--border-subtle)] bg-[var(--surface-1)] text-[var(--text-muted)]",
                      )}
                    >
                      {behaviorCfg.mediaReactionsEnabled ? "On" : "Off"}
                    </button>
                  </div>
                  <div className="flex items-center justify-between gap-2 text-xs text-[var(--text-secondary)]">
                    <span>Visual effects (VFX)</span>
                    <button
                      type="button"
                      onClick={handleToggleVfx}
                      className={cn(
                        "rounded-md border px-2 py-0.5 text-[11px] font-medium transition-colors",
                        behaviorCfg.vfxEnabled
                          ? "border-[var(--accent-signal)]/50 bg-[var(--accent-muted)] text-[var(--accent-soft)]"
                          : "border-[var(--border-subtle)] bg-[var(--surface-1)] text-[var(--text-muted)]",
                      )}
                    >
                      {behaviorCfg.vfxEnabled ? "On" : "Off"}
                    </button>
                  </div>
                  <div className="flex items-center justify-between gap-2 text-xs text-[var(--text-secondary)]">
                    <span>Ambient geometric props</span>
                    <button
                      type="button"
                      onClick={handleToggleAmbientProps}
                      className={cn(
                        "rounded-md border px-2 py-0.5 text-[11px] font-medium transition-colors",
                        behaviorCfg.ambientPropsEnabled
                          ? "border-[var(--accent-signal)]/50 bg-[var(--accent-muted)] text-[var(--accent-soft)]"
                          : "border-[var(--border-subtle)] bg-[var(--surface-1)] text-[var(--text-muted)]",
                      )}
                    >
                      {behaviorCfg.ambientPropsEnabled ? "On" : "Off"}
                    </button>
                  </div>
                  <div className="flex items-center justify-between gap-2 text-xs text-[var(--text-secondary)]">
                    <span>Visibility</span>
                    <div className="flex gap-1">
                      {(["always", "contextual", "hidden"] as const).map((mode) => (
                        <button
                          key={mode}
                          type="button"
                          onClick={() => handleVisibilityModeChange(mode)}
                          aria-pressed={behaviorCfg.visibilityMode === mode}
                          className={cn(
                            "rounded-md border px-1.5 py-0.5 text-[10.5px] font-medium capitalize transition-colors",
                            behaviorCfg.visibilityMode === mode
                              ? "border-[var(--accent-signal)]/50 bg-[var(--accent-muted)] text-[var(--accent-soft)]"
                              : "border-[var(--border-subtle)] bg-[var(--surface-1)] text-[var(--text-muted)]",
                          )}
                        >
                          {mode === "hidden" ? "Off" : mode}
                        </button>
                      ))}
                    </div>
                  </div>
                  <div className="flex items-center justify-between gap-2 text-xs text-[var(--text-secondary)]">
                    <span>Reduced motion</span>
                    <div className="flex gap-1">
                      {(["system", "on", "off"] as const).map((mode) => (
                        <button
                          key={mode}
                          type="button"
                          onClick={() => handleReducedMotionModeChange(mode)}
                          aria-pressed={behaviorCfg.reducedMotionMode === mode}
                          className={cn(
                            "rounded-md border px-1.5 py-0.5 text-[10.5px] font-medium capitalize transition-colors",
                            behaviorCfg.reducedMotionMode === mode
                              ? "border-[var(--accent-signal)]/50 bg-[var(--accent-muted)] text-[var(--accent-soft)]"
                              : "border-[var(--border-subtle)] bg-[var(--surface-1)] text-[var(--text-muted)]",
                          )}
                        >
                          {mode}
                        </button>
                      ))}
                    </div>
                  </div>
                  <label className="block space-y-1 text-[11px] text-[var(--text-muted)]">
                    <div className="flex items-center justify-between">
                      <span>Movement intensity</span>
                      <span className="font-mono text-[var(--text-primary)]">{Math.round(behaviorCfg.movementIntensity * 100)}%</span>
                    </div>
                    <input
                      type="range"
                      min={0}
                      max={100}
                      step={5}
                      value={Math.round(behaviorCfg.movementIntensity * 100)}
                      onChange={(e) => handleMovementIntensityChange(Number(e.target.value))}
                      className="w-full accent-[var(--accent-signal)]"
                    />
                  </label>
                  <label className="block space-y-1 text-[11px] text-[var(--text-muted)]">
                    <div className="flex items-center justify-between">
                      <span>Idle animation frequency</span>
                      <span className="font-mono text-[var(--text-primary)]">{Math.round(behaviorCfg.idleFrequency * 100)}%</span>
                    </div>
                    <input
                      type="range"
                      min={10}
                      max={100}
                      step={5}
                      value={Math.round(behaviorCfg.idleFrequency * 100)}
                      onChange={(e) => handleIdleFrequencyChange(Number(e.target.value))}
                      className="w-full accent-[var(--accent-signal)]"
                    />
                  </label>
                  <label className="block space-y-1 text-[11px] text-[var(--text-muted)]">
                    <span>Preferred resting perch</span>
                    <select
                      value={behaviorCfg.preferredPerchId ?? ""}
                      onChange={(e) => handlePreferredPerchChange(e.target.value || null)}
                      className="w-full rounded-md border border-[var(--border-subtle)] bg-[var(--surface-1)] px-2 py-1 text-[11px] text-[var(--text-primary)]"
                    >
                      <option value="">Auto (roam safely)</option>
                      {SAFE_WANDER_ANCHORS.map((a) => (
                        <option key={a.id} value={a.id}>
                          {a.label ?? a.id} ({a.kind ?? "perch"})
                        </option>
                      ))}
                    </select>
                  </label>
                  <div className="flex items-center justify-between gap-2 text-xs text-[var(--text-secondary)]">
                    <span>Sound effects (SFX)</span>
                    <button
                      type="button"
                      onClick={handleToggleSound}
                      className={cn(
                        "rounded-md border px-2 py-0.5 text-[11px] font-medium transition-colors",
                        behaviorCfg.soundEnabled
                          ? "border-[var(--accent-signal)]/50 bg-[var(--accent-muted)] text-[var(--accent-soft)]"
                          : "border-[var(--border-subtle)] bg-[var(--surface-1)] text-[var(--text-muted)]",
                      )}
                    >
                      {behaviorCfg.soundEnabled ? "On" : "Muted"}
                    </button>
                  </div>
                  {behaviorCfg.soundEnabled && (
                    <label className="block space-y-1 text-[11px] text-[var(--text-muted)]">
                      <div className="flex items-center justify-between">
                        <span>SFX volume</span>
                        <span className="font-mono text-[var(--text-primary)]">{Math.round(behaviorCfg.soundVolume * 100)}%</span>
                      </div>
                      <input
                        type="range"
                        min={5}
                        max={100}
                        step={5}
                        value={Math.round(behaviorCfg.soundVolume * 100)}
                        onChange={(e) => handleSoundVolumeChange(Number(e.target.value))}
                        className="w-full accent-[var(--accent-signal)]"
                      />
                    </label>
                  )}
                  <label className="block space-y-1 text-[11px] text-[var(--text-muted)]">
                    <div className="flex items-center justify-between">
                      <span>Loud player volume trigger</span>
                      <span className="font-mono text-[var(--text-primary)]">{behaviorCfg.loudVolumeThreshold}%</span>
                    </div>
                    <input
                      type="range"
                      min={50}
                      max={100}
                      step={2}
                      value={behaviorCfg.loudVolumeThreshold}
                      onChange={(e) => handleLoudThresholdChange(Number(e.target.value))}
                      className="w-full accent-[var(--accent-signal)]"
                    />
                  </label>

                  {import.meta.env.DEV && (
                    <div className="border-t border-[var(--border-subtle)] pt-2.5 space-y-2">
                      <p className="font-mono text-[10px] uppercase tracking-wider text-amber-300/90">
                        Dev Event Simulator ({snap.currentModule} · gaze:{snap.activeGazeKind})
                      </p>
                      <div className="flex flex-wrap gap-1">
                        {[
                          {
                            label: "YT Play",
                            run: () =>
                              controller.dispatchEvent({
                                type: "media.state_changed",
                                media: { mediaId: "sim-1", platform: "youtube", sourceModule: "deck", title: "Dev Tutorial", state: "playing", volume: 50, muted: false },
                              }),
                          },
                          {
                            label: "Vol 96%",
                            run: () =>
                              controller.dispatchEvent({
                                type: "media.state_changed",
                                media: { mediaId: "sim-1", platform: "youtube", sourceModule: "deck", title: "Dev Tutorial", state: "playing", volume: 96, previousVolume: 50, muted: false },
                              }),
                          },
                          {
                            label: "Vol 35%",
                            run: () =>
                              controller.dispatchEvent({
                                type: "media.state_changed",
                                media: { mediaId: "sim-1", platform: "youtube", sourceModule: "deck", title: "Dev Tutorial", state: "playing", volume: 35, previousVolume: 96, muted: false },
                              }),
                          },
                          {
                            label: "Mute",
                            run: () =>
                              controller.dispatchEvent({
                                type: "media.state_changed",
                                media: { mediaId: "sim-1", platform: "youtube", sourceModule: "deck", state: "playing", volume: 50, muted: true },
                              }),
                          },
                          {
                            label: "Pause",
                            run: () =>
                              controller.dispatchEvent({
                                type: "media.state_changed",
                                media: { mediaId: "sim-1", platform: "youtube", sourceModule: "deck", state: "paused", volume: 50, muted: false },
                              }),
                          },
                          {
                            label: "Seek",
                            run: () =>
                              controller.dispatchEvent({
                                type: "media.state_changed",
                                media: { mediaId: "sim-1", platform: "youtube", sourceModule: "deck", state: "seeking", volume: 50, muted: false },
                              }),
                          },
                          {
                            label: "Doc Open",
                            run: () =>
                              controller.dispatchEvent({
                                type: "module.event",
                                sourceModule: "drive",
                                action: "document_opened",
                                label: "Architecture.pdf",
                              }),
                          },
                          {
                            label: "Task Done",
                            run: () =>
                              controller.dispatchEvent({
                                type: "module.event",
                                sourceModule: "situation",
                                action: "task_completed",
                                label: "Deploy complete",
                              }),
                          },
                          {
                            label: "Alert",
                            run: () =>
                              controller.dispatchEvent({
                                type: "module.event",
                                sourceModule: "control",
                                action: "notification_received",
                                priority: "important",
                                label: "Worker alert",
                              }),
                          },
                          {
                            label: "Wander",
                            run: () => controller.triggerAutonomousWander(),
                          },
                          {
                            label: "Sleep+ZZZ",
                            run: () => {
                              controller.transition("sleepy", { expression: "sleepy", force: true, note: "Dozing off" });
                              controller.triggerSequenceById("sleepy_nod_off");
                            },
                          },
                          {
                            label: "Wake Up",
                            run: () => controller.dispatchEvent({ type: "user.activity", source: "sim" }),
                          },
                          {
                            label: "Graph Node",
                            run: () =>
                              controller.dispatchEvent({
                                type: "graph.event",
                                graph: { action: "node_created", label: "New Insight", significance: "notable" },
                              }),
                          },
                          {
                            label: "Graph Cluster",
                            run: () =>
                              controller.dispatchEvent({
                                type: "graph.event",
                                graph: { action: "cluster_discovered", count: 4, label: "AI Memory Cluster", significance: "major" },
                              }),
                          },
                        ].map((sim) => (
                          <button
                            key={sim.label}
                            type="button"
                            onClick={sim.run}
                            className="rounded border border-[var(--border-subtle)] bg-[var(--surface-1)] px-1.5 py-0.5 font-mono text-[10px] text-[var(--text-secondary)] hover:border-amber-300/50 hover:text-[var(--text-primary)]"
                          >
                            {sim.label}
                          </button>
                        ))}
                      </div>
                      {snap.recentTrace.length > 0 && (
                        <div className="max-h-20 overflow-y-auto rounded bg-black/40 p-1.5 font-mono text-[9.5px] leading-tight text-[var(--text-muted)]">
                          {snap.recentTrace.slice(-4).reverse().map((t, i) => (
                            <div key={`${t.atMs}-${i}`} className="truncate">
                              [{t.sourceModule}] {t.eventType} → {t.expression} ({t.decision})
                            </div>
                          ))}
                        </div>
                      )}
                    </div>
                  )}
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
