import * as React from "react";
import { Home } from "lucide-react";
import { CompactChat } from "../components/CompactChat";
import { Friday2DRig } from "../components/Friday2DRig";
import { desktopBridge } from "../lib/bridge";
import { poseToDefaultExpression } from "../lib/mascotEngine";
import { playFridaySfx } from "../lib/sfx";
import type { DesktopSettings, FridayExpression, MascotPose } from "../types";

export interface MascotSurfaceProps {
  settings: DesktopSettings;
}

export function MascotSurface({ settings }: MascotSurfaceProps) {
  const [chatOpen, setChatOpen] = React.useState(false);
  const [chatExpanded, setChatExpanded] = React.useState(false);
  const [chatSize, setChatSize] = React.useState<{ w: number; h: number }>({ w: 390, h: 460 });
  const resizeRef = React.useRef<{ startX: number; startY: number; startW: number; startH: number; raf: boolean } | null>(null);
  const [expression, setExpression] = React.useState<FridayExpression>("happy");
  const [pose, setPose] = React.useState<MascotPose>("greeting");
  const [hovered, setHovered] = React.useState(false);
  const [gaze, setGaze] = React.useState({ x: 0, y: 0 });
  const [dragging, setDragging] = React.useState(false);
  const [nearNotch, setNearNotch] = React.useState(false);
  const [docking, setDocking] = React.useState(false);
  const [settling, setSettling] = React.useState(false);
  const [dragTilt, setDragTilt] = React.useState(0);

  const dragRef = React.useRef<{
    pointerId: number;
    startScreenX: number;
    startScreenY: number;
    offsetX: number;
    offsetY: number;
    moved: boolean;
    lastWinX: number;
    lastWinY: number;
    lastScreenX: number;
    rafPending: boolean;
  } | null>(null);

  const nearNotchRef = React.useRef(false);

  // Settle greeting expression into neutral shortly after detaching
  React.useEffect(() => {
    const t = window.setTimeout(() => {
      setExpression("neutral");
      setPose("idle");
    }, 2200);
    return () => window.clearTimeout(t);
  }, []);

  // Listen for live pose previews from Settings → Mascot & Personality
  React.useEffect(() => {
    let unlisten = () => {};
    void desktopBridge
      .listen<{ pose?: MascotPose }>("mascot-preview", (payload) => {
        const nextPose = payload?.pose || "greeting";
        setPose(nextPose);
        setExpression(poseToDefaultExpression(nextPose));
        window.setTimeout(() => {
          setPose("idle");
          setExpression("neutral");
        }, 3200);
      })
      .then((fn) => {
        unlisten = fn;
      });
    return () => unlisten();
  }, []);

  // Opt-in active app context awareness (coding / media / design / chat)
  React.useEffect(() => {
    if (!settings.permissions.activeWindowMetadata) return;
    let unlisten = () => {};
    void desktopBridge
      .listen<{ title: string; category: string }>("active-window-context", (ctx) => {
        if (chatOpen) return;
        const map: Record<string, FridayExpression> = {
          coding: "thinking",
          media: "happy",
          design: "curious",
          chat: "listening",
        };
        setExpression(map[ctx.category] || "neutral");
      })
      .then((fn) => {
        unlisten = fn;
      });
    return () => unlisten();
  }, [settings.permissions.activeWindowMetadata, chatOpen]);

  // Resize transparent floating mascot window smoothly only when detached
  React.useEffect(() => {
    if (!settings.mascotDetached) return;
    if (!chatOpen) {
      void desktopBridge.resizeMascotWindow(136, 146);
    } else {
      void desktopBridge.resizeMascotWindow(chatSize.w, chatSize.h);
    }
  }, [settings.mascotDetached, chatOpen, chatSize.w, chatSize.h]);

  const handleToggleExpand = React.useCallback(() => {
    setChatExpanded((prev) => {
      const next = !prev;
      setChatSize(next ? { w: 520, h: 620 } : { w: 390, h: 460 });
      return next;
    });
  }, []);

  const handleResizeStart = React.useCallback(
    (e: React.PointerEvent) => {
      e.preventDefault();
      e.stopPropagation();
      const startX = e.screenX;
      const startY = e.screenY;
      const startW = chatSize.w;
      const startH = chatSize.h;
      resizeRef.current = { startX, startY, startW, startH, raf: false };

      const onMove = (ev: PointerEvent) => {
        const r = resizeRef.current;
        if (!r) return;
        const nextW = Math.max(320, Math.min(720, Math.round(r.startW + (ev.screenX - r.startX))));
        const nextH = Math.max(340, Math.min(780, Math.round(r.startH + (ev.screenY - r.startY))));
        if (!r.raf) {
          r.raf = true;
          window.requestAnimationFrame(() => {
            if (resizeRef.current) resizeRef.current.raf = false;
            setChatSize({ w: nextW, h: nextH });
          });
        }
      };

      const onUp = () => {
        resizeRef.current = null;
        window.removeEventListener("pointermove", onMove);
        window.removeEventListener("pointerup", onUp);
      };

      window.addEventListener("pointermove", onMove);
      window.addEventListener("pointerup", onUp);
    },
    [chatSize.w, chatSize.h],
  );

  const checkNotchZone = (screenX: number, screenY: number): boolean => {
    const screenW = window.screen?.availWidth || window.screen?.width || 1920;
    const centerX = screenW / 2;
    return screenY <= 92 && Math.abs(screenX - centerX) <= 170;
  };

  const performDockToNotch = React.useCallback(() => {
    if (docking) return;
    setDocking(true);
    setExpression("excited");
    playFridaySfx("servo_gesture", settings.soundEnabled, settings.soundVolume);
    void desktopBridge.setDockProximity(false);
    window.setTimeout(() => {
      void desktopBridge.returnMascotToNotch().finally(() => {
        setDocking(false);
        setNearNotch(false);
        nearNotchRef.current = false;
      });
    }, 210);
  }, [docking, settings.soundEnabled, settings.soundVolume]);

  const handlePointerDown = (e: React.PointerEvent) => {
    if (e.button !== 0 || docking) return;
    (e.currentTarget as HTMLElement).setPointerCapture(e.pointerId);
    const scale = window.devicePixelRatio || 1;
    // Offset from window top-left to pointer in logical coordinates
    const winX = window.screenX / scale;
    const winY = window.screenY / scale;
    dragRef.current = {
      pointerId: e.pointerId,
      startScreenX: e.screenX,
      startScreenY: e.screenY,
      offsetX: e.clientX,
      offsetY: e.clientY,
      moved: false,
      lastWinX: winX,
      lastWinY: winY,
      lastScreenX: e.screenX,
      rafPending: false,
    };
  };

  const handlePointerMove = (e: React.PointerEvent) => {
    const rect = e.currentTarget.getBoundingClientRect();
    setGaze({
      x: ((e.clientX - rect.left) / Math.max(1, rect.width)) * 2 - 1,
      y: ((e.clientY - rect.top) / Math.max(1, rect.height)) * 2 - 1,
    });

    const d = dragRef.current;
    if (!d) return;

    const totalDist = Math.hypot(e.screenX - d.startScreenX, e.screenY - d.startScreenY);
    if (!d.moved && totalDist > 5) {
      d.moved = true;
      setDragging(true);
      setExpression("surprised");
    }
    if (!d.moved) return;

    const vx = e.screenX - d.lastScreenX;
    d.lastScreenX = e.screenX;
    setDragTilt(Math.max(-14, Math.min(14, vx * 0.9)));

    const targetX = Math.round(e.screenX - d.offsetX);
    const targetY = Math.round(e.screenY - d.offsetY);
    d.lastWinX = targetX;
    d.lastWinY = targetY;

    // Detect magnetic notch dock zone at top center of screen
    const isNear = checkNotchZone(e.screenX, e.screenY);
    if (isNear !== nearNotchRef.current) {
      nearNotchRef.current = isNear;
      setNearNotch(isNear);
      setExpression(isNear ? "happy" : "curious");
      void desktopBridge.setDockProximity(isNear);
    }

    if (!d.rafPending) {
      d.rafPending = true;
      window.requestAnimationFrame(() => {
        if (dragRef.current) {
          dragRef.current.rafPending = false;
          void desktopBridge.moveMascotWindow(dragRef.current.lastWinX, dragRef.current.lastWinY);
        }
      });
    }
  };

  const handlePointerUp = (e: React.PointerEvent) => {
    const d = dragRef.current;
    if (!d) return;
    dragRef.current = null;
    try {
      (e.currentTarget as HTMLElement).releasePointerCapture(d.pointerId);
    } catch {}
    setDragging(false);
    setDragTilt(0);

    if (!d.moved) {
      // Genuine click -> toggle Compact AOI Chat
      setChatOpen((open) => {
        const next = !open;
        playFridaySfx(next ? "greeting_chime" : "confirm_soft", settings.soundEnabled, settings.soundVolume);
        setExpression(next ? "listening" : "neutral");
        return next;
      });
      return;
    }

    // Released inside top-center Notch magnetic dock zone -> glide smoothly back into Notch!
    if (nearNotchRef.current || checkNotchZone(e.screenX, e.screenY)) {
      performDockToNotch();
      return;
    }

    // Released on desktop -> elastic settle bounce & persist position
    void desktopBridge.saveMascotPosition(Math.round(d.lastWinX), Math.round(d.lastWinY));
    setSettling(true);
    setExpression("happy");
    playFridaySfx("confirm_soft", settings.soundEnabled, settings.soundVolume);
    window.setTimeout(() => {
      setSettling(false);
      setExpression("neutral");
    }, 360);
  };

  return (
    <div className="fd-mascot-root">
      <div
        className={`fd-mascot-anchor ${dragging ? "dragging" : ""} ${nearNotch ? "near-notch" : ""} ${
          docking ? "docking" : ""
        } ${settling ? "settling" : ""}`}
        style={{
          transform: dragging
            ? `rotate(${dragTilt.toFixed(1)}deg) scale(${nearNotch ? 0.84 : 1.06})`
            : undefined,
        }}
        onPointerEnter={() => setHovered(true)}
        onPointerLeave={() => {
          setHovered(false);
          if (!dragging) setGaze({ x: 0, y: 0 });
        }}
        onPointerDown={handlePointerDown}
        onPointerMove={handlePointerMove}
        onPointerUp={handlePointerUp}
        onPointerCancel={handlePointerUp}
        title="Click to chat with Friday · Drag to move · Drag to top notch to dock"
      >
        <Friday2DRig
          size={110}
          pose={pose}
          expression={expression}
          gazeX={gaze.x}
          gazeY={gaze.y}
          pullStretch={dragging ? (nearNotch ? 0.65 : 0.25) : 0}
          paused={
            !settings.mascotDetached ||
            settings.mascotPaused ||
            settings.mascotIdleAnimations === false
          }
          hidden={!settings.mascotDetached || settings.mascotVisibility === "hidden"}
          reducedMotion={settings.reducedMotion}
          intensity={settings.notchAnimationIntensity || "balanced"}
        />

        {nearNotch && !docking && (
          <div className="fd-dock-badge">Release to dock</div>
        )}

        {hovered && !chatOpen && !dragging && !nearNotch && (
          <button
            type="button"
            className="fd-return-pill"
            onPointerDown={(e) => e.stopPropagation()}
            onClick={(e) => {
              e.stopPropagation();
              performDockToNotch();
            }}
            title="Return Friday to top notch"
          >
            <Home size={10} /> Notch
          </button>
        )}
      </div>

      {chatOpen && (
        <div className="fd-mascot-chat-wrap fade-in">
          <CompactChat
            settings={settings}
            expanded={chatExpanded}
            surface="desktop_mascot"
            onToggleExpand={handleToggleExpand}
            onClose={() => {
              setChatOpen(false);
              setExpression("neutral");
            }}
            onExpressionChange={setExpression}
            onResizeStart={handleResizeStart}
          />
        </div>
      )}
    </div>
  );
}
