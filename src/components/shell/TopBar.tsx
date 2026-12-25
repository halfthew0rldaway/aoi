import * as React from "react";
import {
  Bell,
  BellRing,
  Check,
  ChevronDown,
  Code2,
  Database,
  EyeOff,
  Gamepad2,
  Lock,
  Monitor,
  Moon,
  PanelLeft,
  RefreshCw,
  Search,
  Server,
  Shield,
  Sun,
  Volume2,
} from "lucide-react";

import { useTheme, type ThemePreference } from "@/contexts/ThemeContext";

import { Badge } from "@/components/ui/badge";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuLabel,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import {
  Tooltip,
  TooltipContent,
  TooltipTrigger,
} from "@/components/ui/tooltip";
import { getSavedVoiceConfig } from "@/components/chat/useFridayVoice";
import type { ReminderSyncController } from "@/hooks/useReminderSync";
import { nexusApi } from "@/lib/api";
import { livingApi, type MissedSummaryResponse } from "@/lib/livingApi";
import { PROTOCOL_META } from "@/lib/humanize";
import { cn } from "@/lib/utils";
import type {
  ActiveSurface,
  HealthStatus,
  IntelAlertRecord,
  IntelMorningBrief,
  KnowledgeFilter,
  MoodState,
  ProtocolMode,
  ProtocolState,
} from "@/types/nexus";

export interface TopBarIntelSummary {
  learning: boolean;
  percent: number;
  autoScheduler: boolean;
  nodeCount: number;
  guardLevel?: string;
}

export interface TopBarProps {
  health: HealthStatus | null;
  mood?: MoodState | null;
  protocol: ProtocolState;
  activeSurface: ActiveSurface;
  knowledgeFilter?: KnowledgeFilter;
  intelSummary?: TopBarIntelSummary;
  alerts?: IntelAlertRecord[];
  unackedAlertsCount?: number;
  morningBrief?: IntelMorningBrief;
  reminderSync?: ReminderSyncController;
  onAckAlerts?: () => void;
  onRefreshMorningBrief?: () => void;
  sidebarCollapsed?: boolean;
  onToggleSidebar?: () => void;
  onSelectSurface: (s: ActiveSurface) => void;
  onSelectProtocol: (mode: ProtocolMode) => void;
  onOpenCommandPalette: () => void;
  onOpenMobileNav: () => void;
}

const PROTOCOL_ORDER: readonly ProtocolMode[] = [
  "normal",
  "workshop",
  "afterhours",
  "barndoor",
  "ghost",
];

const PROTOCOL_ICONS: Record<ProtocolMode, React.ComponentType<{ className?: string; strokeWidth?: number }>> = {
  normal: Shield,
  workshop: Code2,
  afterhours: Gamepad2,
  barndoor: Lock,
  ghost: EyeOff,
};

const STUDIO_RIBBON_ROUTES: readonly { id: ActiveSurface; label: string; dot: string }[] = [
  { id: "chat", label: "Friday", dot: "bg-[var(--memphis-coral)]" },
  { id: "situation", label: "Situation", dot: "bg-[var(--memphis-teal)]" },
  { id: "reminders", label: "Reminders", dot: "bg-[var(--memphis-mustard)]" },
  { id: "beam", label: "Beam", dot: "bg-[var(--memphis-cobalt)]" },
  { id: "drive", label: "Drive", dot: "bg-[var(--memphis-mustard)]" },
  { id: "intel", label: "Intel", dot: "bg-[var(--memphis-lavender)]" },
  { id: "graph", label: "Graph", dot: "bg-[var(--memphis-teal)]" },
  { id: "vault", label: "Vault", dot: "bg-[var(--memphis-coral)]" },
  { id: "control", label: "Ops", dot: "bg-[var(--memphis-mustard)]" },
  { id: "awareness", label: "Self-Model", dot: "bg-[var(--memphis-cobalt)]" },
];

const SURFACE_TITLES: Record<ActiveSurface, string> = {
  chat: "Friday Main Room",
  situation: "Situation HUD",
  reminders: "Reminder Center",
  intel: "Intel Feed & Autonomous Learning",
  weather: "Global Weather Intelligence Center",
  graph: "Neural Graph",
  council: "Council War Room",
  drive: "Google Drive & Workspace",
  vault: "Credentials Vault",
  beam: "AOI Beam & Autopilot",
  control: "Token Usage & Core Ops Control",
  awareness: "Operational Self-Awareness",
  capabilities: "Capabilities & Plugins",
  bugbounty: "Bug Bounty Research Engine",
};

