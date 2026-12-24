import type { ActiveVfxCue } from "@/character/animationSequences";

export interface FridayVfxOverlayProps {
  cues: ActiveVfxCue[];
  layer: "behind" | "front";
  reducedMotion?: boolean;
}

/**
 * Reusable transparent VFX layer for Friday Mk-II.
 *
 * Renders ONLY active short-lived vector effects (returns null when idle = zero cost).
 * No permanent backgrounds, no boxes, no generic emojis — matches Friday's ice-cobalt
 * optical & editorial design language.
 */
export function FridayVfxOverlay({ cues, layer, reducedMotion = false }: FridayVfxOverlayProps) {
  if (reducedMotion) return null;
  const visible = cues.filter((c) => c.layer === layer);
  if (visible.length === 0) return null;

  return (
    <div
      aria-hidden="true"
      className="pointer-events-none absolute inset-0 overflow-visible"
      style={{ zIndex: layer === "behind" ? 0 : 20 }}
    >
      <style>{`
        @keyframes friday-zzz-rise {
          0% { opacity: 0; transform: translate(0px, 8px) scale(0.65) rotate(-8deg); }
          20% { opacity: 0.92; }
          75% { opacity: 0.72; }
          100% { opacity: 0; transform: translate(16px, -30px) scale(1.12) rotate(10deg); }
        }
        @keyframes friday-shock-burst {
          0% { opacity: 0; transform: scale(0.42); }
          18% { opacity: 0.95; transform: scale(1.06); }
          100% { opacity: 0; transform: scale(1.42); }
        }
        @keyframes friday-pulse-ring {
          0% { opacity: 0.78; transform: scale(0.58); }
          100% { opacity: 0; transform: scale(1.45); }
        }
        @keyframes friday-sparkle-pop {
          0% { opacity: 0; transform: scale(0.2) rotate(0deg); }
          35% { opacity: 1; transform: scale(1.08) rotate(35deg); }
          100% { opacity: 0; transform: translateY(-14px) scale(0.4) rotate(90deg); }
        }
        @keyframes friday-irritation-tick {
          0% { opacity: 0; transform: scale(0.5); }
          20% { opacity: 0.95; transform: scale(1.08); }
          45% { transform: scale(0.95); }
          70% { opacity: 0.85; transform: scale(1.04); }
          100% { opacity: 0; transform: scale(0.82); }
        }
        @keyframes friday-float-fade {
          0% { opacity: 0; transform: translateY(6px) scale(0.8); }
          25% { opacity: 0.9; transform: translateY(0px) scale(1); }
          80% { opacity: 0.7; }
          100% { opacity: 0; transform: translateY(-14px) scale(0.92); }
        }
      `}</style>

      {visible.map((cue) => {
        if (cue.kind === "shock_burst") {
          return (
            <svg
              key={cue.instanceId}
              viewBox="0 0 160 160"
              className="absolute -inset-3 h-[calc(100%+24px)] w-[calc(100%+24px)]"
              style={{
                animation: `friday-shock-burst ${cue.durationMs}ms cubic-bezier(0.16, 1, 0.3, 1) forwards`,
              }}
            >
              <defs>
                <radialGradient id={`shockGrad-${cue.instanceId}`} cx="50%" cy="50%" r="50%">
                  <stop offset="0%" stopColor="rgba(147, 197, 253, 0.42)" />
                  <stop offset="55%" stopColor="rgba(59, 130, 246, 0.14)" />
                  <stop offset="100%" stopColor="rgba(59, 130, 246, 0)" />
                </radialGradient>
              </defs>
              <circle cx="80" cy="80" r="68" fill={`url(#shockGrad-${cue.instanceId})`} />
              <circle cx="80" cy="80" r="56" fill="none" stroke="rgba(147,197,253,0.62)" strokeWidth="1.5" strokeDasharray="6 8" />
              {[0, 36, 72, 108, 144, 180, 216, 252, 288, 324].map((deg) => {
                const rad = (deg * Math.PI) / 180;
                const x1 = 80 + Math.cos(rad) * 44;
                const y1 = 80 + Math.sin(rad) * 44;
                const x2 = 80 + Math.cos(rad) * 72;
                const y2 = 80 + Math.sin(rad) * 72;
                return (
                  <line
                    key={deg}
                    x1={x1}
                    y1={y1}
                    x2={x2}
                    y2={y2}
                    stroke="rgba(191, 219, 254, 0.85)"
                    strokeWidth="2"
                    strokeLinecap="round"
                  />
                );
              })}
            </svg>
          );
        }

        if (cue.kind === "highlight_flash" || cue.kind === "pulse_ring") {
          return (
            <svg
              key={cue.instanceId}
              viewBox="0 0 160 160"
              className="absolute -inset-2 h-[calc(100%+16px)] w-[calc(100%+16px)]"
              style={{
                animation: `friday-pulse-ring ${cue.durationMs}ms ease-out forwards`,
              }}
            >
              <circle
                cx="80"
                cy="80"
                r="58"
                fill={cue.kind === "highlight_flash" ? "rgba(186,230,253,0.16)" : "none"}
                stroke="rgba(125,211,252,0.68)"
                strokeWidth="1.8"
              />
            </svg>
          );
        }

        if (cue.kind === "zzz") {
          return (
            <div key={cue.instanceId} className="absolute -top-2 right-3 flex flex-col items-end">
              {[0, 1, 2].map((i) => (
                <span
                  key={i}
                  className="font-mono font-semibold text-sky-200/90 drop-shadow-[0_2px_6px_rgba(59,130,246,0.55)]"
                  style={{
                    fontSize: i === 0 ? 10 : i === 1 ? 13 : 16,
                    lineHeight: 1,
                    animation: `friday-zzz-rise ${Math.round(cue.durationMs * 0.85)}ms ease-out ${i * 340}ms both`,
                  }}
                >
                  z
                </span>
              ))}
            </div>
          );
        }

        if (cue.kind === "sparkles") {
          const pts = [
            { top: "6%", left: "14%", size: 12, delay: 0 },
            { top: "2%", right: "14%", size: 15, delay: 110 },
            { top: "22%", right: "4%", size: 10, delay: 220 },
            { top: "18%", left: "6%", size: 9, delay: 170 },
          ];
          return (
            <div key={cue.instanceId} className="absolute inset-0">
              {pts.map((p, idx) => (
                <svg
                  key={idx}
                  viewBox="0 0 24 24"
                  width={p.size}
                  height={p.size}
                  className="absolute text-sky-200 drop-shadow-[0_0_6px_rgba(96,165,250,0.85)]"
                  style={{
                    top: p.top,
                    left: p.left,
                    right: p.right,
                    animation: `friday-sparkle-pop ${Math.round(cue.durationMs * 0.85)}ms ease-out ${p.delay}ms both`,
                  }}
                >
                  <path
                    fill="currentColor"
                    d="M12 2L14.4 9.6L22 12L14.4 14.4L12 22L9.6 14.4L2 12L9.6 9.6Z"
                  />
                </svg>
              ))}
            </div>
          );
        }

        if (cue.kind === "irritation") {
          // Restrained geometric robotic optical-arc tick (not generic anime emoji)
          return (
            <svg
              key={cue.instanceId}
              viewBox="0 0 36 36"
              width={22}
              height={22}
              className="absolute top-2 right-3 text-amber-300/90 drop-shadow-[0_0_6px_rgba(251,191,36,0.45)]"
              style={{
                animation: `friday-irritation-tick ${cue.durationMs}ms ease-out forwards`,
              }}
            >
              <path
                d="M10 14 Q14 14 14 10 M26 14 Q22 14 22 10 M10 22 Q14 22 14 26 M26 22 Q22 22 22 26"
                fill="none"
                stroke="currentColor"
                strokeWidth="2.4"
                strokeLinecap="round"
              />
            </svg>
          );
        }

        if (cue.kind === "thought_dots") {
          return (
            <div
              key={cue.instanceId}
              className="absolute top-1 right-4 flex items-center gap-1"
              style={{ animation: `friday-float-fade ${cue.durationMs}ms ease-out forwards` }}
            >
              <span className="size-1.5 rounded-full bg-sky-200/75" />
              <span className="size-1.5 rounded-full bg-sky-200/85" />
              <span className="size-1.5 rounded-full bg-sky-200/95" />
            </div>
          );
        }

        if (cue.kind === "question_mark") {
          return (
            <span
              key={cue.instanceId}
              className="absolute top-0 right-4 font-editorial text-lg font-semibold text-sky-200 drop-shadow-[0_2px_6px_rgba(59,130,246,0.6)]"
              style={{ animation: `friday-float-fade ${cue.durationMs}ms ease-out forwards` }}
            >
              ?
            </span>
          );
        }

        if (cue.kind === "exclamation") {
          return (
            <span
              key={cue.instanceId}
              className="absolute -top-1 right-4 font-editorial text-xl font-bold text-sky-100 drop-shadow-[0_0_8px_rgba(96,165,250,0.85)]"
              style={{ animation: `friday-irritation-tick ${cue.durationMs}ms cubic-bezier(0.16, 1, 0.3, 1) forwards` }}
            >
              !
            </span>
          );
        }

        if (cue.kind === "amazement_stars") {
          const stars = [
            { top: "-2%", left: "12%", size: 15, delay: 0 },
            { top: "-6%", right: "14%", size: 18, delay: 90 },
            { top: "14%", right: "-2%", size: 12, delay: 180 },
            { top: "16%", left: "-2%", size: 11, delay: 140 },
            { top: "4%", left: "44%", size: 13, delay: 60 },
          ];
          return (
            <div key={cue.instanceId} className="absolute inset-0">
              {stars.map((s, idx) => (
                <svg
                  key={idx}
                  viewBox="0 0 24 24"
                  width={s.size}
                  height={s.size}
                  className="absolute text-sky-100 drop-shadow-[0_0_8px_rgba(125,211,252,0.95)]"
                  style={{
                    top: s.top,
                    left: s.left,
                    right: s.right,
                    animation: `friday-sparkle-pop ${Math.round(cue.durationMs * 0.88)}ms ease-out ${s.delay}ms both`,
                  }}
                >
                  <path
                    fill="currentColor"
                    d="M12 1.5L14.6 9.4L22.5 12L14.6 14.6L12 22.5L9.4 14.6L1.5 12L9.4 9.4Z"
                  />
                </svg>
              ))}
            </div>
          );
        }

        if (cue.kind === "check_badge") {
          return (
            <svg
              key={cue.instanceId}
              viewBox="0 0 28 28"
              width={20}
              height={20}
              className="absolute top-1 right-3 text-emerald-300 drop-shadow-[0_0_8px_rgba(52,211,153,0.65)]"
              style={{ animation: `friday-float-fade ${cue.durationMs}ms ease-out forwards` }}
            >
              <circle cx="14" cy="14" r="11" fill="rgba(16,185,129,0.16)" stroke="currentColor" strokeWidth="1.8" />
              <path d="M9.5 14.2L12.6 17.3L18.8 11" fill="none" stroke="currentColor" strokeWidth="2.2" strokeLinecap="round" strokeLinejoin="round" />
            </svg>
          );
        }

        return null;
      })}
    </div>
  );
}

