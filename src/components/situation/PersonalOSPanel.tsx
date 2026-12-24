import * as React from "react";
import { Activity, Bell, BookmarkCheck, Compass, ExternalLink, Inbox, Library, Plus, RefreshCw, ShieldCheck, Sparkles, Target } from "lucide-react";

import { AnimatedTabs } from "@/components/ui/animated-tabs";
import { Badge } from "@/components/ui/badge";
import { EditorialSection } from "@/components/ui/editorial-section";
import { KeyValueStrip } from "@/components/ui/key-value-strip";
import { PaginationControls } from "@/components/ui/pagination-controls";
import { ApiAuthError, nexusApi } from "@/lib/api";
import { ArtifactPreviewDrawer } from "@/components/chat/ArtifactPreviewDrawer";
import { toChatArtifactMeta, type StoredArtifactPreview } from "@/components/chat/chat-storage";
import { cn } from "@/lib/utils";
import type {
  AutomationRuleItem,
  PersonalGoalItem,
  PersonalProjectItem,
  ProactiveNotificationItem,
  WorldStateResponse,
  ContentInboxItem,
  PersonalDailyBriefing,
  PersonalOSIntegrationHealth,
  PersonalResearchDossier,
  PersonalTaskSession,
  PersonalTimelineEvent,
  ArtifactRecord,
  WebResearchSessionSummary,
  WebResearchSessionDetail,
} from "@/types/nexus";

export interface PersonalOSPanelProps {
  onAuthRequired: () => void;
  onAskFriday?: import("@/types/nexus").AskFriday;
  onRefreshAll?: () => void;
}

type OsTab = "today" | "world" | "goals" | "proactive" | "inbox" | "library";

const IS_JSDOM =
  typeof navigator !== "undefined" && /jsdom/i.test(navigator.userAgent);