const SURFACE_SHORT_TITLES: Record<ActiveSurface, string> = {
  chat: "Friday",
  situation: "Situation",
  reminders: "Reminders",
  intel: "Intel Feed",
  weather: "Weather",
  graph: "Neural Graph",
  council: "Council",
  drive: "Drive",
  vault: "Vault",
  beam: "Beam",
  control: "Token & Ops",
  awareness: "Self-Model",
  capabilities: "Capabilities",
  bugbounty: "Bug Bounty",
};

const SURFACE_GROUPS: Record<ActiveSurface, string> = {
  chat: "Workspace",
  situation: "Workspace",
  reminders: "Workspace",
  drive: "Workspace",
  beam: "Workspace",
  intel: "Intelligence",
  weather: "Intelligence",
  graph: "Intelligence",
  council: "Intelligence",
  vault: "Operations",
  control: "Operations",
  awareness: "Operations",
  capabilities: "Operations",
  bugbounty: "Operations",
};

const FILTER_LABELS: Record<KnowledgeFilter, string> = {
  all: "All Memory",
  rules: "Hermes Rules",
  edges: "Causal Matrix",
  skills: "Skills",
  dreams: "Dreams",
  notes: "Notes & Kuliah",
};

export function TopBar({
  health,
  protocol,
  activeSurface,
  knowledgeFilter = "all",
  intelSummary,
  alerts = [],
  unackedAlertsCount = 0,
  morningBrief,
  reminderSync,
  onAckAlerts,
  onRefreshMorningBrief,
  onToggleSidebar,
  onSelectSurface,
  onSelectProtocol,
  onOpenCommandPalette,
  onOpenMobileNav,
}: TopBarProps) {
  const { theme, resolvedTheme, setTheme } = useTheme();
  const [notifPerm, setNotifPerm] = React.useState<string>(() =>
    typeof window !== "undefined" && "Notification" in window
      ? Notification.permission
      : "unsupported",
  );
  const [speakingBrief, setSpeakingBrief] = React.useState(false);
  const [missedSummary, setMissedSummary] = React.useState<MissedSummaryResponse | null>(null);

  // Surface a single grouped "Missed While Away" card when returning after >= 15 min offline
  React.useEffect(() => {
    if (typeof window === "undefined" || (typeof navigator !== "undefined" && /jsdom/i.test(navigator.userAgent))) {
      return;
    }
    const key = "aoi.lastSeenAt.v1";
    const now = Date.now();
    try {
      const prev = Number(window.localStorage.getItem(key) || "0");
      if (prev > 0 && now - prev >= 15 * 60_000) {
        void livingApi
          .getMissedSummary(prev)
          .then((res) => {
            if (res.ok && res.total > 0) setMissedSummary(res);
          })
          .catch(() => {});
      }
      window.localStorage.setItem(key, String(now));
    } catch {
      // ignore storage failures
    }
    const saveSeen = () => {
      try {
        window.localStorage.setItem(key, String(Date.now()));
      } catch {}
    };
    window.addEventListener("pagehide", saveSeen);
    return () => window.removeEventListener("pagehide", saveSeen);
  }, []);

  const handleRequestDesktopNotif = async () => {
    if (typeof window === "undefined" || !("Notification" in window)) return;
    try {
      const res = await Notification.requestPermission();
      setNotifPerm(res);
    } catch {
      // ignore
    }
  };

  const handleSpeakBrief = async () => {
    if (!morningBrief?.spoken_summary || speakingBrief) return;
    setSpeakingBrief(true);
    try {
      const cfg = getSavedVoiceConfig();
      const blob = await nexusApi.synthesizeSpeechBlob(morningBrief.spoken_summary, {
        lang: "en-GB",
        voice_id: "gemini:Aoede",
        rate: cfg.rate,
        response_id: `morning-brief-${morningBrief.generated_at || Date.now()}`,
      });
      const url = URL.createObjectURL(blob);
      const audio = new Audio(url);
      audio.onended = () => {
        URL.revokeObjectURL(url);
        setSpeakingBrief(false);
      };
      audio.onerror = () => {
        URL.revokeObjectURL(url);
        setSpeakingBrief(false);
      };
      await audio.play();
    } catch {
      setSpeakingBrief(false);
    }
  };
  const isLive = health?.mode === "live";
  const currentMeta = PROTOCOL_META[protocol.mode] ?? PROTOCOL_META.normal;
  const ActiveProtocolIcon = PROTOCOL_ICONS[protocol.mode] ?? Shield;
  const surfaceTitle = SURFACE_TITLES[activeSurface];
  const surfaceShortTitle = SURFACE_SHORT_TITLES[activeSurface];
  const surfaceGroup = SURFACE_GROUPS[activeSurface];
  const showFilterCrumb =
    activeSurface === "graph" &&
    knowledgeFilter !== "all";

  return (
    <header className="flex h-14 shrink-0 items-center justify-between gap-2 border-b-2 border-[var(--memphis-ink-border)] bg-[var(--surface-1)] px-2.5 sm:gap-3 sm:px-5">
      {/* Left: Sidebar Trigger + Contextual Breadcrumb */}
      <div className="flex min-w-0 items-center gap-2.5">
        {/* Mobile sheet trigger (44px touch target) */}
        <button
          type="button"
          onClick={onOpenMobileNav}
          aria-label="Open navigation"
          className="inline-flex size-10 shrink-0 items-center justify-center rounded-[6px] border-2 border-[var(--memphis-ink-border)] bg-[var(--surface-2)] text-[var(--text-primary)] shadow-[var(--shadow-memphis-xs)] transition-all duration-100 active:translate-x-[2px] active:translate-y-[2px] active:shadow-none md:hidden"
        >
          <PanelLeft className="size-4" strokeWidth={2} />
        </button>

        {/* Desktop sidebar collapse trigger */}
        <Tooltip>
          <TooltipTrigger asChild>
            <button
              type="button"
              onClick={onToggleSidebar}
              aria-label="Toggle sidebar"
              className="hidden size-8 shrink-0 items-center justify-center rounded-[6px] border-2 border-[var(--memphis-ink-border)] bg-[var(--surface-2)] text-[var(--text-primary)] shadow-[var(--shadow-memphis-xs)] transition-all duration-100 hover:-translate-x-px hover:-translate-y-px active:translate-x-[2px] active:translate-y-[2px] active:shadow-none md:inline-flex"
            >
              <PanelLeft className="size-4" strokeWidth={2} />
            </button>
          </TooltipTrigger>
          <TooltipContent side="bottom">
            Toggle sidebar <span className="ml-1 font-mono text-[11px] text-[var(--text-secondary)]">⌘B</span>
          </TooltipContent>
        </Tooltip>

        <nav
          aria-label="Breadcrumb"
          className="flex min-w-0 items-center gap-2 text-sm xl:hidden"
        >
          <span className="hidden shrink-0 rounded-[4px] border border-[var(--memphis-ink-border)] bg-[var(--memphis-cobalt-bg)] px-1.5 py-0.5 font-mono text-[10px] font-bold uppercase tracking-[0.12em] text-[var(--status-info-text)] lg:inline">
            {surfaceGroup}
          </span>
          <span
            aria-hidden="true"
            className="hidden font-bold text-[var(--memphis-coral)] lg:inline"
          >
            /
          </span>
          <span className="truncate font-display text-sm font-semibold text-[var(--text-primary)] sm:hidden">
            {surfaceShortTitle}
          </span>
          <span className="hidden truncate font-display text-[15px] font-semibold text-[var(--text-primary)] sm:inline">
            {surfaceTitle}
          </span>
          {showFilterCrumb && (
            <>
              <span
                aria-hidden="true"
                className="text-[var(--text-muted)]"
              >
                /
              </span>
              <span className="hidden truncate text-[13px] text-[var(--text-secondary)] sm:inline">
                {FILTER_LABELS[knowledgeFilter]}
              </span>
            </>
          )}
        </nav>

        {/* Horizontal Memphis Studio Workspace Ribbon (Desktop xl+) */}
        <div
          role="tablist"
          aria-label="Workspace studio navigation"
          className="hidden items-center gap-1 xl:flex"
        >
          {STUDIO_RIBBON_ROUTES.map((route) => {
            const active = activeSurface === route.id;
            return (
              <button
                key={route.id}
                type="button"
                role="tab"
                aria-selected={active}
                onClick={() => onSelectSurface(route.id)}
                className={cn(
                  "inline-flex h-8 items-center gap-1.5 rounded-[5px] border-2 px-2.5 font-display text-xs transition-all duration-100",
                  active
                    ? "border-[var(--memphis-ink-border)] bg-[var(--memphis-mustard)] font-bold text-[#171717] shadow-[2px_2px_0_var(--memphis-shadow)]"
                    : "border-transparent font-medium text-[var(--text-secondary)] hover:border-[var(--border-default)] hover:bg-[var(--surface-2)] hover:text-[var(--text-primary)]",
                )}
              >
                <span aria-hidden="true" className={cn("size-1.5 rounded-full", active ? "bg-[#171717]" : route.dot)} />
                <span>{route.label}</span>
              </button>
            );
          })}
        </div>
      </div>

      {/* Right: Live Learning Status Pill, Protocol Selector, Snapshot/Live Badge, Command Palette */}
      <div className="flex shrink-0 items-center gap-1.5 sm:gap-2">
        {intelSummary && (
          <Tooltip>
            <TooltipTrigger asChild>
              <button
                type="button"
                onClick={() => onSelectSurface("intel")}
                aria-label="Open Intel Feed & Learning Status"
                className={cn(
                  "inline-flex h-8 items-center gap-1.5 rounded-[6px] border-2 px-2.5 text-xs font-semibold shadow-[var(--shadow-memphis-xs)] transition-all duration-100 hover:-translate-x-px hover:-translate-y-px active:translate-x-[2px] active:translate-y-[2px] active:shadow-none",
                  intelSummary.learning
                    ? "border-[var(--memphis-ink-border)] bg-[var(--memphis-cobalt)] text-white"
                    : intelSummary.guardLevel === "critical"
                      ? "border-[var(--memphis-ink-border)] bg-[var(--memphis-coral)] text-white"
                      : "border-[var(--memphis-ink-border)] bg-[var(--surface-2)] text-[var(--text-primary)] hover:bg-[var(--surface-3)]",
                )}
              >
                <span
                  aria-hidden="true"
                  className={cn(
                    "size-1.5 rounded-full",
                    intelSummary.learning
                      ? "animate-ping bg-[var(--accent-signal)]"
                      : intelSummary.autoScheduler
                        ? "bg-[var(--accent-signal)]"
                        : "bg-[var(--status-success)]",
                  )}
                />
                <span className="font-mono-tabular">
                  {intelSummary.learning
                    ? `Learning · ${intelSummary.percent}%`
                    : intelSummary.autoScheduler
                      ? `Auto · ${intelSummary.nodeCount}`
                      : `Intel · ${intelSummary.nodeCount}`}
                </span>
              </button>
            </TooltipTrigger>
            <TooltipContent side="bottom">
              {intelSummary.learning
                ? `Friday is actively crawling & learning (${intelSummary.percent}%). Click to view Intel Feed.`
                : `${intelSummary.nodeCount} learned Intel nodes · ${intelSummary.autoScheduler ? "Auto 30m enabled" : "Manual / Standby"}. Click to view Intel Feed.`}
            </TooltipContent>
          </Tooltip>
        )}

        {/* Protocol Mode Dropdown (hidden on narrow mobile, available in mobile Sheet) */}
        <div className="hidden md:block">
          <DropdownMenu>
            <DropdownMenuTrigger asChild>
              <button
                type="button"
                aria-label={`Protocol mode: ${currentMeta.label}`}
                className="inline-flex h-8 items-center gap-2 rounded-[6px] border-2 border-[var(--memphis-ink-border)] bg-[var(--surface-2)] px-2.5 text-[13px] font-semibold text-[var(--text-primary)] shadow-[var(--shadow-memphis-xs)] transition-all duration-100 hover:-translate-x-px hover:-translate-y-px hover:bg-[var(--surface-3)]"
              >
                <ActiveProtocolIcon
                  className="size-3.5 text-[var(--accent-soft)]"
                  strokeWidth={1.5}
                />
                <span>{currentMeta.label}</span>
                <ChevronDown
                  className="size-3.5 text-[var(--text-secondary)]"
                  strokeWidth={1.5}
                />
              </button>
            </DropdownMenuTrigger>
            <DropdownMenuContent align="end" className="w-64">
              <DropdownMenuLabel>Operational Protocol</DropdownMenuLabel>
              <DropdownMenuSeparator />
              {PROTOCOL_ORDER.map((mode) => {
                const meta = PROTOCOL_META[mode];
                const Icon = PROTOCOL_ICONS[mode];
                const isActive = protocol.mode === mode;
                return (
                  <DropdownMenuItem
                    key={mode}
                    onSelect={() => onSelectProtocol(mode)}
                    className={cn(
                      "flex items-start gap-2.5 py-2",
                      isActive && "bg-[var(--surface-3)]",
                    )}
                  >
                    <Icon
                      className={cn(
                        "mt-0.5 size-4 shrink-0",
                        isActive
                          ? "text-[var(--accent-soft)]"
                          : "text-[var(--text-secondary)]",
                      )}
                      strokeWidth={1.5}
                    />
                    <div className="min-w-0 flex-1">
                      <div className="flex items-center justify-between gap-2">
                        <span className="text-[13px] font-medium text-[var(--text-primary)]">
                          {meta.label}
                        </span>
                        {isActive && (
                          <Check
                            className="size-3.5 text-[var(--accent-soft)]"
                            strokeWidth={1.75}
                          />
                        )}
                      </div>
                      <p className="mt-0.5 text-xs leading-snug text-[var(--text-secondary)]">
                        {meta.description}
                      </p>
                    </div>
                  </DropdownMenuItem>
                );
              })}
            </DropdownMenuContent>
          </DropdownMenu>
        </div>

        {/* Data Source Indicator with Tooltip */}
        <div className="hidden sm:block">
          <Tooltip>
            <TooltipTrigger asChild>
              <div>
                <Badge
                  variant={isLive ? "success" : "neutral"}
                  className="h-8 cursor-default px-2.5 text-xs"
                >
                  {isLive ? (
                    <Server className="size-3.5" strokeWidth={1.5} />
                  ) : (
                    <Database className="size-3.5" strokeWidth={1.5} />
                  )}
                  <span>{isLive ? "Live VPS" : "Snapshot"}</span>
                </Badge>
              </div>
            </TooltipTrigger>
            <TooltipContent side="bottom">
              {isLive
                ? `Connected to live VPS workspace (${health?.workspace ?? "VPS"}).`
                : "Read-only local snapshot mode. Changes remain in-memory for this session."}
            </TooltipContent>
          </Tooltip>
        </div>

        {/* Theme Switcher (Dark / Bright / System) */}
        <DropdownMenu>
          <DropdownMenuTrigger asChild>
            <button
              type="button"
              aria-label={`Theme: ${theme === "system" ? `System (${resolvedTheme})` : resolvedTheme === "light" ? "Bright Mode" : "Dark Mode"}`}
              title="Switch appearance (Dark / Bright / System)"
              className="inline-flex h-8 min-w-8 items-center justify-center gap-1.5 rounded-[6px] border-2 border-[var(--memphis-ink-border)] bg-[var(--surface-2)] px-2 font-display text-[var(--text-primary)] shadow-[var(--shadow-memphis-xs)] transition-all duration-100 hover:-translate-x-px hover:-translate-y-px hover:bg-[var(--surface-3)]"
            >
              {resolvedTheme === "light" ? (
                <Sun className="size-3.5 text-[var(--editorial-warm)]" strokeWidth={1.6} />
              ) : (
                <Moon className="size-3.5 text-[var(--accent-soft)]" strokeWidth={1.6} />
              )}
              <span className="hidden text-xs font-medium xl:inline">
                {resolvedTheme === "light" ? "Bright" : "Dark"}
              </span>
            </button>
          </DropdownMenuTrigger>
          <DropdownMenuContent align="end" className="w-44">
            <DropdownMenuLabel>Appearance</DropdownMenuLabel>
            <DropdownMenuSeparator />
            {(
              [
                { id: "light", label: "Bright Mode", icon: Sun },
                { id: "dark", label: "Dark Mode", icon: Moon },
                { id: "system", label: "System", icon: Monitor },
              ] as readonly { id: ThemePreference; label: string; icon: React.ComponentType<{ className?: string; strokeWidth?: number }> }[]
            ).map((opt) => {
              const Icon = opt.icon;
              const isSelected = theme === opt.id;
              return (
                <DropdownMenuItem
                  key={opt.id}
                  onSelect={() => setTheme(opt.id)}
                  className={cn(
                    "flex items-center justify-between gap-2",
                    isSelected && "bg-[var(--surface-3)] font-medium",
                  )}
                >
                  <span className="flex items-center gap-2">
                    <Icon className="size-3.5 text-[var(--text-secondary)]" strokeWidth={1.6} />
                    <span>{opt.label}</span>
                  </span>
                  {isSelected && <Check className="size-3.5 text-[var(--accent-soft)]" strokeWidth={1.8} />}
                </DropdownMenuItem>
              );
            })}
          </DropdownMenuContent>
        </DropdownMenu>

        {/* Morning Brief, Active Reminders & Live Alerts Bell */}
        {(() => {
          const reminderAttentionCount =
            reminderSync?.counts.attention ??
            ((reminderSync?.counts.due ?? 0) + (reminderSync?.counts.overdue ?? 0));
          const totalBellCount = unackedAlertsCount + reminderAttentionCount;
          return (
        <DropdownMenu>
          <DropdownMenuTrigger asChild>
            <button
              type="button"
              aria-label="Notifications & Morning Brief"
              className="relative inline-flex h-8 min-w-8 items-center justify-center rounded-[6px] border-2 border-[var(--memphis-ink-border)] bg-[var(--surface-2)] px-2 text-[var(--text-primary)] shadow-[var(--shadow-memphis-xs)] transition-all duration-100 hover:-translate-x-px hover:-translate-y-px hover:bg-[var(--surface-3)]"
            >
              <Bell className="size-3.5" strokeWidth={2} />
              {totalBellCount > 0 && (
                <span className="ml-1 inline-flex min-w-[18px] items-center justify-center rounded-[4px] border border-[var(--memphis-ink-border)] bg-[var(--memphis-coral)] px-1 font-mono-tabular text-[10px] font-bold text-white">
                  {totalBellCount}
                </span>
              )}
            </button>
          </DropdownMenuTrigger>
          <DropdownMenuContent align="end" className="w-80 p-2">
            {/* Active / Due Canonical Reminders */}
            {missedSummary && missedSummary.total > 0 && (
              <div className="mb-2 rounded-lg border-2 border-[var(--memphis-mustard)] bg-[var(--bg-base)] p-2.5 text-[11px]">
                <div className="flex items-center justify-between gap-2">
                  <span className="font-display font-bold text-[var(--text-primary)]">
                    Missed While Away ({missedSummary.total})
                  </span>
                  <button
                    type="button"
                    onClick={() => setMissedSummary(null)}
                    className="font-mono text-[9.5px] text-[var(--text-muted)] hover:text-[var(--text-primary)]"
                  >
                    Dismiss
                  </button>
                </div>
                <ul className="mt-1.5 space-y-1">
                  {missedSummary.items.slice(0, 3).map((mi) => (
                    <li key={mi.id} className="flex items-center justify-between gap-2">
                      <span className="truncate text-[var(--text-primary)]">{mi.title}</span>
                      <span className="shrink-0 font-mono text-[9px] uppercase text-[var(--text-secondary)]">
                        {mi.lifecycle_state.replace("_", " ")}
                      </span>
                    </li>
                  ))}
                </ul>
              </div>
            )}
            {reminderSync && (
              <div className="mb-1.5">
                <div className="flex items-center justify-between px-1 py-1">
                  <span className="flex items-center gap-1.5 text-xs font-medium text-[var(--text-primary)]">
                    <BellRing className="size-3.5 text-[var(--memphis-mustard)]" />
                    <span>
                      Reminders ({reminderAttentionCount} due)
                    </span>
                  </span>
                  <DropdownMenuItem
                    onSelect={() => onSelectSurface("reminders")}
                    className="h-auto cursor-pointer px-1.5 py-0.5 font-mono text-[10px] font-bold text-[var(--accent-soft)]"
                  >
                    Open Center
                  </DropdownMenuItem>
                </div>
                {(() => {
                  const nowMs = Date.now();
                  const attentionReminders = reminderSync.reminders
                    .filter((r) =>
                      ["due", "notified", "escalating", "notification_pending", "delivery_failed", "partially_delivered"].includes(
                        r.lifecycle_state,
                      ) ||
                      (r.lifecycle_state === "scheduled" && r.scheduled_at_ms !== null && r.scheduled_at_ms <= nowMs),
                    )
                    .slice(0, 4);
                  if (attentionReminders.length === 0) {
                    return (
                      <div className="px-2 py-1.5 text-[11px] text-[var(--text-muted)]">
                        All reminders caught up ({reminderSync.counts.upcoming ?? 0} upcoming).
                      </div>
                    );
                  }
                  return (
                    <div className="max-h-48 space-y-1 overflow-y-auto">
                      {attentionReminders.map((rem) => {
                        const sev = rem.notification_presentation?.severity ?? rem.priority;
                        const sevColor =
                          sev === "critical"
                            ? "#dc2626"
                            : sev === "urgent"
                              ? "var(--memphis-coral)"
                              : sev === "high"
                                ? "var(--memphis-mustard)"
                                : "var(--memphis-cobalt)";
                        return (
                          <div
                            key={rem.id}
                            style={{ borderLeftColor: sevColor }}
                            className="rounded-md border border-l-[3px] border-[var(--memphis-ink-border)] bg-[var(--bg-base)] px-2.5 py-1.5 text-[11px]"
                          >
                            <div className="flex items-center justify-between gap-2">
                              <span className="truncate font-semibold text-[var(--text-primary)]">
                                {rem.title}
                              </span>
                              <span className="shrink-0 font-mono text-[9.5px] uppercase text-[var(--memphis-coral)]">
                                {rem.notification_presentation?.due_label || rem.lifecycle_state.replace("_", " ")}
                              </span>
                            </div>
                            <div className="mt-1 flex flex-wrap items-center gap-1.5">
                              <button
                                type="button"
                                onClick={() => {
                                  void reminderSync.completeReminder(rem.id, true).catch(() => {});
                                }}
                                className="rounded border border-[var(--memphis-ink-border)] bg-[var(--memphis-mint)] px-1.5 py-0.5 font-display text-[10px] font-bold text-[#171717]"
                              >
                                Done
                              </button>
                              <button
                                type="button"
                                onClick={() => {
                                  void reminderSync.ackReminder(rem.id).catch(() => {});
                                }}
                                className="rounded border border-[var(--border-default)] bg-[var(--surface-2)] px-1.5 py-0.5 font-display text-[10px] font-bold text-[var(--text-primary)]"
                              >
                                Ack
                              </button>
                              <button
                                type="button"
                                onClick={() => {
                                  void reminderSync.snoozeReminder(rem.id, 15).catch(() => {});
                                }}
                                className="rounded border border-[var(--border-default)] bg-[var(--surface-2)] px-1.5 py-0.5 font-mono text-[10px] text-[var(--text-primary)]"
                              >
                                +15m
                              </button>
                              <button
                                type="button"
                                onClick={() => {
                                  void reminderSync.dismissReminder(rem.id).catch(() => {});
                                }}
                                className="ml-auto rounded border border-[var(--border-subtle)] px-1.5 py-0.5 font-mono text-[9.5px] text-[var(--text-muted)] hover:text-[var(--text-primary)]"
                              >
                                Dismiss
                              </button>
                            </div>
                          </div>
                        );
                      })}
                    </div>
                  );
                })()}
                <DropdownMenuSeparator />
              </div>
            )}

            <div className="flex items-center justify-between px-1 py-1">
              <span className="flex items-center gap-1.5 text-xs font-medium text-[var(--text-primary)]">
                <Sun className="size-3.5 text-[var(--accent-soft)]" />
                <span>Morning Brief &amp; Alerts</span>
              </span>
              <div className="flex items-center gap-1">
                {onRefreshMorningBrief && (
                  <button
                    type="button"
                    onClick={onRefreshMorningBrief}
                    className="inline-flex h-6 items-center gap-1 rounded border border-[var(--border-subtle)] px-1.5 text-[10px] text-[var(--text-secondary)] hover:text-[var(--text-primary)]"
                  >
                    <RefreshCw className="size-2.5" />
                    <span>Sync</span>
                  </button>
                )}
                {morningBrief?.spoken_summary && (
                  <button
                    type="button"
                    onClick={() => void handleSpeakBrief()}
                    disabled={speakingBrief}
                    className="inline-flex h-6 items-center gap-1 rounded border border-[var(--accent-signal)]/40 bg-[var(--accent-muted)] px-1.5 text-[10px] text-[var(--accent-soft)] disabled:opacity-50"
                  >
                    <Volume2 className="size-2.5" />
                    <span>{speakingBrief ? "Playing" : "Speak"}</span>
                  </button>
                )}
              </div>
            </div>

            {morningBrief && (
              <div className="my-1.5 space-y-1 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-base)] p-2.5 text-[11px]">
                <div className="font-mono text-[10px] text-[var(--text-muted)]">
                  {morningBrief.brief_date} · Guard: {morningBrief.guard_level}
                </div>
                <p className="leading-snug text-[var(--text-primary)]">
                  {morningBrief.weather_summary}
                </p>
                <p className="leading-snug text-[var(--text-secondary)]">
                  {morningBrief.campus_summary}
                </p>
                {morningBrief.overnight_learning?.summary && (
                  <p className="leading-snug text-[var(--accent-soft)]">
                    <span className="font-mono text-[10px] uppercase">Learned: </span>
                    {morningBrief.overnight_learning.summary}
                  </p>
                )}
                {morningBrief.friday_feeling?.note && (
                  <p className="leading-snug text-[var(--text-secondary)]">
                    <span className="font-mono text-[10px] uppercase text-[var(--text-muted)]">
                      Feeling:{" "}
                    </span>
                    {morningBrief.friday_feeling.note}
                  </p>
                )}
              </div>
            )}

            <DropdownMenuSeparator />

            <div className="flex items-center justify-between px-1 py-1">
              <span className="text-[11px] font-medium text-[var(--text-secondary)]">
                Recent Alerts ({alerts.length})
              </span>
              <div className="flex items-center gap-2">
                {notifPerm === "default" && (
                  <button
                    type="button"
                    onClick={() => void handleRequestDesktopNotif()}
                    className="text-[10px] text-[var(--accent-soft)] hover:underline"
                  >
                    Enable OS Push
                  </button>
                )}
                {onAckAlerts && unackedAlertsCount > 0 && (
                  <button
                    type="button"
                    onClick={onAckAlerts}
                    className="text-[10px] text-[var(--text-secondary)] hover:text-[var(--text-primary)]"
                  >
                    Mark Read
                  </button>
                )}
              </div>
            </div>

            {alerts.length === 0 ? (
              <div className="px-2 py-3 text-center text-[11px] text-[var(--text-muted)]">
                No watchlist or brief alerts triggered yet.
              </div>
            ) : (
              <div className="max-h-52 space-y-1 overflow-y-auto">
                {alerts.slice(0, 6).map((al) => (
                  <div
                    key={al.id}
                    className={cn(
                      "rounded-md border px-2.5 py-1.5 text-[11px]",
                      al.acknowledged
                        ? "border-[var(--border-subtle)] bg-[var(--bg-base)]/40 opacity-70"
                        : "border-[var(--accent-signal)]/30 bg-[var(--bg-base)]",
                    )}
                  >
                    <div className="flex items-center justify-between gap-2">
                      <span className="truncate font-medium text-[var(--text-primary)]">
                        {al.title}
                      </span>
                      <span className="shrink-0 font-mono text-[9.5px] text-[var(--text-muted)]">
                        {al.created_at.slice(11, 16)}
                      </span>
                    </div>
                    <p className="mt-0.5 line-clamp-2 text-[var(--text-secondary)]">
                      {al.message}
                    </p>
                  </div>
                ))}
              </div>
            )}
          </DropdownMenuContent>
        </DropdownMenu>
          );
        })()}

        {/* Command Palette Trigger */}
        <button
          type="button"
          onClick={onOpenCommandPalette}
          aria-label="Open command palette"
          className="inline-flex h-10 min-w-10 items-center justify-center gap-2 rounded-[6px] border-2 border-[var(--memphis-ink-border)] bg-[var(--memphis-mustard)] px-2.5 font-display text-[13px] font-bold text-[#17161f] shadow-[var(--shadow-memphis-xs)] transition-all duration-100 hover:-translate-x-px hover:-translate-y-px active:translate-x-[2px] active:translate-y-[2px] active:shadow-none md:h-8 md:min-w-0"
        >
          <Search className="size-4 md:size-3.5" strokeWidth={1.5} />
          <span className="hidden lg:inline">Search</span>
          <kbd className="hidden rounded border border-[var(--border-subtle)] bg-[var(--surface-2)] px-1.5 py-0.5 font-mono-tabular text-[11px] text-[var(--text-secondary)] md:inline">
            ⌘K
          </kbd>
        </button>
      </div>
    </header>
  );
}

export default TopBar;
