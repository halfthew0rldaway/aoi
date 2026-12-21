import * as React from "react";
import {
  AlertTriangle,
  Bell,
  CheckCircle2,
  Clock,
  PhoneCall,
  PhoneOff,
  RefreshCw,
  Save,
  ShieldAlert,
  ShieldCheck,
  Trash2,
} from "lucide-react";

import { ApiAuthError, nexusApi } from "@/lib/api";
import {
  readLocalNotificationMute,
  writeLocalNotificationMute,
} from "@/lib/notificationContract";
import { cn } from "@/lib/utils";
import type {
  CanonicalReminder,
  NotificationSeverity,
  PhoneRingStatusResponse,
  PhoneTestRingResponse,
  ReminderCategorySpec,
  ReminderChannel,
  ReminderPriority,
  ReminderSettings,
} from "@/types/nexus";

export interface ReminderSettingsPanelProps {
  onAuthRequired: () => void;
  onSettingsSaved?: (settings: ReminderSettings) => void;
  onPreviewAlert?: (reminder: CanonicalReminder) => void;
}

const TIMEZONE_OPTIONS = [
  "Asia/Jakarta",
  "Asia/Makassar",
  "Asia/Jayapura",
  "Asia/Singapore",
  "Asia/Tokyo",
  "UTC",
  "Europe/London",
  "America/New_York",
] as const;

const CORE_CHANNELS: readonly { id: ReminderChannel; label: string }[] = [
  { id: "telegram", label: "Telegram" },
  { id: "desktop", label: "Desktop Notch" },
  { id: "web", label: "AOI Web" },
];

const CALL_PRIORITY_OPTIONS: readonly ReminderPriority[] = [
  "critical",
  "urgent",
  "high",
];

const CATEGORY_SWATCH: Record<string, string> = {
  mustard: "bg-[var(--memphis-mustard)] text-[#171717]",
  coral: "bg-[var(--memphis-coral)] text-white",
  cobalt: "bg-[var(--memphis-cobalt)] text-white",
  teal: "bg-[var(--memphis-teal)] text-[#171717]",
  mint: "bg-[var(--memphis-mint)] text-[#171717]",
  lavender: "bg-[var(--memphis-lavender)] text-[#171717]",
};

