import * as React from "react";
import { RotateCcw, Sparkles } from "lucide-react";
import { desktopBridge } from "../lib/bridge";
import {
  MASCOT_POSE_LIST,
  MascotEngine,
  poseToDefaultExpression,
  type MascotMessageItem,
} from "../lib/mascotEngine";
import type {
  AnimationIntensity,
  DesktopSettings,
  MascotPersonality,
  MascotPose,
  MascotVisibility,
} from "../types";
import { Friday2DRig } from "./Friday2DRig";
import { MascotSpeechBubble } from "./MascotCompanion";
import {
  ConfirmDialog,
  ModalDialog,
  SettingsHeader,
  SubTabs,
} from "./settings/SettingsUI";

export type MascotSubTab = "style" | "welcome" | "communication" | "reminders";

export interface MascotSettingsPaneProps {
  activeSubTab?: MascotSubTab;
  onSubTabChange?: (tab: MascotSubTab) => void;
  settings: DesktopSettings;
  patch: (partial: Partial<DesktopSettings>) => void;
  ToggleControl: React.ComponentType<{ checked: boolean; onChange: (v: boolean) => void; ariaLabel: string }>;
}

const DEFAULT_MASCOT_PATCH: Partial<DesktopSettings> = {
  mascotVisibility: "always",
  mascotPersonality: "friendly",
  notchAnimationIntensity: "balanced",
  mascotIdleAnimations: true,
  mascotReactionsEnabled: true,
  mascotMilestonesEnabled: true,
  mascotWelcomeEnabled: true,
  mascotWelcomeDelaySec: 2,
  mascotWelcomeCustomGreeting: "",
  mascotWelcomeRandom: true,
  mascotBubbleEnabled: true,
  mascotTypingMode: "animated",
  mascotTypingSpeed: "normal",
  mascotBubbleDurationSec: 6,
  mascotQuietHoursEnabled: false,
  mascotQuietStartHour: 23,
  mascotQuietEndHour: 7,
  mascotBreakRemindersEnabled: true,
  mascotBreakGlobalMin: 90,
  mascotBreakGamingMin: 120,
  mascotBreakFocusMin: 120,
  mascotBreakAppRules: "",
  mascotBreakSnoozeMin: 15,
  mascotBreakGamingMode: "defer",
  mascotBreakCooldownMin: 30,
  mascotHoverReactions: false,
};