export function PersonalOSPanel({ onAuthRequired, onAskFriday, onRefreshAll }: PersonalOSPanelProps) {
  const [tab, setTab] = React.useState<OsTab>("today");
  const [world, setWorld] = React.useState<WorldStateResponse | null>(null);
  const [goals, setGoals] = React.useState<PersonalGoalItem[]>([]);
  const [projects, setProjects] = React.useState<PersonalProjectItem[]>([]);
  const [notices, setNotices] = React.useState<ProactiveNotificationItem[]>([]);
  const [rules, setRules] = React.useState<AutomationRuleItem[]>([]);
  const [briefing, setBriefing] = React.useState<PersonalDailyBriefing | null>(null);
  const [taskSessions, setTaskSessions] = React.useState<PersonalTaskSession[]>([]);
  const [dossiers, setDossiers] = React.useState<PersonalResearchDossier[]>([]);
  const [timeline, setTimeline] = React.useState<PersonalTimelineEvent[]>([]);
  const [integrationHealth, setIntegrationHealth] = React.useState<PersonalOSIntegrationHealth | null>(null);
  const [inboxItems, setInboxItems] = React.useState<ContentInboxItem[]>([]);
  const [researchSessions, setResearchSessions] = React.useState<WebResearchSessionSummary[]>([]);
  const [researchDetail, setResearchDetail] = React.useState<WebResearchSessionDetail | null>(null);
  const [libraryArtifacts, setLibraryArtifacts] = React.useState<ArtifactRecord[]>([]);
  const [artifactVersions, setArtifactVersions] = React.useState<Record<string, ArtifactRecord[]>>({});
  const [artifactLibraryAvailable, setArtifactLibraryAvailable] = React.useState(true);
  const [previewArtifact, setPreviewArtifact] = React.useState<StoredArtifactPreview | null>(null);
  const [artifactQuery, setArtifactQuery] = React.useState("");
  const [libraryStatus, setLibraryStatus] = React.useState<string | null>(null);
  const [studyTopic, setStudyTopic] = React.useState("");
  const [studyPack, setStudyPack] = React.useState<Awaited<ReturnType<typeof nexusApi.createStudyPack>> | null>(null);
  const [googleUpdates, setGoogleUpdates] = React.useState<Awaited<ReturnType<typeof nexusApi.fetchGoogleUpdates>>>();
  const [routines, setRoutines] = React.useState<Awaited<ReturnType<typeof nexusApi.fetchRoutines>>["routines"]>([]);
  const [routineTitle, setRoutineTitle] = React.useState("");
  const [pairedDevices, setPairedDevices] = React.useState<Awaited<ReturnType<typeof nexusApi.listAuthDevices>>["devices"]>([]);
  const [newDeviceName, setNewDeviceName] = React.useState("PocketDock Android");
  const [newDevicePlatform, setNewDevicePlatform] = React.useState<"android" | "linux_desktop">("android");
  const [pairingSession, setPairingSession] = React.useState<Awaited<ReturnType<typeof nexusApi.startDevicePairing>>["pairing"] | null>(null);
  const [pairingBusy, setPairingBusy] = React.useState(false);
  const [pairingCopied, setPairingCopied] = React.useState(false);
  const [showManualToken, setShowManualToken] = React.useState(false);
  const [mintedTokenPreview, setMintedTokenPreview] = React.useState<string | null>(null);
  const [renamingDeviceId, setRenamingDeviceId] = React.useState<string | null>(null);
  const [renameDeviceDraft, setRenameDeviceDraft] = React.useState("");
  const [integrationStatuses, setIntegrationStatuses] = React.useState<
    Record<string, { name: string; state: string; label: string; optional: boolean; detail: string }>
  >({});
  React.useEffect(() => {
    if (tab !== "today" || IS_JSDOM) return;
    const controller = new AbortController();
    const refresh = () => {
      if (!document.hidden) {
        void nexusApi.fetchGoogleUpdates(controller.signal).then(setGoogleUpdates).catch(() => {});
      }
    };
    refresh();
    const timer = window.setInterval(refresh, 120_000);
    document.addEventListener("visibilitychange", refresh);
    return () => {
      controller.abort();
      window.clearInterval(timer);
      document.removeEventListener("visibilitychange", refresh);
    };
  }, [tab]);
  const [loading, setLoading] = React.useState(false);

  const [goalTitle, setGoalTitle] = React.useState("");
  const [inboxText, setInboxText] = React.useState("");
  const [inboxStatus, setInboxStatus] = React.useState<string | null>(null);
  const [ambientOn, setAmbientOn] = React.useState(false);
  const [goalsPage, setGoalsPage] = React.useState(1);
  const [projectsPage, setProjectsPage] = React.useState(1);
  const [noticesPage, setNoticesPage] = React.useState(1);
  const [rulesPage, setRulesPage] = React.useState(1);

  const loadAll = React.useCallback(async (refreshWorld = false) => {
    if (IS_JSDOM) return;
    setLoading(true);
    try {
      const [ws, gl, pr, no, au, day, sessions, research, events, health, saved, webSessions, artifacts, rtRes, devRes, integRes] = await Promise.all([
        nexusApi.fetchWorldState(refreshWorld), nexusApi.fetchGoals(), nexusApi.fetchProjects(),
        nexusApi.fetchProactive(), nexusApi.fetchOsAutomations(), nexusApi.fetchOsBriefing(),
        nexusApi.fetchOsTaskSessions(), nexusApi.fetchOsDossiers(), nexusApi.fetchOsTimeline(),
        nexusApi.fetchOsHealth(), nexusApi.fetchContentInbox(),
        nexusApi.fetchWebResearchSessions().catch(() => ({ ok: false, sessions: [] as WebResearchSessionSummary[] })),
        nexusApi.fetchArtifactLibrary({ limit: 50 }).catch(() => ({ ok: false, artifacts: [] as ArtifactRecord[], total: 0, limit: 50, offset: 0 })),
        nexusApi.fetchRoutines().catch(() => ({ ok: false, date: "", routines: [], summary: { total: 0, completed_today: 0, rest_today: 0, remaining_today: 0 } })),
        nexusApi.listAuthDevices(false).catch(() => ({ ok: false, devices: [] })),
        nexusApi.fetchIntegrationsStatus().catch(() => ({ ok: false, integrations: {} })),
      ]);
      setWorld(ws);
      setGoals(gl.goals ?? []);
      setProjects(pr.projects ?? []);
      setNotices(no.notifications ?? []);
      setRules(au.rules ?? []);
      setBriefing(day);
      setTaskSessions(sessions.sessions ?? []);
      setDossiers(research.dossiers ?? []);
      setTimeline(events.events ?? []);
      setIntegrationHealth(health);
      setInboxItems(saved.items ?? []);
      setResearchSessions(webSessions.sessions ?? []);
      setLibraryArtifacts(artifacts.artifacts ?? []);
      setArtifactLibraryAvailable(artifacts.ok);
      setRoutines(rtRes.routines ?? []);
      setPairedDevices(devRes.devices ?? []);
      setIntegrationStatuses(integRes.integrations ?? {});
      setAmbientOn((ws.ambient_sessions ?? []).length > 0);
    } catch (err) {
      if (err instanceof ApiAuthError) onAuthRequired();
    } finally {
      setLoading(false);
    }
  }, [onAuthRequired]);

  React.useEffect(() => {
    void loadAll(false);
  }, [loadAll]);

  React.useEffect(() => {
    if (typeof window === "undefined" || IS_JSDOM) return;
    const onSynced = () => void loadAll(false);
    window.addEventListener("aoi-reminders-synced", onSynced);
    return () => window.removeEventListener("aoi-reminders-synced", onSynced);
  }, [loadAll]);

  const handleAddGoal = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!goalTitle.trim()) return;
    try {
      await nexusApi.saveGoal({ title: goalTitle.trim(), priority: 2 });
      setGoalTitle("");
      await loadAll(false);
    } catch (err) {
      if (err instanceof ApiAuthError) onAuthRequired();
    }
  };

  const handleInboxSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!inboxText.trim()) return;
    try {
      const res = await nexusApi.captureContentItem(inboxText.trim(), "web");
      setInboxItems((current) => [res.item, ...current.filter((item) => item.id !== res.item.id)].slice(0, 50));
      setInboxStatus(res.duplicate ? "This item is already in your inbox." : "Saved for review. No task or permanent memory was created.");
      setInboxText("");
    } catch (err) {
      if (err instanceof ApiAuthError) onAuthRequired();
    }
  };

  const handleResolveContent = async (item: ContentInboxItem) => {
    try {
      const result = await nexusApi.resolveContentItem(item.id);
      setInboxItems((current) => current.map((saved) => saved.id === item.id ? result.item : saved));
      setInboxStatus(result.resolution.evidence_completeness === "accessible_text"
        ? "Readable source text is available. External content remains untrusted."
        : result.resolution.evidence_completeness === "metadata_only"
          ? "Only public metadata was available; no media was retrieved."
          : "No public text or metadata was accessible.");
    } catch (err) {
      if (err instanceof ApiAuthError) onAuthRequired();
      else setInboxStatus(err instanceof Error ? err.message : "Content lookup failed.");
    }
  };

  const handleContentDecision = async (
    item: ContentInboxItem,
    action: "keep" | "bookmark" | "discard" | "associate_project" | "create_task" | "add_to_knowledge",
    projectId?: string,
  ) => {
    try {
      const result = await nexusApi.decideContentItem(item.id, action, projectId);
      setInboxItems((current) => action === "discard" ? current.filter((saved) => saved.id !== item.id) : current.map((saved) => saved.id === item.id ? result.item : saved));
      setInboxStatus(action === "discard" ? "Item moved out of the review list." : "Saved decision: " + action.replaceAll("_", " ") + ".");
      if (action === "create_task") {
        onRefreshAll?.();
      }
    } catch (err) {
      if (err instanceof ApiAuthError) onAuthRequired();
      else setInboxStatus(err instanceof Error ? err.message : "Could not update this item.");
    }
  };

  const handleAnalyzeContent = async (item: ContentInboxItem) => {
    if (!onAskFriday) return;
    try {
      let resolution = item.metadata.resolution;
      if (!resolution && item.metadata.original_source_url) {
        const result = await nexusApi.resolveContentItem(item.id);
        resolution = result.resolution;
        setInboxItems((current) => current.map((saved) => saved.id === item.id ? result.item : saved));
      }
      const title = resolution?.title || item.raw_content.split("\n")[0] || "Saved item";
      const evidence = resolution?.text_excerpt || resolution?.caption_or_description ||
        (item.metadata.platform === "user_supplied_text" ? item.raw_content : "");
      const prompt = evidence
        ? ["Explain this saved item using only the accessible evidence below.",
           "Do not claim to have viewed or heard unavailable media; distinguish source statements from verified facts.",
           "", "Title: " + title, "Platform: " + (resolution?.platform || item.metadata.platform || "user supplied"),
           "Evidence: " + evidence].join("\n")
        : "I saved a " + String(item.metadata.platform || "web") + " item titled \"" + title +
          "\". The public resolver found no readable transcript or text, so do not infer its contents. " +
          "Tell me what screenshot, transcript, or excerpt I should provide to analyze it.";
      onAskFriday(prompt);
    } catch (err) {
      if (err instanceof ApiAuthError) onAuthRequired();
      else setInboxStatus(err instanceof Error ? err.message : "Could not prepare this item for Friday.");
    }
  };

  const handleResumeSession = async (id: string) => {
    try {
      const result = await nexusApi.resumeOsTaskSession(id);
      setTaskSessions((current) => current.map((session) => session.id === id ? result.session : session));
    } catch (err) {
      if (err instanceof ApiAuthError) onAuthRequired();
      else setInboxStatus(err instanceof Error ? err.message : "Could not resume this task session.");
    }
  };

  const handleCancelSession = async (id: string) => {
    try {
      const result = await nexusApi.cancelOsTaskSession(id);
      setTaskSessions((current) => current.map((session) => session.id === id ? result.session : session));
    } catch (err) {
      if (err instanceof ApiAuthError) onAuthRequired();
      else setInboxStatus(err instanceof Error ? err.message : "Could not pause this task session.");
    }
  };

  const handleInspectResearch = async (id: string) => {
    try {
      const result = await nexusApi.fetchWebResearchSession(id);
      setResearchDetail(result.session);
      setLibraryStatus(null);
    } catch (err) {
      if (err instanceof ApiAuthError) onAuthRequired();
      else setLibraryStatus(err instanceof Error ? err.message : "Could not load this research session.");
    }
  };

  const handleResumeResearch = async (session: WebResearchSessionSummary) => {
    try {
      await nexusApi.resumeWebResearchSession(session.id);
      setLibraryStatus("Research resumed. Friday is refreshing its sources in the background.");
      setResearchSessions((current) => current.map((saved) => saved.id === session.id
        ? { ...saved, status: "running", stage: "queued" }
        : saved));
    } catch (err) {
      if (err instanceof ApiAuthError) onAuthRequired();
      else setLibraryStatus(err instanceof Error ? err.message : "Could not resume this research session.");
    }
  };

  const handleCancelResearch = async (id: string) => {
    try {
      const result = await nexusApi.cancelWebResearchSession(id);
      setResearchSessions((current) => current.map((saved) => saved.id === id
        ? { ...saved, status: result.status, stage: result.status }
        : saved));
      setLibraryStatus("Research session cancelled.");
    } catch (err) {
      if (err instanceof ApiAuthError) onAuthRequired();
      else setLibraryStatus(err instanceof Error ? err.message : "Could not cancel this research session.");
    }
  };

  const handleShowArtifact = (record: ArtifactRecord) => {
    setPreviewArtifact({ ...toChatArtifactMeta(record), source: "stored" });
  };

  const handleShowArtifactVersions = async (id: string) => {
    try {
      const response = await nexusApi.fetchArtifactVersions(id);
      setArtifactVersions((current) => ({ ...current, [id]: response.artifacts }));
    } catch (err) {
      if (err instanceof ApiAuthError) onAuthRequired();
      else setLibraryStatus(err instanceof Error ? err.message : "Could not load artifact versions.");
    }
  };

  const handleSearchArtifacts = async (event: React.FormEvent) => {
    event.preventDefault();
    try {
      const result = await nexusApi.fetchArtifactLibrary({ query: artifactQuery.trim(), limit: 50 });
      setLibraryArtifacts(result.artifacts);
      setArtifactLibraryAvailable(result.ok);
    } catch (err) {
      if (err instanceof ApiAuthError) onAuthRequired();
      else setLibraryStatus(err instanceof Error ? err.message : "Could not search generated artifacts.");
    }
  };

  const handleCreateStudyPack = async (event: React.FormEvent) => {
    event.preventDefault();
    if (!studyTopic.trim()) return;
    try {
      setStudyPack(await nexusApi.createStudyPack(studyTopic.trim()));
    } catch (err) {
      if (err instanceof ApiAuthError) onAuthRequired();
      else setInboxStatus(err instanceof Error ? err.message : "Study pack generation failed.");
    }
  };

  const handleToggleAmbient = async () => {
    const next = !ambientOn;
    try {
      await nexusApi.setAmbientContext({
        session_id: "web-session",
        device_label: "web-browser",
        opted_in: next,
        context: next ? { surface: "situation", viewport: `${window.innerWidth}x${window.innerHeight}` } : undefined,
      });
      setAmbientOn(next);
      await loadAll(false);
    } catch (err) {
      if (err instanceof ApiAuthError) onAuthRequired();
    }
  };

  const domainEntries = Object.entries(world?.domains ?? {});
  const visibleDeadlines = [...(briefing?.overdue_deadlines ?? []), ...(briefing?.upcoming_deadlines ?? [])];
  const formatDeadline = (value: string) => {
    const date = new Date(value);
    return Number.isNaN(date.getTime()) ? value : new Intl.DateTimeFormat("id-ID", {
      dateStyle: "medium",
      ...(value.length === 10 ? {} : { timeStyle: "short" as const }),
      timeZone: "Asia/Jakarta",
    }).format(date);
  };

  return (
    <section className="surface-card p-4 sm:p-5">
      <div className="flex flex-wrap items-center justify-between gap-3 border-b border-[var(--border-subtle)] pb-3.5">
        <div className="flex items-center gap-2.5">
          <span className="flex size-7 items-center justify-center rounded-lg border border-[var(--border-default)] bg-[var(--surface-2)] text-[var(--editorial-warm)]">
            <Compass className="size-3.5" strokeWidth={1.6} />
          </span>
          <div>
            <h3 className="font-display text-sm font-semibold text-[var(--text-primary)]">
              Personal OS &amp; Situational Engine
            </h3>
            <p className="font-mono text-[10.5px] text-[var(--text-muted)]">
              {domainEntries.length} domains · {goals.length} goals · {projects.length} projects
            </p>
          </div>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <AnimatedTabs
            ariaLabel="Personal OS sections"
            layoutId="personal-os-tab"
            value={tab}
            onChange={setTab}
            items={[
              { id: "today", label: "Today", icon: Activity },
              { id: "world", label: "World State", icon: Compass },
              { id: "goals", label: "Goals & Projects", icon: Target },
              { id: "proactive", label: "Proactive & Rules", icon: Bell },
              { id: "inbox", label: "Inbox & Ambient", icon: Inbox },
              { id: "library", label: "Research & Files", icon: Library },
            ]}
          />

          <button
            type="button"
            onClick={() => void loadAll(true)}
            disabled={loading}
            className="inline-flex h-8 items-center gap-1.5 rounded-lg border border-[var(--border-subtle)] bg-[var(--surface-2)] px-2.5 text-xs text-[var(--text-secondary)] transition-colors hover:border-[var(--border-default)] hover:text-[var(--text-primary)] disabled:opacity-50"
          >
            <RefreshCw className={cn("size-3", loading && "animate-spin")} />
            <span>Sync</span>
          </button>
        </div>
      </div>

      {tab === "today" && (() => {
        const todayLabel = new Intl.DateTimeFormat("en-GB", {
          weekday: "long",
          day: "numeric",
          month: "long",
          timeZone: "Asia/Jakarta",
        }).format(new Date());
        const openTasksCount = briefing?.open_tasks_count ?? 0;
        const reviewCount = inboxItems.filter(
          (item) => item.status === "pending_review" || item.status === "resolved",
        ).length;
        const continuityNote =
          visibleDeadlines.length > 0
            ? `${visibleDeadlines.length} deadline${visibleDeadlines.length === 1 ? "" : "s"} on the radar`
            : openTasksCount > 0
              ? `${openTasksCount} open thread${openTasksCount === 1 ? "" : "s"} in motion`
              : "Clear desk — steady focus";
        return (
        <div className="mt-5 space-y-6">
          {/* Memphis Group 1981 Asymmetric Daily Masthead + Framed KPI Strip */}
          <div className="space-y-4">
            <div className="relative grid grid-cols-1 overflow-hidden rounded-[var(--radius-md)] border-2 border-[var(--memphis-ink-border)] bg-[var(--surface-1)] shadow-[var(--shadow-memphis-md)] sm:grid-cols-12">
              <div className="flex flex-col justify-between gap-2 p-4 sm:col-span-8 sm:px-6 sm:py-5">
                <span className="inline-flex w-fit items-center gap-1.5 rounded-full border-[1.5px] border-[var(--memphis-ink-border)] bg-[var(--memphis-teal-bg)] px-2.5 py-0.5 font-mono text-[10px] font-semibold uppercase tracking-[0.14em] text-[var(--status-success-text)]">
                  DAILY BRIEFING · {continuityNote}
                </span>
                <h4 className="heading-masthead text-[var(--text-primary)]">
                  {todayLabel}
                </h4>
              </div>
              <div className="relative flex items-center justify-end overflow-hidden border-t-2 border-[var(--memphis-ink-border)] bg-[var(--memphis-mustard)]/90 p-4 dark:bg-[var(--surface-2)] sm:col-span-4 sm:border-l-2 sm:border-t-0">
                <div aria-hidden="true" className="memphis-grid-strip absolute inset-x-0 top-0 h-3 border-b-[1.5px] border-[var(--memphis-ink-border)]" />
                <div aria-hidden="true" className="memphis-bacterio pointer-events-none absolute -bottom-2 left-3 h-14 w-24 rounded-[4px] border-[1.5px] border-[var(--memphis-ink-border)] opacity-85 shadow-[3px_3px_0_var(--memphis-teal)]">
                  <span className="absolute -right-2.5 -top-2.5 size-7 rounded-full border-[1.5px] border-[var(--memphis-ink-border)] bg-[var(--memphis-coral)]" />
                </div>
                <span className="relative z-10 mt-2 rounded-[4px] border-[1.5px] border-[var(--memphis-ink-border)] bg-[var(--surface-1)] px-2.5 py-1 font-mono text-[10.5px] font-semibold uppercase tracking-[0.12em] text-[var(--text-primary)] shadow-[var(--shadow-memphis-xs)]">
                  WIB · Asia/Jakarta
                </span>
              </div>
            </div>
            <KeyValueStrip
              items={[
                { label: "Open tasks", value: openTasksCount, tone: openTasksCount > 0 ? "accent" : "default" },
                { label: "Active goals", value: briefing?.active_goals?.length ?? goals.length },
                { label: "Projects", value: briefing?.active_projects?.length ?? projects.length },
                { label: "Inbox review", value: reviewCount, tone: reviewCount > 0 ? "warning" : "default" },
                { label: "Integrations", value: integrationHealth?.overall ?? "nominal", tone: integrationHealth?.overall === "degraded" ? "warning" : "success" },
              ]}
            />
          </div>

          {/* Asymmetric 8/4 Swiss Editorial Workbench */}
          <div className="aoi-grid-12">
            {/* Primary 8-Column Reading & Action Column */}
            <div className="lg:col-span-8 space-y-7 min-w-0">
              <EditorialSection
                index="01"
                title="Daily briefing & deadlines"
                subtitle={briefing?.generated_at ? `Updated ${formatDeadline(briefing.generated_at)}` : "Live synthesis"}
              >
                {briefing?.suppressed ? (
                  <p className="text-xs text-[var(--text-muted)]">Briefing is paused by the current protocol.</p>
                ) : (
                  <div className="space-y-4">
                    <p className="text-xs text-[var(--text-secondary)]">
                      {briefing?.open_tasks_count ?? 0} open tasks across {briefing?.active_projects?.length ?? projects.length} active projects.
                    </p>
                    {(briefing?.top_tasks ?? []).length > 0 && (
                      <ol className="divide-y divide-[var(--border-subtle)] border-t border-[var(--border-subtle)]">
                        {(briefing?.top_tasks ?? []).slice(0, 5).map((task, index) => (
                          <li key={String(index) + "-" + task} className="flex items-baseline gap-3 py-2 text-xs text-[var(--text-primary)]">
                            <span className="font-mono text-[10.5px] tabular-nums text-[var(--text-muted)]">
                              {String(index + 1).padStart(2, "0")}
                            </span>
                            <span>{task}</span>
                          </li>
                        ))}
                      </ol>
                    )}
                    {visibleDeadlines.length > 0 && (
                      <div className="space-y-1.5 border-t border-[var(--border-subtle)] pt-3">
                        <div className="font-mono text-[10px] font-medium uppercase tracking-[0.14em] text-[var(--text-muted)]">
                          Deadlines
                        </div>
                        <div className="divide-y divide-[var(--border-subtle)]">
                          {visibleDeadlines.slice(0, 6).map((deadline, index) => (
                            <div key={deadline.source_type + "-" + deadline.title + "-" + index} className="flex items-center justify-between gap-3 py-2 text-xs">
                              <span className={deadline.overdue ? "font-medium text-rose-400" : "text-[var(--text-primary)]"}>
                                {deadline.overdue ? "Overdue · " : ""}{deadline.title}
                              </span>
                              <span className="shrink-0 font-mono text-[11px] tabular-nums text-[var(--text-muted)]">
                                {formatDeadline(deadline.due_at)}
                              </span>
                            </div>
                          ))}
                        </div>
                      </div>
                    )}
                    {!!briefing?.campus_preparation?.length && (
                      <div className="space-y-2 border-t border-[var(--border-subtle)] pt-3">
                        <h5 className="font-mono text-[10px] font-medium uppercase tracking-[0.14em] text-[var(--text-muted)]">
                          Prepare for upcoming KULON deadlines
                        </h5>
                        <div className="divide-y divide-[var(--border-subtle)]">
                          {briefing.campus_preparation.map((item) => (
                            <div key={item.source_url} className="space-y-1 py-2 text-xs">
                              <a
                                className="break-words font-medium text-[var(--accent-soft)] hover:underline"
                                href={item.source_url}
                                target="_blank"
                                rel="noreferrer"
                              >
                                {item.title}
                              </a>
                              <p className="font-mono text-[11px] text-[var(--text-muted)]">
                                {item.course} · Due {formatDeadline(item.due_at)} · Checked {formatDeadline(item.observed_at)}
                              </p>
                              {onAskFriday && (
                                <button
                                  type="button"
                                  className="text-[11px] font-medium text-[var(--accent-soft)] hover:underline"
                                  onClick={() => onAskFriday(item.suggested_action, {
                                    kind: "kulon_activity", source_id: item.source_url, label: item.title,
                                  })}
                                >
                                  Ask Friday for a checklist
                                </button>
                              )}
                            </div>
                          ))}
                        </div>
                      </div>
                    )}
                  </div>
                )}
              </EditorialSection>

              <EditorialSection
                index="02"
                title="Resumable work"
                subtitle={`${taskSessions.length} saved sessions`}
              >
                {taskSessions.length === 0 ? (
                  <p className="text-xs text-[var(--text-muted)]">No saved task sessions.</p>
                ) : (
                  <div className="divide-y divide-[var(--border-subtle)] border-t border-[var(--border-subtle)]">
                    {taskSessions.slice(0, 5).map((session) => (
                      <div key={session.id} className="flex flex-wrap items-center justify-between gap-2 py-2.5">
                        <div className="min-w-0 flex-1">
                          <div className="flex items-center gap-2">
                            <span className="truncate text-xs font-medium text-[var(--text-primary)]">{session.title}</span>
                            <Badge variant="neutral" className="text-[10px]">{session.status}</Badge>
                          </div>
                          <div className="mt-0.5 font-mono text-[10.5px] tabular-nums text-[var(--text-muted)]">
                            Step {Math.min(session.current_step + 1, session.steps.length)}/{session.steps.length}
                            {session.last_error ? " · " + session.last_error : ""}
                          </div>
                        </div>
                        {session.status !== "completed" && session.status !== "cancelled" && (
                          <div className="flex items-center gap-3">
                            <button type="button" onClick={() => void handleResumeSession(session.id)} className="text-[11px] font-medium text-[var(--accent-soft)] hover:underline">Resume</button>
                            <button type="button" onClick={() => void handleCancelSession(session.id)} className="text-[11px] font-medium text-rose-400 hover:underline">Cancel</button>
                          </div>
                        )}
                      </div>
                    ))}
                  </div>
                )}
              </EditorialSection>

              <EditorialSection
                index="03"
                title="Research dossiers"
                actions={
                  <button type="button" onClick={() => setTab("inbox")} className="text-[11px] font-medium text-[var(--accent-soft)] hover:underline">
                    Review saved content
                  </button>
                }
              >
                {dossiers.length === 0 ? (
                  <p className="text-xs text-[var(--text-muted)]">No research dossiers yet.</p>
                ) : (
                  <div className="divide-y divide-[var(--border-subtle)] border-t border-[var(--border-subtle)]">
                    {dossiers.slice(0, 4).map((dossier) => (
                      <div key={dossier.id} className="py-2.5">
                        <div className="flex items-baseline justify-between gap-2">
                          <span className="text-xs font-medium text-[var(--text-primary)]">{dossier.topic}</span>
                          <span className="shrink-0 font-mono text-[10.5px] tabular-nums text-[var(--text-muted)]">
                            {dossier.sources.length} sources
                          </span>
                        </div>
                        <p className="mt-1 line-clamp-2 text-xs text-[var(--text-secondary)]">{dossier.summary}</p>
                      </div>
                    ))}
                  </div>
                )}
              </EditorialSection>
            </div>

            {/* Secondary 4-Column Telemetry & Utilities Rail */}
            <aside className="lg:col-span-4 space-y-7 min-w-0 lg:border-l lg:border-[var(--border-subtle)] lg:pl-6">
              {googleUpdates && (googleUpdates.statuses.length > 0 || googleUpdates.items.length > 0 || Boolean(googleUpdates.upcoming?.length)) && (
                <section aria-label="Google Workspace updates" className="space-y-2.5">
                  <div className="border-t border-[var(--border-subtle)] pt-3">
                    <h4 className="font-display text-xs font-semibold uppercase tracking-[0.12em] text-[var(--text-primary)]">
                      Google Workspace
                    </h4>
                  </div>
                  <div className="flex flex-wrap gap-x-3 gap-y-1 font-mono text-[10.5px] text-[var(--text-muted)]">
                    {googleUpdates.statuses.map((status) => (
                      <span key={status.account_key + status.service}>
                        {status.account_key === "college_workspace" ? "College" : "Personal"} {status.service === "gmail" ? "Gmail" : status.service === "drive" ? "Drive" : "Calendar"} · {
                          status.error ? "Retry" : status.last_success ? formatDeadline(new Date(status.last_success * 1000).toISOString()) : "Waiting"
                        }
                      </span>
                    ))}
                  </div>
                  <div className="divide-y divide-[var(--border-subtle)]">
                    {googleUpdates.items.slice(0, 4).map((item) => (
                      <a
                        key={item.account_key + item.service + item.source_id}
                        href={item.url}
                        target="_blank"
                        rel="noreferrer"
                        className="flex items-center gap-1.5 py-1.5 text-xs text-[var(--accent-soft)] hover:text-[var(--text-primary)]"
                      >
                        <ExternalLink className="size-3 shrink-0" />
                        <span className="truncate">{item.title}</span>
                      </a>
                    ))}
                    {googleUpdates.upcoming?.slice(0, 3).map((event) => (
                      <div key={event.id} className="flex items-center justify-between gap-2 py-1.5 text-xs">
                        {event.url ? (
                          <a className="truncate text-[var(--accent-soft)] hover:text-[var(--text-primary)]" href={event.url} target="_blank" rel="noreferrer">{event.title}</a>
                        ) : (
                          <span className="truncate text-[var(--text-primary)]">{event.title}</span>
                        )}
                        <span className="shrink-0 font-mono text-[10px] tabular-nums text-[var(--text-muted)]">{formatDeadline(event.start_iso)}</span>
                      </div>
                    ))}
                  </div>
                </section>
              )}

              <EditorialSection
                index="04"
                title="Integration health"
                actions={<Badge variant="neutral" className="text-[10px]">{integrationHealth?.overall ?? "unknown"}</Badge>}
              >
                {(integrationHealth?.checks ?? []).length === 0 ? (
                  <p className="text-xs text-[var(--text-muted)]">No integration status is available.</p>
                ) : (
                  <dl className="divide-y divide-[var(--border-subtle)]">
                    {integrationHealth?.checks.map((check) => (
                      <div key={check.id} className="flex items-start justify-between gap-3 py-2 text-xs">
                        <dt className="font-medium text-[var(--text-primary)]">{check.id.replaceAll("_", " ")}</dt>
                        <dd className="text-right font-mono text-[10.5px] text-[var(--text-muted)]">{check.status}: {check.details}</dd>
                      </div>
                    ))}
                  </dl>
                )}
              </EditorialSection>

              <EditorialSection index="05" title="Routines & Companion Devices">
                <div className="space-y-3">
                  <form
                    onSubmit={(e) => {
                      e.preventDefault();
                      const clean = routineTitle.trim();
                      if (!clean) return;
                      setRoutineTitle("");
                      void nexusApi.createRoutine({ title: clean, schedule_type: "daily" }).then(() => loadAll(false)).catch(() => {});
                    }}
                    className="flex gap-2"
                  >
                    <input
                      value={routineTitle}
                      onChange={(e) => setRoutineTitle(e.target.value)}
                      placeholder="Add daily routine…"
                      aria-label="New routine title"
                      className="h-8 min-w-0 flex-1 rounded-md border border-[var(--border-subtle)] bg-[var(--surface-1)] px-2.5 text-xs text-[var(--text-primary)]"
                    />
                    <button
                      type="submit"
                      className="inline-flex h-8 items-center rounded-md border border-[var(--border-default)] bg-[var(--surface-2)] px-2.5 text-xs font-medium text-[var(--text-primary)] hover:bg-[var(--surface-hover)]"
                    >
                      Add
                    </button>
                  </form>
                  {routines.length > 0 && (
                    <div className="divide-y divide-[var(--border-subtle)] border-t border-[var(--border-subtle)]">
                      {routines.slice(0, 5).map((r) => (
                        <div key={r.id} className="flex items-center justify-between gap-2 py-2 text-xs">
                          <div className="min-w-0">
                            <div className="truncate font-medium text-[var(--text-primary)]">{r.title}</div>
                            <div className="font-mono text-[10px] text-[var(--text-muted)]">
                              {r.streak_days}d streak · {r.today_status}
                            </div>
                          </div>
                          <div className="flex items-center gap-1.5">
                            <button
                              type="button"
                              onClick={() => void nexusApi.checkinRoutine(r.id, r.today_status === "completed" ? "undo" : "completed").then(() => loadAll(false))}
                              className="rounded border border-[var(--border-default)] px-2 py-0.5 text-[11px] text-[var(--status-success-text)] hover:bg-[var(--surface-hover)]"
                            >
                              {r.today_status === "completed" ? "Undo" : "Done"}
                            </button>
                            <button
                              type="button"
                              onClick={() => void nexusApi.checkinRoutine(r.id, r.today_status === "skipped_rest" ? "undo" : "skipped_rest").then(() => loadAll(false))}
                              className="rounded border border-[var(--border-subtle)] px-2 py-0.5 text-[11px] text-[var(--text-secondary)] hover:bg-[var(--surface-hover)]"
                            >
                              Rest
                            </button>
                          </div>
                        </div>
                      ))}
                    </div>
                  )}

                  <div className="border-t border-[var(--border-subtle)] pt-3">
                    <div className="mb-1.5 flex items-center justify-between gap-2">
                      <span className="text-[11px] font-medium text-[var(--text-primary)]">
                        Paired PocketDock Devices ({pairedDevices.length})
                      </span>
                      <button
                        type="button"
                        disabled={pairingBusy}
                        onClick={() => {
                          setPairingBusy(true);
                          setPairingCopied(false);
                          void nexusApi
                            .startDevicePairing({
                              device_name: newDeviceName.trim() || undefined,
                              platform: newDevicePlatform,
                            })
                            .then((res) => {
                              setPairingSession(res.pairing);
                            })
                            .catch(() => {})
                            .finally(() => setPairingBusy(false));
                        }}
                        className="inline-flex h-7 items-center rounded-md border border-[var(--accent-signal)]/40 bg-[var(--accent-signal)]/15 px-2.5 text-[11px] font-medium text-[var(--accent-soft)] hover:bg-[var(--accent-signal)]/25 disabled:opacity-50"
                      >
                        {pairingBusy ? "Generating…" : pairingSession ? "New Pairing Code" : "Pair a new device"}
                      </button>
                    </div>

                    <div className="mb-2 flex gap-1.5">
                      <input
                        value={newDeviceName}
                        onChange={(e) => setNewDeviceName(e.target.value)}
                        placeholder="Device label…"
                        aria-label="Companion device label"
                        className="h-7 min-w-0 flex-1 rounded-md border border-[var(--border-subtle)] bg-[var(--surface-1)] px-2 text-[11px] text-[var(--text-primary)]"
                      />
                      <select
                        value={newDevicePlatform}
                        onChange={(e) => setNewDevicePlatform(e.target.value as "android" | "linux_desktop")}
                        aria-label="Companion platform"
                        className="h-7 rounded-md border border-[var(--border-subtle)] bg-[var(--surface-1)] px-1.5 text-[11px] text-[var(--text-secondary)]"
                      >
                        <option value="android">Android</option>
                        <option value="linux_desktop">Desktop</option>
                      </select>
                    </div>

                    {pairingSession && (
                      <div className="mb-2.5 rounded-md border border-[var(--border-default)] bg-[var(--surface-1)] p-2.5">
                        <div className="flex items-start gap-3">
                          {pairingSession.qr_svg && (
                            <img
                              src={`data:image/svg+xml;utf8,${encodeURIComponent(pairingSession.qr_svg)}`}
                              alt="PocketDock device pairing QR code"
                              className="size-24 shrink-0 rounded border border-[var(--border-subtle)] bg-[#FFFDF7] p-1"
                            />
                          )}
                          <div className="min-w-0 flex-1 space-y-1.5">
                            <div className="text-[10px] uppercase tracking-wider text-[var(--text-muted)]">
                              Single-use code · expires in {Math.round(pairingSession.ttl_seconds / 60)}m
                            </div>
                            <div className="font-mono text-sm font-semibold tracking-wider text-[var(--text-primary)]">
                              {pairingSession.pairing_code}
                            </div>
                            <div className="flex flex-wrap gap-1.5">
                              <button
                                type="button"
                                onClick={() => {
                                  void navigator.clipboard?.writeText(pairingSession.pairing_uri);
                                  setPairingCopied(true);
                                }}
                                className="rounded border border-[var(--border-default)] px-2 py-0.5 text-[10.5px] text-[var(--text-primary)] hover:bg-[var(--surface-hover)]"
                              >
                                {pairingCopied ? "Link Copied" : "Copy Pairing Link"}
                              </button>
                              <button
                                type="button"
                                onClick={() => setPairingSession(null)}
                                className="rounded px-1.5 py-0.5 text-[10.5px] text-[var(--text-muted)] hover:text-[var(--text-primary)]"
                              >
                                Dismiss
                              </button>
                            </div>
                          </div>
                        </div>
                      </div>
                    )}

                    {pairedDevices.length > 0 && (
                      <div className="mt-1 divide-y divide-[var(--border-subtle)]">
                        {pairedDevices.slice(0, 6).map((dev) => (
                          <div key={dev.id} className="py-1.5 text-[11px]">
                            {renamingDeviceId === dev.id ? (
                              <form
                                onSubmit={(e) => {
                                  e.preventDefault();
                                  const next = renameDeviceDraft.trim();
                                  if (next.length < 2) return;
                                  void nexusApi.renameAuthDevice(dev.id, next).then(() => {
                                    setRenamingDeviceId(null);
                                    void loadAll(false);
                                  });
                                }}
                                className="flex items-center gap-1.5"
                              >
                                <input
                                  value={renameDeviceDraft}
                                  onChange={(e) => setRenameDeviceDraft(e.target.value)}
                                  className="h-6 min-w-0 flex-1 rounded border border-[var(--border-default)] bg-[var(--surface-1)] px-1.5 text-[11px]"
                                />
                                <button type="submit" className="text-[10.5px] text-[var(--accent-soft)]">Save</button>
                                <button type="button" onClick={() => setRenamingDeviceId(null)} className="text-[10.5px] text-[var(--text-muted)]">Cancel</button>
                              </form>
                            ) : (
                              <div className="flex items-center justify-between gap-2">
                                <div className="min-w-0">
                                  <div className="truncate font-medium text-[var(--text-primary)]">
                                    {dev.device_name} <span className="font-normal text-[var(--text-muted)]">({dev.platform})</span>
                                  </div>
                                  <div className="font-mono text-[10px] text-[var(--text-muted)]">
                                    {dev.connection_status ?? "active"}
                                    {dev.last_sync_at_ms
                                      ? ` · synced ${new Date(dev.last_sync_at_ms).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })}`
                                      : dev.last_used_at_ms
                                        ? ` · seen ${new Date(dev.last_used_at_ms).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })}`
                                        : " · awaiting first sync"}
                                  </div>
                                </div>
                                <div className="flex shrink-0 items-center gap-2">
                                  <button
                                    type="button"
                                    onClick={() => {
                                      setRenamingDeviceId(dev.id);
                                      setRenameDeviceDraft(dev.device_name);
                                    }}
                                    className="text-[var(--text-secondary)] hover:underline"
                                  >
                                    Rename
                                  </button>
                                  <button
                                    type="button"
                                    onClick={() => void nexusApi.revokeAuthDevice(dev.id).then(() => loadAll(false))}
                                    className="text-[var(--status-danger-text)] hover:underline"
                                  >
                                    Revoke
                                  </button>
                                </div>
                              </div>
                            )}
                          </div>
                        ))}
                      </div>
                    )}

                    <div className="mt-2">
                      <button
                        type="button"
                        onClick={() => setShowManualToken((v) => !v)}
                        className="text-[10.5px] text-[var(--text-muted)] hover:text-[var(--text-secondary)]"
                      >
                        {showManualToken ? "Hide manual token fallback" : "Need manual token fallback?"}
                      </button>
                      {showManualToken && (
                        <div className="mt-1.5 space-y-1.5">
                          <button
                            type="button"
                            onClick={() => {
                              const name = newDeviceName.trim() || "PocketDock Companion";
                              void nexusApi.mintAuthDevice({ device_name: name, platform: newDevicePlatform }).then((res) => {
                                setMintedTokenPreview(res.device.token);
                                void loadAll(false);
                              }).catch(() => {});
                            }}
                            className="inline-flex h-7 items-center rounded border border-[var(--border-default)] px-2 text-[10.5px] text-[var(--text-primary)] hover:bg-[var(--surface-hover)]"
                          >
                            Mint Single-Device Token
                          </button>
                          {mintedTokenPreview && (
                            <div className="rounded-md border border-[var(--status-warning)]/40 bg-[var(--status-warning-bg)] p-2 font-mono text-[10.5px] text-[var(--text-primary)] break-all">
                              Copy once to PocketDock Settings: {mintedTokenPreview}
                            </div>
                          )}
                        </div>
                      )}
                    </div>

                    {Object.keys(integrationStatuses).length > 0 && (
                      <div className="mt-3 border-t border-[var(--border-subtle)] pt-2.5">
                        <div className="mb-1 text-[10.5px] font-medium text-[var(--text-secondary)]">Integration Status</div>
                        <div className="space-y-1">
                          {Object.entries(integrationStatuses).map(([key, st]) => (
                            <div key={key} className="flex items-center justify-between gap-2 text-[10.5px]">
                              <span className="text-[var(--text-secondary)]">{st.name}</span>
                              <span
                                className={
                                  st.state === "native_available" || st.state === "connected_verified"
                                    ? "font-mono text-[var(--status-success-text)]"
                                    : "font-mono text-[var(--text-muted)]"
                                }
                              >
                                {st.label}
                              </span>
                            </div>
                          ))}
                        </div>
                      </div>
                    )}
                  </div>
                </div>
              </EditorialSection>

              <EditorialSection index="05" title="Recent activity">
                {timeline.length === 0 ? (
                  <p className="text-xs text-[var(--text-muted)]">No recent activity.</p>
                ) : (
                  <div className="divide-y divide-[var(--border-subtle)]">
                    {timeline.slice(0, 6).map((event) => (
                      <div key={event.id} className="py-2">
                        <div className="text-xs text-[var(--text-primary)]">{event.title}</div>
                        {event.details && <p className="mt-0.5 text-[11px] text-[var(--text-muted)]">{event.details}</p>}
                      </div>
                    ))}
                  </div>
                )}
              </EditorialSection>

              <EditorialSection index="06" title="Study pack">
                <form onSubmit={(event) => void handleCreateStudyPack(event)} className="flex gap-2">
                  <input
                    value={studyTopic}
                    onChange={(event) => setStudyTopic(event.target.value)}
                    placeholder="Topic to review"
                    className="h-8 min-w-0 flex-1 rounded-md border border-[var(--border-subtle)] bg-[var(--surface-1)] px-2.5 text-xs text-[var(--text-primary)]"
                  />
                  <button
                    type="submit"
                    className="inline-flex h-8 items-center gap-1 rounded-md border border-[var(--accent-signal)]/40 bg-[var(--accent-signal)]/15 px-2.5 text-xs text-[var(--accent-soft)]"
                  >
                    <Sparkles className="size-3.5" />Generate
                  </button>
                </form>
                {studyPack && (
                  <div className="mt-3 space-y-2">
                    <div className="font-mono text-[10.5px] text-[var(--text-muted)]">
                      Grounded in {studyPack.grounded_notes_count} notes
                    </div>
                    <div className="divide-y divide-[var(--border-subtle)] border-t border-[var(--border-subtle)]">
                      {studyPack.items.slice(0, 4).map((card, index) => (
                        <div key={String(index) + "-" + card.prompt} className="py-2">
                          <div className="text-xs font-medium text-[var(--text-primary)]">{card.prompt}</div>
                          <div className="mt-0.5 text-[11px] text-[var(--text-muted)]">{card.hint}</div>
                        </div>
                      ))}
                    </div>
                  </div>
                )}
              </EditorialSection>
            </aside>
          </div>
        </div>
        );
      })()}

      {tab === "world" && (
        <div className="mt-3 grid grid-cols-1 gap-2.5 md:grid-cols-2 xl:grid-cols-3">
          {domainEntries.length === 0 ? (
            <p className="text-xs text-[var(--text-muted)]">
              No world state snapshots yet. Click Sync to refresh live domains.
            </p>
          ) : (
            domainEntries.map(([dom, keys]) => (
              <div
                key={dom}
                className="rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-elevated)] p-3"
              >
                <div className="mb-1.5 flex items-center justify-between">
                  <span className="text-xs font-semibold uppercase tracking-wider text-[var(--text-primary)]">
                    {dom}
                  </span>
                  <Badge variant="neutral" className="text-[10px]">
                    {Object.keys(keys).length} keys
                  </Badge>
                </div>
                <div className="space-y-1.5">
                  {Object.entries(keys).slice(0, 3).map(([k, entry]) => (
                    <div key={k} className="text-[11px] text-[var(--text-secondary)]">
                      <div className="flex items-center justify-between gap-1">
                        <span className="font-mono text-[var(--text-primary)]">{k}</span>
                        <span className="text-[10px] text-[var(--text-muted)]">
                          {entry.state_kind} · {entry.freshness}
                        </span>
                      </div>
                    </div>
                  ))}
                </div>
              </div>
            ))
          )}
        </div>
      )}

      {tab === "goals" && (
        <div className="mt-3 space-y-3">
          <form onSubmit={(e) => void handleAddGoal(e)} className="flex gap-2">
            <input
              type="text"
              value={goalTitle}
              onChange={(e) => setGoalTitle(e.target.value)}
              placeholder="Add active goal (e.g. Finish distributed systems assignment)..."
              className="h-8 flex-1 rounded-md border border-[var(--border-subtle)] bg-[var(--bg-elevated)] px-2.5 text-xs text-[var(--text-primary)] placeholder:text-[var(--text-muted)]"
            />
            <button
              type="submit"
              className="inline-flex h-8 items-center gap-1 rounded-md border border-[var(--accent-signal)]/40 bg-[var(--accent-signal)]/15 px-3 text-xs font-medium text-[var(--accent-soft)]"
            >
              <Plus className="size-3.5" />
              <span>Add Goal</span>
            </button>
          </form>

          <div className="grid grid-cols-1 gap-3 md:grid-cols-2">
            <div className="space-y-2">
              <div className="text-xs font-medium text-[var(--text-secondary)]">Active Goals ({goals.length})</div>
              {goals.slice((goalsPage - 1) * 5, goalsPage * 5).map((g) => (
                <div key={g.id} className="rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-elevated)] p-2.5 text-xs">
                  <div className="flex items-center justify-between">
                    <span className="font-medium text-[var(--text-primary)]">{g.title}</span>
                    <Badge variant="neutral" className="text-[10px]">P{g.priority} · {g.progress_pct}%</Badge>
                  </div>
                </div>
              ))}
              <PaginationControls page={goalsPage} pageSize={5} totalItems={goals.length} onPageChange={setGoalsPage} itemLabel="goals" />
            </div>
            <div className="space-y-2">
              <div className="text-xs font-medium text-[var(--text-secondary)]">Tracked Projects ({projects.length})</div>
              {projects.slice((projectsPage - 1) * 5, projectsPage * 5).map((p) => (
                <div key={p.id} className="rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-elevated)] p-2.5 text-xs">
                  <div className="flex items-center justify-between">
                    <span className="font-medium text-[var(--text-primary)]">{p.name}</span>
                    <Badge variant="neutral" className="text-[10px]">{p.branch || p.status}</Badge>
                  </div>
                  {p.summary && <p className="mt-1 text-[11px] text-[var(--text-muted)]">{p.summary}</p>}
                </div>
              ))}
              <PaginationControls page={projectsPage} pageSize={5} totalItems={projects.length} onPageChange={setProjectsPage} itemLabel="projects" />
            </div>
          </div>
        </div>
      )}

      {tab === "proactive" && (
        <div className="mt-3 grid grid-cols-1 gap-3 md:grid-cols-2">
          <div className="space-y-2">
            <div className="flex items-center justify-between">
              <span className="text-xs font-medium text-[var(--text-secondary)]">Proactive Feed ({notices.length})</span>
              <button
                type="button"
                onClick={() => void nexusApi.evaluateProactive().then(() => loadAll(false))}
                className="text-[11px] text-[var(--accent-soft)] hover:underline"
              >
                Evaluate Now
              </button>
            </div>
            {notices.slice((noticesPage - 1) * 4, noticesPage * 4).map((n) => (
              <div key={n.id} className="rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-elevated)] p-2.5 text-xs">
                <div className="flex items-center justify-between gap-2">
                  <span className="font-medium text-[var(--text-primary)]">{n.title}</span>
                  <Badge variant="neutral" className="text-[10px]">{n.urgency}</Badge>
                </div>
                <p className="mt-1 text-[11px] text-[var(--text-muted)]">{n.body}</p>
                <div className="mt-2 flex gap-2 text-[10px]">
                  <button type="button" onClick={() => void nexusApi.sendProactiveFeedback(n.id, "useful").then(() => loadAll(false))} className="text-emerald-400 hover:underline">Useful</button>
                  <button type="button" onClick={() => void nexusApi.sendProactiveFeedback(n.id, "not_relevant").then(() => loadAll(false))} className="text-amber-400 hover:underline">Not Relevant</button>
                  <button type="button" onClick={() => void nexusApi.sendProactiveFeedback(n.id, "mute_topic").then(() => loadAll(false))} className="text-rose-400 hover:underline">Mute Topic</button>
                </div>
              </div>
            ))}
            <PaginationControls page={noticesPage} pageSize={4} totalItems={notices.length} onPageChange={setNoticesPage} itemLabel="notices" />
          </div>
          <div className="space-y-2">
            <div className="text-xs font-medium text-[var(--text-secondary)]">Event-Driven Automation Rules ({rules.length})</div>
            {rules.slice((rulesPage - 1) * 5, rulesPage * 5).map((r) => (
              <div key={r.id} className="rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-elevated)] p-2.5 text-xs">
                <div className="flex items-center justify-between">
                  <span className="font-medium text-[var(--text-primary)]">{r.name}</span>
                  <Badge variant="neutral" className="text-[10px]">{r.action_type}</Badge>
                </div>
                <div className="mt-1 text-[11px] text-[var(--text-muted)]">
                  WHEN {r.event_type} · Runs: {r.run_count}
                </div>
              </div>
            ))}
            <PaginationControls page={rulesPage} pageSize={5} totalItems={rules.length} onPageChange={setRulesPage} itemLabel="rules" />
          </div>
        </div>
      )}

      {tab === "inbox" && (
        <div className="mt-3 space-y-3">
          <form onSubmit={(event) => void handleInboxSubmit(event)} className="space-y-2">
            <textarea value={inboxText} onChange={(event) => setInboxText(event.target.value)}
              placeholder="Paste a link, note, or text to save for later..." rows={2}
              className="w-full resize-y rounded-md border border-[var(--border-subtle)] bg-[var(--bg-elevated)] px-2.5 py-2 text-xs text-[var(--text-primary)] placeholder:text-[var(--text-muted)]" />
            <div className="flex items-center justify-between gap-2">
              <p className="text-[10px] text-[var(--text-muted)]">Saved items wait here until you choose what to do with them.</p>
              <button type="submit" className="inline-flex h-8 shrink-0 items-center gap-1 rounded-md border border-[var(--accent-signal)]/40 bg-[var(--accent-signal)]/15 px-3 text-xs font-medium text-[var(--accent-soft)]">
                <BookmarkCheck className="size-3.5" /><span>Save</span>
              </button>
            </div>
          </form>
          {inboxStatus && <p role="status" className="text-[11px] text-emerald-400">{inboxStatus}</p>}
          <div className="flex items-center justify-between rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-elevated)] p-2.5 text-xs">
            <div className="flex items-center gap-2"><ShieldCheck className="size-4 text-[var(--accent-signal)]" /><span>Opt-in Session-Scoped Ambient Context</span></div>
            <button type="button" onClick={() => void handleToggleAmbient()} className={cn(
              "rounded-md border px-2.5 py-1 text-[11px] font-medium",
              ambientOn ? "border-emerald-500/40 bg-emerald-500/15 text-emerald-300" : "border-[var(--border-subtle)] bg-[var(--bg-surface)] text-[var(--text-secondary)]",
            )}>{ambientOn ? "Active (Revoke)" : "Disabled (Opt-In)"}</button>
          </div>
          <div className="space-y-2">
            <h4 className="text-xs font-semibold text-[var(--text-primary)]">Saved content ({inboxItems.length})</h4>
            {inboxItems.length === 0 ? (
              <p className="rounded-lg border border-dashed border-[var(--border-subtle)] p-4 text-center text-xs text-[var(--text-muted)]">Nothing waiting for review. Paste a link or note above to save it.</p>
            ) : inboxItems.map((item) => {
              const resolution = item.metadata.resolution;
              const sourceUrl = item.metadata.original_source_url;
              const projectId = String(item.metadata.project_id ?? "");
              return (
                <article key={item.id} className="space-y-2 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-elevated)] p-3">
                  <div className="flex items-start justify-between gap-2">
                    <div className="min-w-0">
                      <div className="flex flex-wrap items-center gap-1.5">
                        <span className="text-xs font-medium text-[var(--text-primary)]">{resolution?.title || item.raw_content.split("\n")[0]}</span>
                        <Badge variant="neutral" className="text-[10px]">{String(item.metadata.platform || "note")}</Badge>
                        <Badge variant="neutral" className="text-[10px]">{item.status.replaceAll("_", " ")}</Badge>
                      </div>
                      <p className="mt-1 break-words text-[11px] text-[var(--text-muted)]">{resolution?.text_excerpt || resolution?.caption_or_description || item.raw_content}</p>
                      {resolution && <div className="mt-1 text-[10px] text-[var(--text-muted)]">
                        Evidence: {resolution.evidence_completeness.replaceAll("_", " ")}{resolution.actual_retrieved_media ? " - media retrieved" : " - no media retrieved"}
                      </div>}
                    </div>
                    {typeof sourceUrl === "string" && sourceUrl && (
                      <a href={sourceUrl} target="_blank" rel="noreferrer" className="shrink-0 text-[var(--accent-soft)]" aria-label="Open original source"><ExternalLink className="size-3.5" /></a>
                    )}
                  </div>
                  {resolution?.access_restrictions?.length ? <p className="text-[10px] text-amber-300">{resolution.access_restrictions[0]}</p> : null}
                  <div className="flex flex-wrap items-center gap-2 border-t border-[var(--border-subtle)] pt-2">
                    {typeof sourceUrl === "string" && sourceUrl && <button type="button" onClick={() => void handleResolveContent(item)} className="text-[10px] text-[var(--accent-soft)] hover:underline">Resolve details</button>}
                    {onAskFriday && <button type="button" onClick={() => void handleAnalyzeContent(item)} className="text-[10px] text-[var(--accent-soft)] hover:underline">Ask Friday</button>}
                    <button type="button" onClick={() => void handleContentDecision(item, "keep")} className="text-[10px] text-[var(--text-secondary)] hover:text-[var(--text-primary)]">Keep</button>
                    <button type="button" onClick={() => void handleContentDecision(item, "create_task")} className="text-[10px] text-[var(--text-secondary)] hover:text-[var(--text-primary)]">Create task</button>
                    <button type="button" onClick={() => void handleContentDecision(item, "add_to_knowledge")} className="text-[10px] text-[var(--text-secondary)] hover:text-[var(--text-primary)]">Add to knowledge</button>
                    {projects.length > 0 && <select aria-label={"Project for " + item.id} value={projectId}
                      onChange={(event) => { if (event.target.value) void handleContentDecision(item, "associate_project", event.target.value); }}
                      className="h-6 max-w-36 rounded border border-[var(--border-subtle)] bg-[var(--bg-surface)] px-1 text-[10px] text-[var(--text-secondary)]">
                      <option value="">Associate project</option>
                      {projects.map((project) => <option key={project.id} value={project.id}>{project.name}</option>)}
                    </select>}
                    <button type="button" onClick={() => void handleContentDecision(item, "discard")} className="ml-auto text-[10px] text-rose-300 hover:underline">Discard</button>
                  </div>
                </article>
              );
            })}
          </div>
        </div>
      )}

      {tab === "library" && (
        <div className="mt-3 space-y-3">
          {libraryStatus && <p role="status" className="text-[11px] text-emerald-400">{libraryStatus}</p>}
          <div className="grid grid-cols-1 gap-3 xl:grid-cols-2">
            <section className="space-y-2 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-elevated)] p-3">
              <div className="flex items-center justify-between gap-2">
                <h4 className="text-xs font-semibold text-[var(--text-primary)]">Web research history ({researchSessions.length})</h4>
                <span className="text-[10px] text-[var(--text-muted)]">Stored reports, sources, and resumable sessions</span>
              </div>
              {researchSessions.length === 0 ? (
                <p className="rounded-md border border-dashed border-[var(--border-subtle)] p-3 text-xs text-[var(--text-muted)]">No saved web research sessions yet.</p>
              ) : researchSessions.map((session) => (
                <article key={session.id} className="space-y-1.5 rounded-md border border-[var(--border-subtle)] bg-[var(--bg-surface)] p-2.5">
                  <div className="flex items-start justify-between gap-2">
                    <div className="min-w-0">
                      <div className="text-xs font-medium text-[var(--text-primary)]">{session.topic}</div>
                      <div className="mt-0.5 flex flex-wrap gap-1.5 text-[10px] text-[var(--text-muted)]">
                        <Badge variant="neutral" className="text-[10px]">{session.status}</Badge>
                        <span>{session.stage.replaceAll("_", " ")}</span>
                        <span>{formatDeadline(session.updated_at || session.created_at)}</span>
                      </div>
                    </div>
                    <button type="button" onClick={() => void handleInspectResearch(session.id)} className="text-[10px] text-[var(--accent-soft)] hover:underline">Inspect</button>
                  </div>
                  <div className="flex items-center gap-3 border-t border-[var(--border-subtle)] pt-1.5">
                    {session.status === "running" ? (
                      <button type="button" onClick={() => void handleCancelResearch(session.id)} className="text-[10px] text-rose-300 hover:underline">Cancel</button>
                    ) : (
                      <button type="button" onClick={() => void handleResumeResearch(session)} className="text-[10px] text-[var(--accent-soft)] hover:underline">Resume research</button>
                    )}
                    {session.dossier_id && <span className="text-[10px] text-[var(--text-muted)]">Linked dossier</span>}
                  </div>
                </article>
              ))}
              {researchDetail && (
                <div className="space-y-2 rounded-md border border-[var(--accent-signal)]/30 bg-[var(--bg-base)] p-3">
                  <div className="flex items-center justify-between gap-2">
                    <h5 className="text-xs font-semibold text-[var(--text-primary)]">{researchDetail.topic}</h5>
                    <button type="button" onClick={() => setResearchDetail(null)} className="text-[10px] text-[var(--text-muted)] hover:text-[var(--text-primary)]">Close</button>
                  </div>
                  <div className="max-h-56 overflow-auto whitespace-pre-wrap text-[11px] text-[var(--text-secondary)]">{researchDetail.report_markdown || "No report text was stored for this session."}</div>
                  {researchDetail.sources.length > 0 && <div className="space-y-1 border-t border-[var(--border-subtle)] pt-2">
                    <div className="text-[10px] font-medium uppercase tracking-wide text-[var(--text-muted)]">Sources ({researchDetail.sources.length})</div>
                    {researchDetail.sources.slice(0, 8).map((source) => (
                      <a key={source.index + "-" + source.url} href={source.url} target="_blank" rel="noreferrer" className="block truncate text-[10px] text-[var(--accent-soft)] hover:underline">{source.title || source.url}</a>
                    ))}
                  </div>}
                </div>
              )}
            </section>

            <section className="space-y-2 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-elevated)] p-3">
              <div className="flex items-center justify-between gap-2">
                <h4 className="text-xs font-semibold text-[var(--text-primary)]">Generated artifacts ({libraryArtifacts.length})</h4>
                <span className="text-[10px] text-[var(--text-muted)]">Private files and revision history</span>
              </div>
              <form onSubmit={(event) => void handleSearchArtifacts(event)} className="flex gap-2">
                <input value={artifactQuery} onChange={(event) => setArtifactQuery(event.target.value)} maxLength={120}
                  placeholder="Search file name, format, or conversation..."
                  className="h-8 min-w-0 flex-1 rounded-md border border-[var(--border-subtle)] bg-[var(--bg-surface)] px-2.5 text-xs text-[var(--text-primary)] placeholder:text-[var(--text-muted)]" />
                <button type="submit" className="inline-flex h-8 items-center gap-1 rounded-md border border-[var(--border-subtle)] px-2.5 text-xs text-[var(--text-secondary)] hover:text-[var(--text-primary)]">Search</button>
              </form>
              {!artifactLibraryAvailable ? (
                <p className="rounded-md border border-dashed border-[var(--border-subtle)] p-3 text-xs text-[var(--text-muted)]">Artifact library access is unavailable in this deployment.</p>
              ) : libraryArtifacts.length === 0 ? (
                <p className="rounded-md border border-dashed border-[var(--border-subtle)] p-3 text-xs text-[var(--text-muted)]">No generated artifacts are stored yet.</p>
              ) : libraryArtifacts.map((artifact) => (
                <article key={artifact.id} className="space-y-1.5 rounded-md border border-[var(--border-subtle)] bg-[var(--bg-surface)] p-2.5">
                  <div className="flex items-start justify-between gap-2">
                    <div className="min-w-0">
                      <div className="truncate text-xs font-medium text-[var(--text-primary)]">{artifact.filename}</div>
                      <div className="mt-0.5 flex flex-wrap gap-1.5 text-[10px] text-[var(--text-muted)]">
                        <Badge variant="neutral" className="text-[10px]">{artifact.format.toUpperCase()}</Badge>
                        <span>v{artifact.version}</span>
                        <span>{formatDeadline(artifact.created_at)}</span>
                      </div>
                    </div>
                    <button type="button" onClick={() => handleShowArtifact(artifact)} className="text-[10px] text-[var(--accent-soft)] hover:underline">Preview</button>
                  </div>
                  <button type="button" onClick={() => void handleShowArtifactVersions(artifact.id)} className="text-[10px] text-[var(--text-secondary)] hover:text-[var(--text-primary)]">Show version history</button>
                  {(artifactVersions[artifact.id] ?? []).length > 0 && (
                    <div className="flex flex-wrap gap-x-3 gap-y-1 border-t border-[var(--border-subtle)] pt-1.5">
                      {(artifactVersions[artifact.id] ?? []).map((version) => (
                        <button key={version.id} type="button" onClick={() => handleShowArtifact(version)} className="text-[10px] text-[var(--accent-soft)] hover:underline">Preview v{version.version}</button>
                      ))}
                    </div>
                  )}
                </article>
              ))}
            </section>
          </div>
        </div>
      )}

      <ArtifactPreviewDrawer artifact={previewArtifact} onClose={() => setPreviewArtifact(null)} />
    </section>
  );
}