export function ReminderSettingsPanel({
  onAuthRequired,
  onSettingsSaved,
  onPreviewAlert,
}: ReminderSettingsPanelProps) {
  const [settings, setSettings] = React.useState<ReminderSettings | null>(null);
  const [localMuted, setLocalMuted] = React.useState<boolean>(() => readLocalNotificationMute());
  const [categories, setCategories] = React.useState<ReminderCategorySpec[]>([]);
  const [phoneStatus, setPhoneStatus] = React.useState<PhoneRingStatusResponse | null>(null);
  const [loading, setLoading] = React.useState(true);
  const [saving, setSaving] = React.useState(false);
  const [statusNotice, setStatusNotice] = React.useState<{ tone: "ok" | "error"; text: string } | null>(null);

  // Phone verification state
  const [phoneInput, setPhoneInput] = React.useState("");
  const [consentChecked, setConsentChecked] = React.useState(false);
  const [verificationId, setVerificationId] = React.useState<string | null>(null);
  const [localCodeHint, setLocalCodeHint] = React.useState<string | null>(null);
  const [otpInput, setOtpInput] = React.useState("");
  const [phoneBusy, setPhoneBusy] = React.useState(false);
  const [confirmRevoke, setConfirmRevoke] = React.useState(false);
  const [dirty, setDirty] = React.useState(false);
  const [testRingResult, setTestRingResult] = React.useState<PhoneTestRingResponse | null>(null);

  const patchLocal = (updater: (cur: ReminderSettings) => ReminderSettings) => {
    setSettings((cur) => (cur ? updater(cur) : cur));
    setDirty(true);
  };

  const loadAll = React.useCallback(async () => {
    setLoading(true);
    try {
      const [sRes, cRes, pRes] = await Promise.all([
        nexusApi.fetchReminderSettings(),
        nexusApi.fetchReminderCategories(),
        nexusApi.fetchPhoneRingStatus(),
      ]);
      setSettings(sRes.settings);
      setCategories(cRes.categories);
      setPhoneStatus(pRes);
    } catch (err) {
      if (err instanceof ApiAuthError) {
        onAuthRequired();
      } else {
        setStatusNotice({
          tone: "error",
          text: err instanceof Error ? err.message : "Failed to load reminder settings.",
        });
      }
    } finally {
      setLoading(false);
    }
  }, [onAuthRequired]);

  React.useEffect(() => {
    void loadAll();
  }, [loadAll]);

  const handleSaveSettings = async () => {
    if (!settings) return;
    setSaving(true);
    setStatusNotice(null);
    try {
      const res = await nexusApi.patchReminderSettings({
        timezone: settings.timezone,
        quiet_hours: settings.quiet_hours,
        default_channels: settings.default_channels,
        default_snooze_minutes: settings.default_snooze_minutes,
        retry_max_attempts: settings.retry_max_attempts,
        phone_call_enabled: settings.phone_call_enabled,
        ring_duration_sec: settings.ring_duration_sec,
        max_call_attempts: settings.max_call_attempts,
        retry_interval_sec: settings.retry_interval_sec,
        daily_call_cap: settings.daily_call_cap,
        monthly_call_cap: settings.monthly_call_cap,
        call_quiet_hours_policy: settings.call_quiet_hours_policy,
        allowed_call_priorities: settings.allowed_call_priorities,
        answer_counts_as_ack: settings.answer_counts_as_ack,
        grouping_enabled: settings.grouping_enabled ?? true,
        grouping_window_min: settings.grouping_window_min ?? 5,
        cross_device_dedup_enabled: settings.cross_device_dedup_enabled ?? true,
        notification_animation_enabled: settings.notification_animation_enabled ?? true,
        notch_shake_enabled: settings.notch_shake_enabled ?? true,
        animation_intensity: settings.animation_intensity ?? "balanced",
        sound_enabled: settings.sound_enabled ?? false,
        browser_notifications_enabled: settings.browser_notifications_enabled ?? true,
        desktop_notch_enabled: settings.desktop_notch_enabled ?? true,
        telegram_delivery_enabled: settings.telegram_delivery_enabled ?? true,
        reduced_motion_override: settings.reduced_motion_override ?? "system",
        severity_attention_overrides: settings.severity_attention_overrides ?? {},
      });
      setSettings(res.settings);
      setDirty(false);
      onSettingsSaved?.(res.settings);
      const freshPhone = await nexusApi.fetchPhoneRingStatus();
      setPhoneStatus(freshPhone);
      setStatusNotice({ tone: "ok", text: "Reminder settings saved and synced across platforms." });
    } catch (err) {
      if (err instanceof ApiAuthError) {
        onAuthRequired();
      } else {
        setStatusNotice({
          tone: "error",
          text: err instanceof Error ? err.message : "Failed to save settings.",
        });
      }
    } finally {
      setSaving(false);
    }
  };

  const handleStartVerification = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!phoneInput.trim() || !consentChecked) return;
    setPhoneBusy(true);
    setStatusNotice(null);
    try {
      const res = await nexusApi.startPhoneVerification({
        phone_number: phoneInput.trim(),
        consent_confirmed: consentChecked,
      });
      setVerificationId(res.verification_id);
      setLocalCodeHint(res.verification_code_local ?? null);
      setStatusNotice({
        tone: "ok",
        text: res.delivery.delivered
          ? `Verification code sent to your Telegram for ${res.phone_masked}.`
          : `Verification challenge created for ${res.phone_masked}. Enter the 6-digit code below.`,
      });
    } catch (err) {
      if (err instanceof ApiAuthError) {
        onAuthRequired();
      } else {
        setStatusNotice({
          tone: "error",
          text: err instanceof Error ? err.message : "Failed to start phone verification.",
        });
      }
    } finally {
      setPhoneBusy(false);
    }
  };

  const handleConfirmVerification = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!verificationId || !otpInput.trim()) return;
    setPhoneBusy(true);
    setStatusNotice(null);
    try {
      const res = await nexusApi.confirmPhoneVerification({
        verification_id: verificationId,
        code: otpInput.trim(),
      });
      setVerificationId(null);
      setLocalCodeHint(null);
      setOtpInput("");
      setPhoneInput("");
      await loadAll();
      setStatusNotice({
        tone: "ok",
        text: `Verified ${res.verified_phone_masked}. ${res.next_step}`,
      });
    } catch (err) {
      if (err instanceof ApiAuthError) {
        onAuthRequired();
      } else {
        setStatusNotice({
          tone: "error",
          text: err instanceof Error ? err.message : "Verification code invalid or expired.",
        });
      }
    } finally {
      setPhoneBusy(false);
    }
  };

  const handleRevokePhone = async () => {
    setPhoneBusy(true);
    setStatusNotice(null);
    try {
      await nexusApi.revokeVerifiedPhone();
      setTestRingResult(null);
      await loadAll();
      setStatusNotice({ tone: "ok", text: "Verified phone purged and outbound phone calls disabled." });
    } catch (err) {
      if (err instanceof ApiAuthError) {
        onAuthRequired();
      } else {
        setStatusNotice({
          tone: "error",
          text: err instanceof Error ? err.message : "Failed to revoke phone number.",
        });
      }
    } finally {
      setPhoneBusy(false);
    }
  };

  const handleTestRing = async () => {
    setPhoneBusy(true);
    setStatusNotice(null);
    setTestRingResult(null);
    try {
      const res = await nexusApi.triggerPhoneTestRing(settings?.ring_duration_sec ?? 15);
      setTestRingResult(res);
      const freshPhone = await nexusApi.fetchPhoneRingStatus();
      setPhoneStatus(freshPhone);
    } catch (err) {
      if (err instanceof ApiAuthError) {
        onAuthRequired();
      } else {
        setStatusNotice({
          tone: "error",
          text: err instanceof Error ? err.message : "Test ring request failed.",
        });
      }
    } finally {
      setPhoneBusy(false);
    }
  };

  if (loading && !settings) {
    return (
      <div className="flex flex-1 items-center justify-center p-8 text-sm text-[var(--text-secondary)]">
        <RefreshCw className="mr-2 size-4 animate-spin" />
        Loading reminder settings…
      </div>
    );
  }

  if (!settings) {
    return (
      <div className="flex flex-1 items-center justify-center p-6">
        <div
          role="alert"
          className="max-w-md space-y-3 rounded-[10px] border-2 border-[var(--memphis-ink-border)] bg-[var(--surface-1)] p-5 text-center shadow-[var(--shadow-memphis-sm)]"
        >
          <p className="font-display text-sm font-bold text-[var(--text-primary)]">
            Could not load reminder settings
          </p>
          <p className="text-xs text-[var(--text-secondary)]">
            {statusNotice?.text ?? "Bridge returned an error while loading canonical settings."}
          </p>
          <button
            type="button"
            onClick={() => void loadAll()}
            className="inline-flex h-8 items-center gap-1.5 rounded-[6px] border-2 border-[var(--memphis-ink-border)] bg-[var(--memphis-mustard)] px-3 font-display text-xs font-bold text-[#171717]"
          >
            <RefreshCw className="size-3.5" />
            <span>Retry</span>
          </button>
        </div>
      </div>
    );
  }

  const toggleDefaultChannel = (ch: ReminderChannel) => {
    const exists = settings.default_channels.includes(ch);
    const next = exists
      ? settings.default_channels.filter((c) => c !== ch)
      : [...settings.default_channels, ch];
    if (next.length === 0) return;
    patchLocal((s) => ({ ...s, default_channels: next }));
  };

  const toggleCallPriority = (prio: ReminderPriority) => {
    const exists = settings.allowed_call_priorities.includes(prio);
    const next = exists
      ? settings.allowed_call_priorities.filter((p) => p !== prio)
      : [...settings.allowed_call_priorities, prio];
    if (next.length === 0) return;
    patchLocal((s) => ({ ...s, allowed_call_priorities: next }));
  };

  const tzOptions = TIMEZONE_OPTIONS.includes(settings.timezone as (typeof TIMEZONE_OPTIONS)[number])
    ? [...TIMEZONE_OPTIONS]
    : [settings.timezone, ...TIMEZONE_OPTIONS];
  const canTestRing = Boolean(
    settings.phone_verified && phoneStatus?.provider_configured && phoneStatus?.env_kill_switch_enabled,
  );
  const testRingBlockTitle = !settings.phone_verified
    ? "Verify a destination phone number first"
    : !phoneStatus?.env_kill_switch_enabled
      ? "Blocked by server kill-switch (AOI_TELEPHONY_ENABLED=0)"
      : !phoneStatus?.provider_configured
        ? `Telephony provider unconfigured (${phoneStatus?.provider_issue ?? "missing credentials"})`
        : "Place a bounded short-ring test call";

  return (
    <div className="min-h-0 flex-1 overflow-y-auto p-4 sm:p-5">
      {/* Unified Top Save Bar covering both Schedule & Phone Wake-Up Ring columns */}
      <div className="mb-4 flex flex-wrap items-center justify-between gap-2 rounded-[8px] border-2 border-[var(--memphis-ink-border)] bg-[var(--surface-1)] px-4 py-2.5 shadow-[var(--shadow-memphis-xs)]">
        <div className="text-xs text-[var(--text-secondary)]">
          <span className="font-display font-bold text-[var(--text-primary)]">Canonical Settings</span>
          {" · "}
          {dirty ? (
            <span className="font-mono font-bold text-[var(--memphis-coral)]">Unsaved changes</span>
          ) : (
            <span>Synced across Web, Desktop, Chat, PocketDock &amp; Telegram</span>
          )}
        </div>
        <button
          type="button"
          disabled={saving}
          onClick={() => void handleSaveSettings()}
          className="inline-flex h-8 items-center gap-1.5 rounded-[6px] border-2 border-[var(--memphis-ink-border)] bg-[var(--memphis-mustard)] px-3.5 font-display text-xs font-bold text-[#171717] shadow-[var(--shadow-memphis-xs)] transition-all hover:-translate-x-px hover:-translate-y-px disabled:opacity-50"
        >
          <Save className="size-3.5" />
          <span>{saving ? "Saving…" : "Save Settings"}</span>
        </button>
      </div>

      {statusNotice && (
        <div
          role={statusNotice.tone === "error" ? "alert" : "status"}
          className={cn(
            "mb-4 flex items-center justify-between gap-3 rounded-[8px] border-2 border-[var(--memphis-ink-border)] px-3.5 py-2.5 text-xs font-medium shadow-[var(--shadow-memphis-xs)]",
            statusNotice.tone === "ok"
              ? "bg-[var(--memphis-mint)] text-[#171717]"
              : "bg-[var(--memphis-coral)] text-white",
          )}
        >
          <span>{statusNotice.text}</span>
          <button
            type="button"
            onClick={() => setStatusNotice(null)}
            className="font-mono text-[11px] underline"
          >
            Dismiss
          </button>
        </div>
      )}

      <div className="grid grid-cols-1 gap-5 xl:grid-cols-12">
        {/* Left Column: Core Preferences & Categories */}
        <section className="space-y-5 xl:col-span-6">
          <div className="rounded-[10px] border-2 border-[var(--memphis-ink-border)] bg-[var(--surface-1)] p-4 shadow-[var(--shadow-memphis-sm)]">
            <div className="mb-4 flex items-center justify-between border-b-2 border-[var(--border-subtle)] pb-3">
              <div className="flex items-center gap-2">
                <span className="inline-flex size-7 items-center justify-center rounded-[6px] border-2 border-[var(--memphis-ink-border)] bg-[var(--memphis-teal)] text-[#171717]">
                  <Bell className="size-3.5" strokeWidth={2.2} />
                </span>
                <div>
                  <h2 className="font-display text-sm font-bold text-[var(--text-primary)]">
                    Schedule, Channels &amp; Quiet Hours
                  </h2>
                  <p className="text-xs text-[var(--text-secondary)]">
                    Shared across Web, Desktop, Chat, PocketDock, and Telegram.
                  </p>
                </div>
              </div>
              <button
                type="button"
                disabled={saving}
                onClick={() => void handleSaveSettings()}
                className="inline-flex h-8 items-center gap-1.5 rounded-[6px] border-2 border-[var(--memphis-ink-border)] bg-[var(--memphis-mustard)] px-3 font-display text-xs font-bold text-[#171717] shadow-[var(--shadow-memphis-xs)] transition-all hover:-translate-x-px hover:-translate-y-px disabled:opacity-50"
              >
                <Save className="size-3.5" />
                <span>{saving ? "Saving…" : "Save Settings"}</span>
              </button>
            </div>

            <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
              <label className="block space-y-1.5">
                <span className="font-display text-xs font-semibold text-[var(--text-primary)]">
                  Default Timezone (IANA)
                </span>
                <select
                  aria-label="Default timezone"
                  value={settings.timezone}
                  onChange={(e) =>
                    patchLocal((s) => ({
                      ...s,
                      timezone: e.target.value,
                      quiet_hours: { ...s.quiet_hours, timezone: e.target.value },
                    }))
                  }
                  className="h-9 w-full rounded-[6px] border-2 border-[var(--memphis-ink-border)] bg-[var(--bg-base)] px-2.5 font-mono text-xs text-[var(--text-primary)]"
                >
                  {tzOptions.map((tz) => (
                    <option key={tz} value={tz}>
                      {tz}
                    </option>
                  ))}
                </select>
              </label>

              <label className="block space-y-1.5">
                <span className="font-display text-xs font-semibold text-[var(--text-primary)]">
                  Default Snooze (minutes)
                </span>
                <input
                  type="number"
                  min={1}
                  max={240}
                  aria-label="Default snooze minutes"
                  value={settings.default_snooze_minutes}
                  onChange={(e) =>
                    patchLocal((s) => ({
                      ...s,
                      default_snooze_minutes: Number(e.target.value) || 0,
                    }))
                  }
                  onBlur={() =>
                    patchLocal((s) => ({
                      ...s,
                      default_snooze_minutes: Math.max(1, Math.min(240, Number(s.default_snooze_minutes) || 15)),
                    }))
                  }
                  className="h-9 w-full rounded-[6px] border-2 border-[var(--memphis-ink-border)] bg-[var(--bg-base)] px-2.5 font-mono text-xs text-[var(--text-primary)]"
                />
              </label>
            </div>

            <div className="mt-4 space-y-2">
              <span className="block font-display text-xs font-semibold text-[var(--text-primary)]">
                Default Notification Channels
              </span>
              <div className="flex flex-wrap gap-2">
                {CORE_CHANNELS.map((ch) => {
                  const active = settings.default_channels.includes(ch.id);
                  return (
                    <button
                      key={ch.id}
                      type="button"
                      onClick={() => toggleDefaultChannel(ch.id)}
                      aria-pressed={active}
                      className={cn(
                        "inline-flex h-8 items-center gap-1.5 rounded-[6px] border-2 px-3 font-display text-xs font-semibold transition-all",
                        active
                          ? "border-[var(--memphis-ink-border)] bg-[var(--memphis-cobalt)] text-white shadow-[2px_2px_0_var(--memphis-shadow)]"
                          : "border-[var(--border-default)] bg-[var(--surface-2)] text-[var(--text-secondary)]",
                      )}
                    >
                      <span>{ch.label}</span>
                    </button>
                  );
                })}
              </div>
            </div>

            <div className="mt-4 rounded-[8px] border-2 border-[var(--border-default)] bg-[var(--surface-2)] p-3">
              <div className="flex items-center justify-between gap-2">
                <div className="flex items-center gap-2">
                  <Clock className="size-4 text-[var(--memphis-lavender)]" />
                  <span className="font-display text-xs font-bold text-[var(--text-primary)]">
                    Quiet Hours (Defer Non-Urgent Reminders)
                  </span>
                </div>
                <input
                  type="checkbox"
                  aria-label="Enable quiet hours"
                  checked={settings.quiet_hours.enabled}
                  onChange={(e) =>
                    setSettings({
                      ...settings,
                      quiet_hours: { ...settings.quiet_hours, enabled: e.target.checked },
                    })
                  }
                  className="size-4 accent-[var(--memphis-mustard)]"
                />
              </div>
              <div className="mt-3 grid grid-cols-2 gap-3">
                <label className="block space-y-1">
                  <span className="font-mono text-[10px] uppercase text-[var(--text-secondary)]">Start</span>
                  <input
                    type="time"
                    value={settings.quiet_hours.start}
                    disabled={!settings.quiet_hours.enabled}
                    onChange={(e) =>
                      setSettings({
                        ...settings,
                        quiet_hours: { ...settings.quiet_hours, start: e.target.value },
                      })
                    }
                    className="h-8 w-full rounded-[6px] border-2 border-[var(--memphis-ink-border)] bg-[var(--bg-base)] px-2 font-mono text-xs text-[var(--text-primary)] disabled:opacity-40"
                  />
                </label>
                <label className="block space-y-1">
                  <span className="font-mono text-[10px] uppercase text-[var(--text-secondary)]">End</span>
                  <input
                    type="time"
                    value={settings.quiet_hours.end}
                    disabled={!settings.quiet_hours.enabled}
                    onChange={(e) =>
                      setSettings({
                        ...settings,
                        quiet_hours: { ...settings.quiet_hours, end: e.target.value },
                      })
                    }
                    className="h-8 w-full rounded-[6px] border-2 border-[var(--memphis-ink-border)] bg-[var(--bg-base)] px-2 font-mono text-xs text-[var(--text-primary)] disabled:opacity-40"
                  />
                </label>
              </div>
            </div>

            <div className="mt-4">
              <label className="flex items-center justify-between text-xs">
                <span className="font-display font-semibold text-[var(--text-primary)]">
                  Max Delivery Retries Before Dead-Letter Queue
                </span>
                <input
                  type="number"
                  min={1}
                  max={6}
                  value={settings.retry_max_attempts}
                  onChange={(e) =>
                    patchLocal((s) => ({
                      ...s,
                      retry_max_attempts: Math.max(1, Math.min(6, Number(e.target.value) || 4)),
                    }))
                  }
                  className="h-8 w-20 rounded-[6px] border-2 border-[var(--memphis-ink-border)] bg-[var(--bg-base)] px-2 text-right font-mono text-xs text-[var(--text-primary)]"
                />
              </label>
            </div>

            {/* Phase N5: Smart Notification Grouping & Cross-Device Dedup */}
            <div className="mt-4 space-y-2.5 rounded-[8px] border-2 border-[var(--memphis-ink-border)] bg-[var(--surface-2)] p-3">
              <div className="flex items-center justify-between">
                <div>
                  <div className="font-display text-xs font-bold text-[var(--text-primary)]">
                    Smart Notification Grouping &amp; Cross-Device Dedup
                  </div>
                  <p className="text-[11px] text-[var(--text-secondary)]">
                    Bundles low/normal reminders due close together. High, urgent, critical &amp; wake-up alerts always fire immediately ungrouped.
                  </p>
                </div>
              </div>
              <div className="grid grid-cols-1 gap-2 sm:grid-cols-2 text-xs">
                <label className="flex items-center justify-between rounded-[6px] border border-[var(--memphis-ink-border)]/40 bg-[var(--surface-1)] px-2.5 py-1.5">
                  <span className="font-medium text-[var(--text-primary)]">Group Nearby Low/Normal</span>
                  <input
                    type="checkbox"
                    checked={settings.grouping_enabled ?? true}
                    onChange={(e) => patchLocal((s) => ({ ...s, grouping_enabled: e.target.checked }))}
                  />
                </label>
                <label className="flex items-center justify-between rounded-[6px] border border-[var(--memphis-ink-border)]/40 bg-[var(--surface-1)] px-2.5 py-1.5">
                  <span className="font-medium text-[var(--text-primary)]">Cross-Device Focus Dedup</span>
                  <input
                    type="checkbox"
                    checked={settings.cross_device_dedup_enabled ?? true}
                    onChange={(e) => patchLocal((s) => ({ ...s, cross_device_dedup_enabled: e.target.checked }))}
                  />
                </label>
              </div>
              <label className="flex items-center justify-between text-xs">
                <span className="text-[var(--text-secondary)]">Grouping window (minutes)</span>
                <input
                  type="number"
                  min={1}
                  max={30}
                  disabled={!(settings.grouping_enabled ?? true)}
                  value={settings.grouping_window_min ?? 5}
                  onChange={(e) =>
                    patchLocal((s) => ({
                      ...s,
                      grouping_window_min: Math.max(1, Math.min(30, Number(e.target.value) || 5)),
                    }))
                  }
                  className="h-7 w-20 rounded-[6px] border-2 border-[var(--memphis-ink-border)] bg-[var(--bg-base)] px-2 text-right font-mono text-xs text-[var(--text-primary)] disabled:opacity-40"
                />
              </label>
            </div>
          </div>

          {/* Categories Overview */}
          <div className="rounded-[10px] border-2 border-[var(--memphis-ink-border)] bg-[var(--surface-1)] p-4 shadow-[var(--shadow-memphis-sm)]">
            <h3 className="font-display text-sm font-bold text-[var(--text-primary)]">
              Reminder Categories ({categories.length})
            </h3>
            <p className="mt-0.5 text-xs text-[var(--text-secondary)]">
              Each category applies sensible default priorities and escalation templates without overriding explicit phone opt-in.
            </p>
            <div className="mt-3 flex flex-wrap gap-2">
              {categories.map((cat) => (
                <span
                  key={cat.id}
                  className={cn(
                    "inline-flex items-center gap-1.5 rounded-[5px] border-2 border-[var(--memphis-ink-border)] px-2.5 py-1 font-mono text-[11px] font-bold",
                    CATEGORY_SWATCH[cat.color_token] ?? "bg-[var(--surface-2)] text-[var(--text-primary)]",
                  )}
                >
                  <span>{cat.label}</span>
                  <span className="opacity-75">· {cat.default_priority}</span>
                </span>
              ))}
            </div>
          </div>
        </section>

        {/* Right Column: Automated Phone Wake-Up Ring (Flash / Short-Ring Mode) */}
        <section className="space-y-5 xl:col-span-6">
          <div className="rounded-[10px] border-2 border-[var(--memphis-ink-border)] bg-[var(--surface-1)] p-4 shadow-[var(--shadow-memphis-sm)]">
            <div className="mb-3 flex flex-wrap items-start justify-between gap-2 border-b-2 border-[var(--border-subtle)] pb-3">
              <div className="flex items-center gap-2">
                <span className="inline-flex size-7 items-center justify-center rounded-[6px] border-2 border-[var(--memphis-ink-border)] bg-[var(--memphis-coral)] text-white">
                  <PhoneCall className="size-3.5" strokeWidth={2.2} />
                </span>
                <div>
                  <h2 className="font-display text-sm font-bold text-[var(--text-primary)]">
                    Automated Phone Wake-Up Ring (Flash Mode)
                  </h2>
                  <p className="text-xs text-[var(--text-secondary)]">
                    Normal outbound short ring &amp; auto hang-up. Zero AI voice, zero TTS, zero recording.
                  </p>
                </div>
              </div>
              <span
                className={cn(
                  "inline-flex items-center gap-1 rounded-[4px] border-2 border-[var(--memphis-ink-border)] px-2 py-0.5 font-mono text-[10px] font-bold uppercase",
                  phoneStatus?.ready_to_dial
                    ? "bg-[var(--memphis-mint)] text-[#171717]"
                    : "bg-[var(--surface-2)] text-[var(--text-secondary)]",
                )}
              >
                {phoneStatus?.ready_to_dial ? <ShieldCheck className="size-3" /> : <PhoneOff className="size-3" />}
                <span>{phoneStatus?.ready_to_dial ? "Ready" : "Off / Gated"}</span>
              </span>
            </div>

            {/* Honest Carrier & Billing Note */}
            <div className="mb-4 rounded-[8px] border-2 border-[var(--memphis-ink-border)] bg-[var(--surface-2)] p-3 text-xs leading-relaxed text-[var(--text-secondary)]">
              <div className="mb-1 flex items-center gap-1.5 font-display font-bold text-[var(--text-primary)]">
                <AlertTriangle className="size-3.5 text-[var(--memphis-mustard)]" />
                <span>Indonesian (+62) Carrier &amp; Flash-Ring Reality</span>
              </div>
              <p>
                {phoneStatus?.carrier_limitation_note ??
                  "Places a normal outbound call with zero audio/TTS and cancels after the configured ring duration. Missed-call notifications depend on Indonesian carrier setup and Caller-ID routing."}
              </p>
            </div>

            {/* Provider & Cap Status Row */}
            {phoneStatus && (
              <div className="mb-4 grid grid-cols-2 gap-2 sm:grid-cols-4">
                <div className="rounded-[6px] border-2 border-[var(--border-default)] bg-[var(--bg-base)] p-2">
                  <div className="font-mono text-[10px] uppercase text-[var(--text-muted)]">Provider</div>
                  <div className="mt-0.5 font-mono text-xs font-bold text-[var(--text-primary)]">
                    {phoneStatus.provider} · {phoneStatus.provider_configured ? "Configured" : "Missing Env"}
                  </div>
                </div>
                <div className="rounded-[6px] border-2 border-[var(--border-default)] bg-[var(--bg-base)] p-2">
                  <div className="font-mono text-[10px] uppercase text-[var(--text-muted)]">Kill-Switch</div>
                  <div className="mt-0.5 font-mono text-xs font-bold text-[var(--text-primary)]">
                    {phoneStatus.env_kill_switch_enabled ? "Armed (1)" : "Safe Off (0)"}
                  </div>
                </div>
                <div className="rounded-[6px] border-2 border-[var(--border-default)] bg-[var(--bg-base)] p-2">
                  <div className="font-mono text-[10px] uppercase text-[var(--text-muted)]">Daily Calls</div>
                  <div className="mt-0.5 font-mono text-xs font-bold text-[var(--text-primary)]">
                    {phoneStatus.daily_used} / {phoneStatus.daily_call_cap}
                  </div>
                </div>
                <div className="rounded-[6px] border-2 border-[var(--border-default)] bg-[var(--bg-base)] p-2">
                  <div className="font-mono text-[10px] uppercase text-[var(--text-muted)]">Monthly Calls</div>
                  <div className="mt-0.5 font-mono text-xs font-bold text-[var(--text-primary)]">
                    {phoneStatus.monthly_used} / {phoneStatus.monthly_call_cap}
                  </div>
                </div>
              </div>
            )}

            {/* Verified Number / 2-Step Verification Card */}
            <div className="mb-4 rounded-[8px] border-2 border-[var(--memphis-ink-border)] bg-[var(--bg-base)] p-3">
              {settings.phone_verified && settings.verified_phone_masked ? (
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div className="flex items-center gap-2">
                    <CheckCircle2 className="size-4 text-[var(--memphis-teal)]" />
                    <div>
                      <div className="font-mono text-xs font-bold text-[var(--text-primary)]">
                        Verified Destination: {settings.verified_phone_masked}
                      </div>
                      <div className="text-[11px] text-[var(--text-secondary)]">
                        Encrypted at rest in AOI database · never exposed to LLMs or frontend JS.
                      </div>
                    </div>
                  </div>
                  {confirmRevoke ? (
                    <div role="alertdialog" aria-label="Confirm phone revocation" className="flex items-center gap-1.5">
                      <button
                        type="button"
                        disabled={phoneBusy}
                        onClick={() => {
                          setConfirmRevoke(false);
                          void handleRevokePhone();
                        }}
                        className="inline-flex h-8 items-center rounded-[6px] border-2 border-[var(--memphis-ink-border)] bg-[var(--memphis-coral)] px-2.5 font-display text-xs font-bold text-white disabled:opacity-40"
                      >
                        Confirm Purge
                      </button>
                      <button
                        type="button"
                        onClick={() => setConfirmRevoke(false)}
                        className="inline-flex h-8 items-center rounded-[6px] border-2 border-[var(--border-default)] bg-[var(--surface-2)] px-2 font-display text-xs text-[var(--text-secondary)]"
                      >
                        Keep
                      </button>
                    </div>
                  ) : (
                    <button
                      type="button"
                      disabled={phoneBusy}
                      onClick={() => setConfirmRevoke(true)}
                      className="inline-flex h-8 items-center gap-1 rounded-[6px] border-2 border-[var(--memphis-coral)] bg-transparent px-2.5 font-display text-xs font-semibold text-[var(--memphis-coral)] hover:bg-[var(--memphis-coral)] hover:text-white disabled:opacity-40"
                    >
                      <Trash2 className="size-3.5" />
                      <span>Revoke</span>
                    </button>
                  )}
                </div>
              ) : (
                <div className="space-y-3">
                  <div className="flex items-center gap-1.5 font-display text-xs font-bold text-[var(--text-primary)]">
                    <ShieldAlert className="size-3.5 text-[var(--memphis-coral)]" />
                    <span>Step 1 · Verify Destination Phone Number (+62 / E.164)</span>
                  </div>
                  <form onSubmit={handleStartVerification} className="space-y-2.5">
                    <div className="flex gap-2">
                      <input
                        type="tel"
                        placeholder="+62812xxxxxxx or 0812xxxxxxx"
                        aria-label="Destination phone number"
                        value={phoneInput}
                        onChange={(e) => setPhoneInput(e.target.value)}
                        className="h-9 min-w-0 flex-1 rounded-[6px] border-2 border-[var(--memphis-ink-border)] bg-[var(--surface-1)] px-2.5 font-mono text-xs text-[var(--text-primary)]"
                      />
                      <button
                        type="submit"
                        disabled={phoneBusy || !phoneInput.trim() || !consentChecked}
                        className="inline-flex h-9 shrink-0 items-center rounded-[6px] border-2 border-[var(--memphis-ink-border)] bg-[var(--memphis-cobalt)] px-3 font-display text-xs font-bold text-white shadow-[2px_2px_0_var(--memphis-shadow)] disabled:opacity-40"
                      >
                        Send Code
                      </button>
                    </div>
                    <label className="flex items-start gap-2 text-[11px] text-[var(--text-secondary)]">
                      <input
                        type="checkbox"
                        checked={consentChecked}
                        onChange={(e) => setConsentChecked(e.target.checked)}
                        className="mt-0.5 size-3.5 accent-[var(--memphis-coral)]"
                      />
                      <span>
                        I explicitly opt in and authorize Friday to place short-ring wake-up calls (no audio/TTS/recording) to my personal number.
                      </span>
                    </label>
                  </form>

                  {verificationId && (
                    <form onSubmit={handleConfirmVerification} className="space-y-2 border-t border-[var(--border-subtle)] pt-2.5">
                      <div className="text-[11px] font-medium text-[var(--text-primary)]">
                        Step 2 · Enter 6-Digit Verification Code
                        {localCodeHint && (
                          <span className="ml-2 rounded bg-[var(--memphis-mustard)] px-1.5 py-0.5 font-mono text-[10px] font-bold text-[#171717]">
                            Local Code: {localCodeHint}
                          </span>
                        )}
                      </div>
                      <div className="flex gap-2">
                        <input
                          type="text"
                          inputMode="numeric"
                          placeholder="123456"
                          aria-label="6-digit verification code"
                          value={otpInput}
                          onChange={(e) => setOtpInput(e.target.value.replace(/\D+/g, "").slice(0, 6))}
                          className="h-9 w-36 rounded-[6px] border-2 border-[var(--memphis-ink-border)] bg-[var(--surface-1)] px-2.5 font-mono text-xs tracking-widest text-[var(--text-primary)]"
                        />
                        <button
                          type="submit"
                          disabled={phoneBusy || otpInput.trim().length < 6}
                          className="inline-flex h-9 items-center rounded-[6px] border-2 border-[var(--memphis-ink-border)] bg-[var(--memphis-teal)] px-3 font-display text-xs font-bold text-[#171717] disabled:opacity-40"
                        >
                          Confirm Verify
                        </button>
                      </div>
                    </form>
                  )}
                </div>
              )}
            </div>

            {/* Master Enable Switch & Controls */}
            <div className="space-y-3">
              <label className="flex items-center justify-between rounded-[8px] border-2 border-[var(--memphis-ink-border)] bg-[var(--surface-2)] px-3 py-2.5">
                <div>
                  <div className="font-display text-xs font-bold text-[var(--text-primary)]">
                    Enable Automated Phone Wake-Up Calls
                  </div>
                  <div className="text-[11px] text-[var(--text-secondary)]">
                    {settings.phone_verified
                      ? "Defaults OFF. Only fires for reminders with phone escalation enabled."
                      : "Verify a destination phone number above before enabling."}
                  </div>
                </div>
                <input
                  type="checkbox"
                  aria-label="Enable automated phone wake-up calls"
                  disabled={!settings.phone_verified}
                  checked={settings.phone_call_enabled}
                  onChange={(e) => setSettings({ ...settings, phone_call_enabled: e.target.checked })}
                  className="size-4 accent-[var(--memphis-coral)] disabled:opacity-40"
                />
              </label>

              <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
                <label className="block space-y-1">
                  <div className="flex justify-between text-xs">
                    <span className="font-display font-semibold text-[var(--text-primary)]">Ring Duration</span>
                    <span className="font-mono font-bold text-[var(--memphis-mustard)]">{settings.ring_duration_sec}s</span>
                  </div>
                  <input
                    type="range"
                    min={6}
                    max={30}
                    value={settings.ring_duration_sec}
                    onChange={(e) => setSettings({ ...settings, ring_duration_sec: Number(e.target.value) })}
                    className="w-full accent-[var(--memphis-mustard)]"
                  />
                </label>

                <label className="block space-y-1">
                  <span className="font-display text-xs font-semibold text-[var(--text-primary)]">
                    Quiet-Hours Call Policy
                  </span>
                  <select
                    value={settings.call_quiet_hours_policy}
                    onChange={(e) =>
                      setSettings({
                        ...settings,
                        call_quiet_hours_policy: e.target.value as ReminderSettings["call_quiet_hours_policy"],
                      })
                    }
                    className="h-8 w-full rounded-[6px] border-2 border-[var(--memphis-ink-border)] bg-[var(--bg-base)] px-2 font-mono text-xs text-[var(--text-primary)]"
                  >
                    <option value="block_unless_wakeup">Block unless Wake-Up / Critical</option>
                    <option value="block_all">Block ALL calls during Quiet Hours</option>
                    <option value="allow_urgent">Allow Urgent / Critical / Wake-Up</option>
                  </select>
                </label>

                <label className="block space-y-1">
                  <span className="font-display text-xs font-semibold text-[var(--text-primary)]">
                    Max Call Attempts / Reminder (1–3)
                  </span>
                  <input
                    type="number"
                    min={1}
                    max={3}
                    value={settings.max_call_attempts}
                    onChange={(e) =>
                      setSettings({
                        ...settings,
                        max_call_attempts: Math.max(1, Math.min(3, Number(e.target.value) || 2)),
                      })
                    }
                    className="h-8 w-full rounded-[6px] border-2 border-[var(--memphis-ink-border)] bg-[var(--bg-base)] px-2 font-mono text-xs text-[var(--text-primary)]"
                  />
                </label>

                <label className="block space-y-1">
                  <span className="font-display text-xs font-semibold text-[var(--text-primary)]">
                    Retry Interval (sec, min 120s)
                  </span>
                  <input
                    type="number"
                    min={120}
                    max={3600}
                    step={30}
                    value={settings.retry_interval_sec}
                    onChange={(e) =>
                      patchLocal((s) => ({
                        ...s,
                        retry_interval_sec: Number(e.target.value) || 0,
                      }))
                    }
                    onBlur={() =>
                      patchLocal((s) => ({
                        ...s,
                        retry_interval_sec: Math.max(120, Math.min(3600, Number(s.retry_interval_sec) || 180)),
                      }))
                    }
                    className="h-8 w-full rounded-[6px] border-2 border-[var(--memphis-ink-border)] bg-[var(--bg-base)] px-2 font-mono text-xs text-[var(--text-primary)]"
                  />
                </label>

                <label className="block space-y-1">
                  <span className="font-display text-xs font-semibold text-[var(--text-primary)]">Daily Cap</span>
                  <input
                    type="number"
                    min={1}
                    max={20}
                    value={settings.daily_call_cap}
                    onChange={(e) =>
                      setSettings({
                        ...settings,
                        daily_call_cap: Math.max(1, Math.min(20, Number(e.target.value) || 3)),
                      })
                    }
                    className="h-8 w-full rounded-[6px] border-2 border-[var(--memphis-ink-border)] bg-[var(--bg-base)] px-2 font-mono text-xs text-[var(--text-primary)]"
                  />
                </label>

                <label className="block space-y-1">
                  <span className="font-display text-xs font-semibold text-[var(--text-primary)]">Monthly Cap</span>
                  <input
                    type="number"
                    min={1}
                    max={200}
                    value={settings.monthly_call_cap}
                    onChange={(e) =>
                      setSettings({
                        ...settings,
                        monthly_call_cap: Math.max(1, Math.min(200, Number(e.target.value) || 30)),
                      })
                    }
                    className="h-8 w-full rounded-[6px] border-2 border-[var(--memphis-ink-border)] bg-[var(--bg-base)] px-2 font-mono text-xs text-[var(--text-primary)]"
                  />
                </label>
              </div>

              <div className="flex flex-wrap items-center justify-between gap-2 pt-1">
                <div className="flex flex-wrap items-center gap-1.5">
                  <span className="font-display text-xs font-semibold text-[var(--text-secondary)]">Allowed Priorities:</span>
                  {CALL_PRIORITY_OPTIONS.map((p) => {
                    const active = settings.allowed_call_priorities.includes(p);
                    return (
                      <button
                        key={p}
                        type="button"
                        onClick={() => toggleCallPriority(p)}
                        className={cn(
                          "rounded-[4px] border-2 px-2 py-0.5 font-mono text-[10px] font-bold uppercase",
                          active
                            ? "border-[var(--memphis-ink-border)] bg-[var(--memphis-coral)] text-white"
                            : "border-[var(--border-default)] bg-[var(--surface-2)] text-[var(--text-secondary)]",
                        )}
                      >
                        {p}
                      </button>
                    );
                  })}
                </div>

                <label className="flex items-center gap-1.5 text-xs text-[var(--text-primary)]">
                  <input
                    type="checkbox"
                    checked={settings.answer_counts_as_ack}
                    onChange={(e) => setSettings({ ...settings, answer_counts_as_ack: e.target.checked })}
                    className="size-3.5 accent-[var(--memphis-teal)]"
                  />
                  <span>Answering counts as Ack</span>
                </label>
              </div>

              {/* Test Ring Action */}
              <div className="flex flex-wrap items-center justify-between gap-2 border-t-2 border-[var(--border-subtle)] pt-3">
                <span className="text-[11px] text-[var(--text-secondary)]">
                  Rate-limited (1/min, 3/hr). Requires privileged auth + verified number.
                </span>
                <button
                  type="button"
                  disabled={phoneBusy || !canTestRing}
                  onClick={() => void handleTestRing()}
                  title={testRingBlockTitle}
                  className="inline-flex h-8 items-center gap-1.5 rounded-[6px] border-2 border-[var(--memphis-ink-border)] bg-[var(--memphis-coral)] px-3 font-display text-xs font-bold text-white shadow-[var(--shadow-memphis-xs)] disabled:cursor-not-allowed disabled:opacity-40"
                >
                  <PhoneCall className="size-3.5" />
                  <span>{phoneBusy ? "Calling…" : "Send Test Ring"}</span>
                </button>
              </div>

              {testRingResult && (
                <div
                  role="status"
                  className={cn(
                    "rounded-[8px] border-2 border-[var(--memphis-ink-border)] p-3 font-mono text-[11px]",
                    testRingResult.ok
                      ? "bg-[var(--memphis-mint)] text-[#171717]"
                      : "bg-[var(--surface-2)] text-[var(--text-primary)]",
                  )}
                >
                  <div className="font-bold">
                    Test Ring Result: {testRingResult.status} ({testRingResult.provider})
                    {testRingResult.call_sid ? ` · SID ${testRingResult.call_sid}` : ""}
                  </div>
                  {testRingResult.error && (
                    <div className="mt-1 text-[var(--memphis-coral)]">
                      Reason: {testRingResult.error}
                      {testRingResult.error_detail ? ` — ${testRingResult.error_detail}` : ""}
                    </div>
                  )}
                  <div className="mt-1 opacity-80">
                    Live carrier verified: {testRingResult.live_carrier_verified ? "Yes" : "No (blocked or dry-run)"}
                  </div>
                </div>
              )}
            </div>
          </div>
        </section>

        {/* Global Live Notification Experience & Accessibility */}
        <section className="rounded-[10px] border-2 border-[var(--memphis-ink-border)] bg-[var(--surface-1)] p-4 shadow-[var(--shadow-memphis-sm)]">
          <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
            <div>
              <h3 className="flex items-center gap-1.5 font-display text-sm font-bold text-[var(--text-primary)]">
                <Bell className="size-4 text-[var(--memphis-teal)]" />
                <span>Live Notification Experience &amp; Accessibility</span>
              </h3>
              <p className="mt-0.5 text-[11px] text-[var(--text-secondary)]">
                Global preferences synced across AOI Web and Friday Desktop Notch. Shake is CSS visual motion only (not hardware haptics).
              </p>
            </div>
            <label className="flex items-center gap-1.5 rounded-[6px] border border-[var(--border-default)] bg-[var(--surface-2)] px-2.5 py-1 text-[11px] text-[var(--text-primary)]">
              <input
                type="checkbox"
                checked={localMuted}
                onChange={(e) => {
                  setLocalMuted(e.target.checked);
                  writeLocalNotificationMute(e.target.checked);
                }}
                className="size-3.5 accent-[var(--memphis-coral)]"
              />
              <span>Mute this browser tab</span>
            </label>
          </div>

          <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
            <label className="flex items-center gap-2 rounded-[6px] border border-[var(--border-default)] bg-[var(--bg-base)] px-3 py-2 text-xs text-[var(--text-primary)]">
              <input
                type="checkbox"
                checked={settings.notification_animation_enabled ?? true}
                onChange={(e) =>
                  patchLocal((s) => ({ ...s, notification_animation_enabled: e.target.checked }))
                }
                className="size-3.5 accent-[var(--memphis-teal)]"
              />
              <span>Enable alert animations</span>
            </label>

            <label className="flex items-center gap-2 rounded-[6px] border border-[var(--border-default)] bg-[var(--bg-base)] px-3 py-2 text-xs text-[var(--text-primary)]">
              <input
                type="checkbox"
                checked={settings.notch_shake_enabled ?? true}
                onChange={(e) =>
                  patchLocal((s) => ({ ...s, notch_shake_enabled: e.target.checked }))
                }
                className="size-3.5 accent-[var(--memphis-coral)]"
              />
              <span>Finite shake for urgent/critical</span>
            </label>

            <label className="flex items-center gap-2 rounded-[6px] border border-[var(--border-default)] bg-[var(--bg-base)] px-3 py-2 text-xs text-[var(--text-primary)]">
              <input
                type="checkbox"
                checked={settings.sound_enabled ?? false}
                onChange={(e) =>
                  patchLocal((s) => ({ ...s, sound_enabled: e.target.checked }))
                }
                className="size-3.5 accent-[var(--memphis-mustard)]"
              />
              <span>Opt-in Web Audio chime (default off)</span>
            </label>

            <label className="flex items-center gap-2 rounded-[6px] border border-[var(--border-default)] bg-[var(--bg-base)] px-3 py-2 text-xs text-[var(--text-primary)]">
              <input
                type="checkbox"
                checked={settings.browser_notifications_enabled ?? true}
                onChange={(e) =>
                  patchLocal((s) => ({ ...s, browser_notifications_enabled: e.target.checked }))
                }
                className="size-3.5 accent-[var(--memphis-cobalt)]"
              />
              <span>Browser OS notifications</span>
            </label>

            <label className="flex items-center gap-2 rounded-[6px] border border-[var(--border-default)] bg-[var(--bg-base)] px-3 py-2 text-xs text-[var(--text-primary)]">
              <input
                type="checkbox"
                checked={settings.desktop_notch_enabled ?? true}
                onChange={(e) =>
                  patchLocal((s) => ({ ...s, desktop_notch_enabled: e.target.checked }))
                }
                className="size-3.5 accent-[var(--memphis-cobalt)]"
              />
              <span>Desktop Notch alerts</span>
            </label>

            <label className="flex items-center gap-2 rounded-[6px] border border-[var(--border-default)] bg-[var(--bg-base)] px-3 py-2 text-xs text-[var(--text-primary)]">
              <input
                type="checkbox"
                checked={settings.telegram_delivery_enabled ?? true}
                onChange={(e) =>
                  patchLocal((s) => ({ ...s, telegram_delivery_enabled: e.target.checked }))
                }
                className="size-3.5 accent-[var(--memphis-cobalt)]"
              />
              <span>Telegram delivery &amp; live edits</span>
            </label>
          </div>

          <div className="mt-3 grid gap-3 sm:grid-cols-2">
            <label className="block space-y-1">
              <span className="font-display text-xs font-semibold text-[var(--text-primary)]">
                Motion Intensity
              </span>
              <select
                value={settings.animation_intensity ?? "balanced"}
                onChange={(e) =>
                  patchLocal((s) => ({
                    ...s,
                    animation_intensity: e.target.value as "subtle" | "balanced" | "strong",
                  }))
                }
                className="h-8 w-full rounded-[6px] border-2 border-[var(--memphis-ink-border)] bg-[var(--bg-base)] px-2 text-xs text-[var(--text-primary)]"
              >
                <option value="subtle">Subtle (max 1 shake)</option>
                <option value="balanced">Balanced (1–3 shakes)</option>
                <option value="strong">Strong (2–4 shakes)</option>
              </select>
            </label>

            <label className="block space-y-1">
              <span className="font-display text-xs font-semibold text-[var(--text-primary)]">
                Reduced Motion Preference
              </span>
              <select
                value={settings.reduced_motion_override ?? "system"}
                onChange={(e) =>
                  patchLocal((s) => ({
                    ...s,
                    reduced_motion_override: e.target.value as "system" | "always" | "never",
                  }))
                }
                className="h-8 w-full rounded-[6px] border-2 border-[var(--memphis-ink-border)] bg-[var(--bg-base)] px-2 text-xs text-[var(--text-primary)]"
              >
                <option value="system">Follow system preference</option>
                <option value="always">Always reduce motion</option>
                <option value="never">Allow finite alert motion</option>
              </select>
            </label>
          </div>

          {onPreviewAlert && (
            <div className="mt-3 flex flex-wrap items-center gap-2 border-t border-[var(--border-subtle)] pt-3">
              <span className="font-mono text-[10.5px] font-semibold text-[var(--text-secondary)]">
                Test Live Preview:
              </span>
              {(["normal", "high", "urgent", "critical"] as NotificationSeverity[]).map((sev) => (
                <button
                  key={sev}
                  type="button"
                  onClick={() => {
                    const now = Date.now();
                    onPreviewAlert({
                      id: `preview-${sev}`,
                      task_id: null,
                      event_id: null,
                      scheduled_at_ms: now - (sev === "critical" ? 180_000 : 0),
                      scheduled_at_iso: new Date(now).toISOString(),
                      timezone: settings.timezone,
                      offset_minutes: 0,
                      status: "notified",
                      muted: false,
                      snoozed_until_ms: null,
                      delivery_status: "delivered",
                      created_at_ms: now,
                      updated_at_ms: now,
                      title: `${sev.toUpperCase()} preview reminder`,
                      description: "Sample live notification card using your current motion and accessibility settings.",
                      owner_user_id: "owner",
                      thread_id: null,
                      source_interface: "web",
                      entity_type: null,
                      entity_id: null,
                      reminder_type: sev === "urgent" ? "wake_up" : "one_time",
                      category: "personal",
                      priority: sev === "normal" ? "normal" : sev === "high" ? "high" : sev === "urgent" ? "urgent" : "critical",
                      lifecycle_state: sev === "critical" ? "escalating" : "notified",
                      rrule: null,
                      recurrence_id: null,
                      recurrence_paused: false,
                      exceptions: [],
                      channels: ["web"],
                      escalation_policy: [],
                      allow_phone_call: false,
                      ack_required: sev === "critical" || sev === "urgent",
                      acknowledged_at_ms: null,
                      acknowledged_via: null,
                      completed_at_ms: null,
                      cancelled_at_ms: null,
                      snooze_count: 0,
                      revision: 1,
                      idempotency_key: null,
                      last_synced_at_ms: now,
                      metadata: {},
                    });
                  }}
                  className="rounded-[5px] border border-[var(--memphis-ink-border)] bg-[var(--surface-2)] px-2 py-1 font-mono text-[10px] font-bold uppercase text-[var(--text-primary)] hover:bg-[var(--memphis-mustard)] hover:text-[#171717]"
                >
                  Preview {sev}
                </button>
              ))}
            </div>
          )}
        </section>
      </div>
    </div>
  );
}

export default ReminderSettingsPanel;