export function MascotSettingsPane({
  activeSubTab = "style",
  onSubTabChange,
  settings,
  patch,
  ToggleControl,
}: MascotSettingsPaneProps) {
  const [localTab, setLocalTab] = React.useState<MascotSubTab>(activeSubTab);
  const tab = onSubTabChange ? activeSubTab : localTab;
  const setTab = (next: MascotSubTab) => {
    setLocalTab(next);
    onSubTabChange?.(next);
  };

  const [previewPose, setPreviewPose] = React.useState<MascotPose>("welcome");
  const [previewMsg, setPreviewMsg] = React.useState<MascotMessageItem | null>(null);
  const [greetingModalOpen, setGreetingModalOpen] = React.useState(false);
  const [draftGreeting, setDraftGreeting] = React.useState("");
  const [confirmResetOpen, setConfirmResetOpen] = React.useState(false);
  const engineRef = React.useRef(new MascotEngine());

  const playPreview = (pose: MascotPose, customText?: string) => {
    setPreviewPose(pose);
    const eventMap: Record<MascotPose, Parameters<MascotEngine["buildMessage"]>[0]> = {
      idle: "mascot.peek",
      welcome: "welcome.returning",
      greeting: "welcome.morning",
      wave: "mascot.peek",
      thinking: "friday.processing",
      working: "friday.processing",
      talking: "welcome.afternoon",
      happy: "activity.task_complete",
      celebration: "activity.focus_complete",
      sleepy: "welcome.night",
      reminder: "activity.break_gentle",
      peek: "mascot.peek",
      error: "friday.error",
      goodbye: "mascot.goodbye",
    };
    const msg = engineRef.current.buildMessage(
      eventMap[pose],
      settings,
      { appName: "Visual Studio Code", durationLabel: "2h" },
      { text: customText, durationMs: 8000 },
    );
    if (msg) {
      msg.pose = pose;
      msg.expression = poseToDefaultExpression(pose);
      msg.category = "preview";
      setPreviewMsg(msg);
      void desktopBridge.triggerMascotPreview(pose, msg.text);
    }
  };

  return (
    <div className="fd-sw-pane">
      <SettingsHeader
        title="Mascot & Personality"
        description="Configure Friday Mk-II visibility, tone, startup greetings, bubbles, and break reminders."
        action={
          <button type="button" className="fd-sw-btn" onClick={() => setConfirmResetOpen(true)}>
            <RotateCcw size={12} /> Reset defaults
          </button>
        }
      />

      <SubTabs
        ariaLabel="Mascot sections"
        active={tab}
        onChange={setTab}
        tabs={[
          { id: "style", label: "Style & Preview" },
          { id: "welcome", label: "Welcome" },
          { id: "communication", label: "Bubbles" },
          { id: "reminders", label: "Breaks" },
        ]}
      />

      {tab === "style" && (
        <>
          <div className="fd-sw-card fd-ms-preview">
            <div className="fd-ms-preview-stage">
              <Friday2DRig
                size={66}
                pose={previewPose}
                expression={poseToDefaultExpression(previewPose)}
                paused={settings.mascotPaused || !settings.mascotIdleAnimations}
                hidden={settings.mascotVisibility === "hidden"}
                reducedMotion={settings.reducedMotion}
                intensity={settings.notchAnimationIntensity || "balanced"}
              />
            </div>
            <div style={{ flex: 1, minWidth: 0 }}>
              {previewMsg ? (
                <div className="fd-ms-bubble-demo">
                  <MascotSpeechBubble
                    message={previewMsg}
                    settings={settings}
                    onAction={() => setPreviewMsg(null)}
                    onDismiss={() => setPreviewMsg(null)}
                  />
                </div>
              ) : (
                <div className="fd-sw-row-sub" style={{ marginBottom: 4 }}>
                  Select a pose to preview Friday both here and live on the Notch.
                </div>
              )}
              <div className="fd-ms-pose-grid">
                {MASCOT_POSE_LIST.map((p) => (
                  <button
                    key={p.id}
                    type="button"
                    className={`fd-sw-seg-btn ${previewPose === p.id ? "active" : ""}`}
                    onClick={() => playPreview(p.id)}
                  >
                    {p.label}
                  </button>
                ))}
              </div>
            </div>
          </div>

          <div className="fd-sw-card">
            <div className="fd-sw-row">
              <div>
                <div className="fd-sw-row-title">Visibility</div>
                <div className="fd-sw-row-sub">Hidden pauses all blinking and idle loops</div>
              </div>
              <div className="fd-sw-seg">
                {(
                  [
                    { id: "always", label: "Always" },
                    { id: "contextual", label: "Contextual" },
                    { id: "hidden", label: "Hidden" },
                  ] as Array<{ id: MascotVisibility; label: string }>
                ).map((opt) => (
                  <button
                    key={opt.id}
                    type="button"
                    className={`fd-sw-seg-btn ${(settings.mascotVisibility || "always") === opt.id ? "active" : ""}`}
                    onClick={() => patch({ mascotVisibility: opt.id, showMascotInNotch: opt.id !== "hidden" })}
                  >
                    {opt.label}
                  </button>
                ))}
              </div>
            </div>

            <div className="fd-sw-row">
              <div>
                <div className="fd-sw-row-title">Personality preset</div>
                <div className="fd-sw-row-sub">Adjusts tone without changing Friday&apos;s appearance</div>
              </div>
              <div className="fd-sw-seg">
                {(
                  [
                    { id: "calm", label: "Calm" },
                    { id: "friendly", label: "Friendly" },
                    { id: "playful", label: "Playful" },
                  ] as Array<{ id: MascotPersonality; label: string }>
                ).map((opt) => (
                  <button
                    key={opt.id}
                    type="button"
                    className={`fd-sw-seg-btn ${(settings.mascotPersonality || "friendly") === opt.id ? "active" : ""}`}
                    onClick={() => patch({ mascotPersonality: opt.id })}
                  >
                    {opt.label}
                  </button>
                ))}
              </div>
            </div>

            <div className="fd-sw-row">
              <div>
                <div className="fd-sw-row-title">Animation intensity</div>
                <div className="fd-sw-row-sub">Controls motion scale across Notch and mascot</div>
              </div>
              <div className="fd-sw-seg">
                {(
                  [
                    { id: "minimal", label: "Minimal" },
                    { id: "balanced", label: "Balanced" },
                    { id: "expressive", label: "Expressive" },
                  ] as Array<{ id: AnimationIntensity; label: string }>
                ).map((opt) => (
                  <button
                    key={opt.id}
                    type="button"
                    className={`fd-sw-seg-btn ${(settings.notchAnimationIntensity || "balanced") === opt.id ? "active" : ""}`}
                    onClick={() => patch({ notchAnimationIntensity: opt.id })}
                  >
                    {opt.label}
                  </button>
                ))}
              </div>
            </div>

            <div className="fd-sw-row">
              <div>
                <div className="fd-sw-row-title">Idle animations</div>
                <div className="fd-sw-row-sub">Natural blinking and subtle resting movement</div>
              </div>
              <ToggleControl
                checked={settings.mascotIdleAnimations !== false}
                onChange={(v) => patch({ mascotIdleAnimations: v })}
                ariaLabel="Toggle idle animations"
              />
            </div>

            <div className="fd-sw-row">
              <div>
                <div className="fd-sw-row-title">Contextual reactions</div>
                <div className="fd-sw-row-sub">Respond to app switches, voice state, errors, and AOI link</div>
              </div>
              <ToggleControl
                checked={settings.mascotReactionsEnabled !== false}
                onChange={(v) => patch({ mascotReactionsEnabled: v })}
                ariaLabel="Toggle contextual reactions"
              />
            </div>

            <div className="fd-sw-row">
              <div>
                <div className="fd-sw-row-title">Hover wave reaction</div>
                <div className="fd-sw-row-sub">Briefly wave when hovering the mascot inside the Notch</div>
              </div>
              <ToggleControl
                checked={Boolean(settings.mascotHoverReactions)}
                onChange={(v) => patch({ mascotHoverReactions: v })}
                ariaLabel="Toggle hover wave reaction"
              />
            </div>

            <div className="fd-sw-row">
              <div>
                <div className="fd-sw-row-title">Milestone celebrations</div>
                <div className="fd-sw-row-sub">Brief celebration on focus, task, or water goals</div>
              </div>
              <ToggleControl
                checked={settings.mascotMilestonesEnabled !== false}
                onChange={(v) => patch({ mascotMilestonesEnabled: v })}
                ariaLabel="Toggle milestone celebrations"
              />
            </div>

            <div className="fd-sw-row">
              <div>
                <div className="fd-sw-row-title">Reduced motion</div>
                <div className="fd-sw-row-sub">Disable animations and typing reveals everywhere</div>
              </div>
              <ToggleControl
                checked={Boolean(settings.reducedMotion)}
                onChange={(v) => patch({ reducedMotion: v })}
                ariaLabel="Toggle reduced motion"
              />
            </div>
          </div>
        </>
      )}

      {tab === "welcome" && (
        <div className="fd-sw-card">
          <div className="fd-sw-row">
            <div>
              <div className="fd-sw-row-title">Greet on Windows startup</div>
              <div className="fd-sw-row-sub">Once per session; skipped during games and quiet hours</div>
            </div>
            <ToggleControl
              checked={settings.mascotWelcomeEnabled !== false}
              onChange={(v) => patch({ mascotWelcomeEnabled: v })}
              ariaLabel="Toggle startup welcome"
            />
          </div>
          <div className="fd-sw-row">
            <div>
              <div className="fd-sw-row-title">Startup delay (seconds)</div>
              <div className="fd-sw-row-sub">Wait after startup before peeking out</div>
            </div>
            <input
              type="number"
              min={0}
              max={30}
              className="fd-sw-input"
              style={{ width: 72 }}
              value={settings.mascotWelcomeDelaySec ?? 2}
              onChange={(e) => patch({ mascotWelcomeDelaySec: Math.max(0, Math.min(30, Number(e.target.value) || 0)) })}
            />
          </div>
          <div className="fd-sw-row">
            <div>
              <div className="fd-sw-row-title">Randomize time-aware greetings</div>
              <div className="fd-sw-row-sub">Cycle variants without back-to-back repeats</div>
            </div>
            <ToggleControl
              checked={settings.mascotWelcomeRandom !== false}
              onChange={(v) => patch({ mascotWelcomeRandom: v })}
              ariaLabel="Toggle random greetings"
            />
          </div>
          <div className="fd-sw-row">
            <div>
              <div className="fd-sw-row-title">Custom greeting</div>
              <div className="fd-sw-row-sub">
                {settings.mascotWelcomeCustomGreeting?.trim()
                  ? `“${settings.mascotWelcomeCustomGreeting.trim()}”`
                  : "Using time-aware default greetings"}
              </div>
            </div>
            <button
              type="button"
              className="fd-sw-btn"
              onClick={() => {
                setDraftGreeting(settings.mascotWelcomeCustomGreeting || "");
                setGreetingModalOpen(true);
              }}
            >
              Edit greeting…
            </button>
          </div>
          <div className="fd-sw-row">
            <div>
              <div className="fd-sw-row-title">Preview &amp; first-launch state</div>
              <div className="fd-sw-row-sub">
                {settings.mascotFirstLaunchSeen ? "Returning-user mode active" : "Next startup uses first-launch greeting"}
              </div>
            </div>
            <div style={{ display: "flex", gap: 6 }}>
              <button type="button" className="fd-sw-btn primary" onClick={() => playPreview("welcome")}>
                <Sparkles size={12} /> Test welcome
              </button>
              <button
                type="button"
                className="fd-sw-btn"
                onClick={() => patch({ mascotFirstLaunchSeen: false })}
              >
                Reset first launch
              </button>
            </div>
          </div>
        </div>
      )}

      {tab === "communication" && (
        <div className="fd-sw-card">
          <div className="fd-sw-row">
            <div>
              <div className="fd-sw-row-title">Show speech bubbles</div>
              <div className="fd-sw-row-sub">When off, reactions animate silently without text bubbles</div>
            </div>
            <ToggleControl
              checked={settings.mascotBubbleEnabled !== false}
              onChange={(v) => patch({ mascotBubbleEnabled: v })}
              ariaLabel="Toggle speech bubbles"
            />
          </div>
          <div className="fd-sw-row">
            <div>
              <div className="fd-sw-row-title">Text reveal mode</div>
              <div className="fd-sw-row-sub">Urgent warnings always render instantly</div>
            </div>
            <div className="fd-sw-seg">
              {(["animated", "instant"] as const).map((m) => (
                <button
                  key={m}
                  type="button"
                  className={`fd-sw-seg-btn ${(settings.mascotTypingMode || "animated") === m ? "active" : ""}`}
                  onClick={() => patch({ mascotTypingMode: m })}
                >
                  {m === "animated" ? "Animated" : "Instant"}
                </button>
              ))}
            </div>
          </div>
          <div className="fd-sw-row">
            <div>
              <div className="fd-sw-row-title">Typing speed</div>
              <div className="fd-sw-row-sub">Moderate pace with slight punctuation pauses</div>
            </div>
            <div className="fd-sw-seg">
              {(["slow", "normal", "fast"] as const).map((sp) => (
                <button
                  key={sp}
                  type="button"
                  className={`fd-sw-seg-btn ${(settings.mascotTypingSpeed || "normal") === sp ? "active" : ""}`}
                  onClick={() => patch({ mascotTypingSpeed: sp })}
                >
                  {sp[0].toUpperCase() + sp.slice(1)}
                </button>
              ))}
            </div>
          </div>
          <div className="fd-sw-row">
            <div>
              <div className="fd-sw-row-title">Display duration (seconds)</div>
              <div className="fd-sw-row-sub">How long bubbles stay after typing finishes</div>
            </div>
            <input
              type="number"
              min={3}
              max={20}
              className="fd-sw-input"
              style={{ width: 72 }}
              value={settings.mascotBubbleDurationSec ?? 6}
              onChange={(e) => patch({ mascotBubbleDurationSec: Math.max(3, Math.min(20, Number(e.target.value) || 6)) })}
            />
          </div>
          <div className="fd-sw-row">
            <div>
              <div className="fd-sw-row-title">Mascot sound effects</div>
              <div className="fd-sw-row-sub">Play subtle greeting and milestone audio cues</div>
            </div>
            <ToggleControl
              checked={settings.soundMascot !== false && settings.soundEnabled !== false}
              onChange={(v) => patch({ soundMascot: v })}
              ariaLabel="Toggle mascot sound effects"
            />
          </div>
        </div>
      )}

      {tab === "reminders" && (
        <>
          <div className="fd-sw-card">
            <div className="fd-sw-row">
              <div>
                <div className="fd-sw-row-title">Enable break reminders</div>
                <div className="fd-sw-row-sub">Tracks continuous foreground usage separately from daily totals</div>
              </div>
              <ToggleControl
                checked={settings.mascotBreakRemindersEnabled !== false}
                onChange={(v) => patch({ mascotBreakRemindersEnabled: v })}
                ariaLabel="Toggle break reminders"
              />
            </div>
            <div className="fd-sw-row">
              <div>
                <div className="fd-sw-row-title">Global / Focus / Gaming (min)</div>
                <div className="fd-sw-row-sub">Resets automatically after a 5 min idle break</div>
              </div>
              <div style={{ display: "flex", gap: 6 }}>
                <input
                  type="number" min={15} max={480} className="fd-sw-input" style={{ width: 58 }}
                  title="Global threshold" aria-label="Global break threshold"
                  value={settings.mascotBreakGlobalMin ?? 90}
                  onChange={(e) => patch({ mascotBreakGlobalMin: Math.max(15, Math.min(480, Number(e.target.value) || 90)) })}
                />
                <input
                  type="number" min={15} max={480} className="fd-sw-input" style={{ width: 58 }}
                  title="Focus threshold" aria-label="Focus break threshold"
                  value={settings.mascotBreakFocusMin ?? 120}
                  onChange={(e) => patch({ mascotBreakFocusMin: Math.max(15, Math.min(480, Number(e.target.value) || 120)) })}
                />
                <input
                  type="number" min={15} max={480} className="fd-sw-input" style={{ width: 58 }}
                  title="Gaming threshold" aria-label="Gaming break threshold"
                  value={settings.mascotBreakGamingMin ?? 120}
                  onChange={(e) => patch({ mascotBreakGamingMin: Math.max(15, Math.min(480, Number(e.target.value) || 120)) })}
                />
              </div>
            </div>
            <div className="fd-sw-row">
              <div>
                <div className="fd-sw-row-title">Per-app rules (exe=min)</div>
                <div className="fd-sw-row-sub">e.g. valorant-win64-shipping.exe=120, code.exe=150</div>
              </div>
              <input
                type="text"
                className="fd-sw-input"
                style={{ width: 220 }}
                placeholder="code.exe=120, dota2.exe=180"
                value={settings.mascotBreakAppRules || ""}
                onChange={(e) => patch({ mascotBreakAppRules: e.target.value })}
              />
            </div>
            <div className="fd-sw-row">
              <div>
                <div className="fd-sw-row-title">Snooze / Cooldown (min)</div>
                <div className="fd-sw-row-sub">Suppress repeat prompts after snoozing or dismissal</div>
              </div>
              <div style={{ display: "flex", gap: 6 }}>
                <input
                  type="number" min={5} max={120} className="fd-sw-input" style={{ width: 58 }}
                  aria-label="Break snooze minutes"
                  value={settings.mascotBreakSnoozeMin ?? 15}
                  onChange={(e) => patch({ mascotBreakSnoozeMin: Math.max(5, Math.min(120, Number(e.target.value) || 15)) })}
                />
                <input
                  type="number" min={5} max={180} className="fd-sw-input" style={{ width: 58 }}
                  aria-label="Break cooldown minutes"
                  value={settings.mascotBreakCooldownMin ?? 30}
                  onChange={(e) => patch({ mascotBreakCooldownMin: Math.max(5, Math.min(180, Number(e.target.value) || 30)) })}
                />
              </div>
            </div>
            <div className="fd-sw-row">
              <div>
                <div className="fd-sw-row-title">During fullscreen games</div>
                <div className="fd-sw-row-sub">Defer waits until exiting gameplay; never steals focus</div>
              </div>
              <div className="fd-sw-seg">
                {(
                  [
                    { id: "defer", label: "Defer" },
                    { id: "compact", label: "Compact" },
                    { id: "allow", label: "Allow" },
                  ] as const
                ).map((opt) => (
                  <button
                    key={opt.id}
                    type="button"
                    className={`fd-sw-seg-btn ${(settings.mascotBreakGamingMode || "defer") === opt.id ? "active" : ""}`}
                    onClick={() => patch({ mascotBreakGamingMode: opt.id })}
                  >
                    {opt.label}
                  </button>
                ))}
              </div>
            </div>
          </div>

          <div className="fd-sw-section-label">Quiet Hours</div>
          <div className="fd-sw-card">
            <div className="fd-sw-row">
              <div>
                <div className="fd-sw-row-title">Enable quiet hours</div>
                <div className="fd-sw-row-sub">Mutes startup welcome and non-urgent reminders</div>
              </div>
              <ToggleControl
                checked={Boolean(settings.mascotQuietHoursEnabled)}
                onChange={(v) => patch({ mascotQuietHoursEnabled: v })}
                ariaLabel="Toggle quiet hours"
              />
            </div>
            <div className="fd-sw-row">
              <div>
                <div className="fd-sw-row-title">Quiet window (24h local hour)</div>
                <div className="fd-sw-row-sub">Supports overnight ranges (e.g. 23 to 7)</div>
              </div>
              <div style={{ display: "flex", gap: 6, alignItems: "center" }}>
                <input
                  type="number" min={0} max={23} className="fd-sw-input" style={{ width: 58 }}
                  aria-label="Quiet start hour"
                  value={settings.mascotQuietStartHour ?? 23}
                  onChange={(e) => patch({ mascotQuietStartHour: Math.max(0, Math.min(23, Number(e.target.value) || 0)) })}
                />
                <span className="fd-sw-row-sub">to</span>
                <input
                  type="number" min={0} max={23} className="fd-sw-input" style={{ width: 58 }}
                  aria-label="Quiet end hour"
                  value={settings.mascotQuietEndHour ?? 7}
                  onChange={(e) => patch({ mascotQuietEndHour: Math.max(0, Math.min(23, Number(e.target.value) || 0)) })}
                />
              </div>
            </div>
          </div>
        </>
      )}

      <ModalDialog
        open={greetingModalOpen}
        title="Custom Welcome Greeting"
        description="Leave blank to keep cycling time-aware greetings automatically."
        onClose={() => setGreetingModalOpen(false)}
        footer={
          <>
            <button
              type="button"
              className="fd-sw-btn"
              onClick={() => {
                setDraftGreeting("");
                patch({ mascotWelcomeCustomGreeting: "" });
                setGreetingModalOpen(false);
              }}
            >
              Use defaults
            </button>
            <button
              type="button"
              className="fd-sw-btn primary"
              onClick={() => {
                patch({ mascotWelcomeCustomGreeting: draftGreeting.trim() });
                setGreetingModalOpen(false);
              }}
            >
              Save greeting
            </button>
          </>
        }
      >
        <div className="fd-sw-modal-field">
          <label className="fd-sw-row-title">Message</label>
          <input
            className="fd-sw-input"
            maxLength={120}
            placeholder="e.g. Hey Bleu, ready to build?"
            value={draftGreeting}
            onChange={(e) => setDraftGreeting(e.target.value)}
          />
          <span className="fd-sw-row-sub">{draftGreeting.length} / 120 characters</span>
        </div>
      </ModalDialog>

      <ConfirmDialog
        open={confirmResetOpen}
        title="Reset Mascot & Personality settings?"
        message="This restores default visibility, personality, welcome, speech bubble, quiet hours, and break reminder settings."
        confirmLabel="Reset defaults"
        onCancel={() => setConfirmResetOpen(false)}
        onConfirm={() => {
          patch(DEFAULT_MASCOT_PATCH);
          setConfirmResetOpen(false);
        }}
      />
    </div>
  );
}