/**
 * Lightweight Memphis-inspired ambient geometric props orbiting/bobbing gently
 * around Friday (100% pure SVG/CSS, zero physics engine, hidden in reduced-motion
 * or Quiet Mode).
 */
export function FridayAmbientProps({
  phase,
  enabled = true,
  reducedMotion = false,
}: {
  phase: "idle" | "roaming" | "greeting" | "curious" | "thinking" | "focused" | "alert" | "celebrating" | "resting" | "interacting";
  enabled?: boolean;
  reducedMotion?: boolean;
}) {
  if (!enabled || reducedMotion || phase === "resting") return null;

  const isThinking = phase === "thinking" || phase === "curious";
  const isCelebrating = phase === "celebrating" || phase === "greeting";
  const isAlert = phase === "alert";
  const isFocused = phase === "focused";

  return (
    <div
      aria-hidden="true"
      className="pointer-events-none absolute -inset-3 overflow-visible"
      style={{ zIndex: 5 }}
    >
      <style>{`
        @keyframes memphis-prop-orbit {
          0% { transform: rotate(0deg); }
          100% { transform: rotate(360deg); }
        }
        @keyframes memphis-prop-bob {
          0%, 100% { transform: translateY(0px) rotate(0deg); }
          50% { transform: translateY(-5px) rotate(8deg); }
        }
        @keyframes memphis-prop-pop {
          0%, 100% { transform: scale(1) translateY(0px); }
          50% { transform: scale(1.25) translateY(-7px); }
        }
      `}</style>
      <div
        className="absolute inset-0"
        style={{
          opacity: isFocused ? 0.35 : 0.85,
          animation: isThinking
            ? "memphis-prop-orbit 9s linear infinite"
            : undefined,
        }}
      >
        {/* Mustard Memphis dot */}
        <span
          className="absolute top-[10%] left-[8%] size-2.5 rounded-full border border-[#171717] bg-[#FFD400] shadow-[1px_1px_0_#171717]"
          style={{
            animation: isCelebrating
              ? "memphis-prop-pop 1.1s ease-in-out infinite"
              : "memphis-prop-bob 4.2s ease-in-out infinite",
          }}
        />
        {/* Coral diamond / star accent */}
        <svg
          viewBox="0 0 16 16"
          width="11"
          height="11"
          className="absolute top-[14%] right-[6%]"
          style={{
            animation: isCelebrating
              ? "memphis-prop-pop 0.9s ease-in-out 120ms infinite"
              : isAlert
                ? "memphis-prop-pop 0.7s ease-in-out infinite"
                : "memphis-prop-bob 4.8s ease-in-out 600ms infinite",
          }}
        >
          <path
            d="M8 1L10 6L15 8L10 10L8 15L6 10L1 8L6 6Z"
            fill="#F04432"
            stroke="#171717"
            strokeWidth="1.2"
          />
        </svg>
        {/* Teal ring prop */}
        {!isFocused && (
          <span
            className="absolute bottom-[18%] left-[4%] size-2.5 rounded-full border-2 border-[#16A995]"
            style={{
              animation: "memphis-prop-bob 5.4s ease-in-out 900ms infinite",
            }}
          />
        )}
        {/* Cobalt triangle prop */}
        {!isFocused && (
          <svg
            viewBox="0 0 14 14"
            width="10"
            height="10"
            className="absolute bottom-[16%] right-[8%]"
            style={{
              animation: "memphis-prop-bob 4.6s ease-in-out 300ms infinite",
            }}
          >
            <polygon points="7,1 13,12 1,12" fill="#315BEA" stroke="#171717" strokeWidth="1.1" />
          </svg>
        )}
      </div>
    </div>
  );
}

export default FridayVfxOverlay;
