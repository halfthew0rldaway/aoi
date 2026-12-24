import * as React from "react";
import { Check, Download, Pencil, Plus, RefreshCw, Save, Search, Trash2, X } from "lucide-react";
import { desktopBridge } from "../lib/bridge";
import type {
  ActivityLiveStatus,
  ActivitySession,
  AppIdentityMapping,
  DailyJournalEntry,
  DesktopSettings,
  RangeActivitySummary,
  WorkflowRecord,
} from "../types";
import { formatActivityDuration } from "./ActivityView";
import {
  ConfirmDialog,
  ModalDialog,
  PaginationBar,
  SettingsHeader,
  SubTabs,
} from "./settings/SettingsUI";

export type ActivitySubTab = "overview" | "timeline" | "journal" | "mappings";

export interface ActivitySettingsPaneProps {
  mode?: "activity" | "privacy";
  activeSubTab?: ActivitySubTab;
  onSubTabChange?: (tab: ActivitySubTab) => void;
  settings: DesktopSettings;
  patch: (partial: Partial<DesktopSettings>) => void;
  ToggleControl: React.ComponentType<{ checked: boolean; onChange: (v: boolean) => void; ariaLabel: string }>;
}

const CATEGORIES = [
  "all",
  "gaming",
  "development",
  "writing",
  "research",
  "creative",
  "communication",
  "media",
  "general",
  "unknown",
];

function todayLocalIso(): string {
  const now = new Date();
  const y = now.getFullYear();
  const m = String(now.getMonth() + 1).padStart(2, "0");
  const d = String(now.getDate()).padStart(2, "0");
  return `${y}-${m}-${d}`;
}

export function ActivitySettingsPane({
  mode = "activity",
  activeSubTab = "overview",
  onSubTabChange,
  settings,
  patch,
  ToggleControl,
}: ActivitySettingsPaneProps) {
  const [localTab, setLocalTab] = React.useState<ActivitySubTab>(activeSubTab);
  const tab = onSubTabChange ? activeSubTab : localTab;
  const setTab = (next: ActivitySubTab) => {
    setLocalTab(next);
    onSubTabChange?.(next);
  };

  const [date, setDate] = React.useState(todayLocalIso);
  const [rangeMode, setRangeMode] = React.useState<"day" | "week" | "month">("day");
  const [search, setSearch] = React.useState("");
  const [category, setCategory] = React.useState("all");
  const [live, setLive] = React.useState<ActivityLiveStatus | null>(null);
  const [rangeSummary, setRangeSummary] = React.useState<RangeActivitySummary | null>(null);
  const [sessions, setSessions] = React.useState<ActivitySession[]>([]);
  const [mappings, setMappings] = React.useState<AppIdentityMapping[]>([]);
  const [workflows, setWorkflows] = React.useState<WorkflowRecord[]>([]);
  const [journal, setJournal] = React.useState<DailyJournalEntry | null>(null);
  const [journalNote, setJournalNote] = React.useState("");
  const [journalTags, setJournalTags] = React.useState("");
  const [journalSaved, setJournalSaved] = React.useState(false);
  const [icons, setIcons] = React.useState<Record<string, string>>({});
  const [wfProjects, setWfProjects] = React.useState<Record<string, string>>({});
  const [syncMsg, setSyncMsg] = React.useState<string | null>(null);
  const [loading, setLoading] = React.useState(false);
  const [errorMsg, setErrorMsg] = React.useState<string | null>(null);

  // Pagination & sorting
  const [timelinePage, setTimelinePage] = React.useState(1);
  const [mappingSearch, setMappingSearch] = React.useState("");
  const [mappingCategory, setMappingCategory] = React.useState("all");
  const [mappingSort, setMappingSort] = React.useState<"name" | "key" | "category">("name");
  const [mappingPage, setMappingPage] = React.useState(1);

  // Modals
  const [confirmClearOpen, setConfirmClearOpen] = React.useState(false);
  const [mappingModalOpen, setMappingModalOpen] = React.useState(false);
  const [editingMappingKey, setEditingMappingKey] = React.useState<string | null>(null);
  const [formKey, setFormKey] = React.useState("");
  const [formName, setFormName] = React.useState("");
  const [formCat, setFormCat] = React.useState("development");
  const [formExcl, setFormExcl] = React.useState(false);
  const [formError, setFormError] = React.useState<string | null>(null);

  const requestedIconsRef = React.useRef<Set<string>>(new Set());

  const loadData = React.useCallback(async () => {
    setLoading(true);
    setErrorMsg(null);
    try {
      const [lv, rs, tl, mp, wfs, jr] = await Promise.all([
        desktopBridge.getActivityLiveStatus().catch(() => null),
        desktopBridge.getActivityRangeSummary(date, rangeMode).catch(() => null),
        desktopBridge.getActivityTimeline(date).catch(() => []),
        desktopBridge.listActivityMappings().catch(() => []),
        desktopBridge.listActivityWorkflows().catch(() => []),
        desktopBridge.getActivityJournal(date).catch(() => null),
      ]);
      if (lv) setLive(lv);
      if (rs) {
        setRangeSummary(rs);
        for (const app of rs.apps.slice(0, 10)) {
          if (!requestedIconsRef.current.has(app.appId)) {
            requestedIconsRef.current.add(app.appId);
            void desktopBridge
              .getActivityAppIcon(app.appId)
              .then((url) => {
                if (url) setIcons((prev) => (prev[app.appId] ? prev : { ...prev, [app.appId]: url }));
              })
              .catch(() => {});
          }
        }
      }
      setSessions(tl);
      setMappings(mp);
      setWorkflows(wfs);
      if (jr) {
        setJournal(jr);
        setJournalNote(jr.annotation.note || "");
        setJournalTags((jr.annotation.projectTags || []).join(", "));
      }
    } catch (e) {
      setErrorMsg(e instanceof Error ? e.message : "Failed to load activity data.");
    } finally {
      setLoading(false);
    }
  }, [date, rangeMode]);

  React.useEffect(() => {
    void loadData();
  }, [loadData]);

  React.useEffect(() => {
    setTimelinePage(1);
  }, [search, category, date]);

  React.useEffect(() => {
    setMappingPage(1);
  }, [mappingSearch, mappingCategory, mappingSort]);

  const q = search.trim().toLowerCase();
  const filteredSessions = sessions.filter(
    (s) =>
      (category === "all" || s.category === category) &&
      (!q || s.displayName.toLowerCase().includes(q) || s.exeName.toLowerCase().includes(q)),
  );
  const filteredApps = (rangeSummary?.apps ?? []).filter(
    (a) =>
      (category === "all" || a.category === category) &&
      (!q || a.displayName.toLowerCase().includes(q)),
  );
  const maxAppMs = Math.max(1, filteredApps[0]?.activeMs ?? 1);
  const maxTrendMs = Math.max(1, ...(rangeSummary?.dailyTrend.map((d) => d.activeMs) ?? [1]));

  const mq = mappingSearch.trim().toLowerCase();
  const filteredMappings = React.useMemo(() => {
    const base = mappings.filter(
      (m) =>
        (mappingCategory === "all" || (m.category || "unknown") === mappingCategory) &&
        (!mq ||
          m.displayName.toLowerCase().includes(mq) ||
          m.matchKey.toLowerCase().includes(mq)),
    );
    return [...base].sort((a, b) => {
      if (mappingSort === "key") return a.matchKey.localeCompare(b.matchKey);
      if (mappingSort === "category") return (a.category || "").localeCompare(b.category || "");
      return a.displayName.localeCompare(b.displayName);
    });
  }, [mappings, mappingCategory, mq, mappingSort]);

  const handleExport = async () => {
    try {
      const raw = await desktopBridge.exportActivityJson();
      const blob = new Blob([raw], { type: "application/json" });
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      a.download = `friday-activity-${date}.json`;
      a.click();
      URL.revokeObjectURL(url);
    } catch {
      setErrorMsg("Unable to export activity history.");
    }
  };

  const handleSync = async () => {
    setSyncMsg("Syncing…");
    try {
      const res = await desktopBridge.syncActivityNow();
      setSyncMsg(
        res.ok
          ? `Synced ${res.upsertedSessions} session(s), ${res.insertedEvents} event(s).`
          : res.error || "Sync unavailable.",
      );
      void loadData();
    } catch {
      setSyncMsg("Sync failed — AOI offline.");
    }
  };

  const handleSaveJournal = async () => {
    const tags = journalTags
      .split(",")
      .map((s) => s.trim())
      .filter(Boolean);
    await desktopBridge.saveActivityJournalNote(date, journalNote, tags);
    setJournalSaved(true);
    window.setTimeout(() => setJournalSaved(false), 1800);
    void loadData();
  };

  const openAddMapping = () => {
    setEditingMappingKey(null);
    setFormKey("");
    setFormName("");
    setFormCat("development");
    setFormExcl(false);
    setFormError(null);
    setMappingModalOpen(true);
  };

  const openEditMapping = (m: AppIdentityMapping) => {
    setEditingMappingKey(m.matchKey);
    setFormKey(m.matchKey);
    setFormName(m.displayName);
    setFormCat(m.category || "general");
    setFormExcl(Boolean(m.excluded));
    setFormError(null);
    setMappingModalOpen(true);
  };

  const handleSaveMapping = async () => {
    if (!formKey.trim() || !formName.trim()) {
      setFormError("Both executable key and display name are required.");
      return;
    }
    const next = await desktopBridge.upsertActivityMapping({
      matchKey: formKey.trim(),
      displayName: formName.trim(),
      category: formCat,
      excluded: formExcl,
      updatedAtMs: Date.now(),
    });
    setMappings(next);
    setMappingModalOpen(false);
  };

  if (mode === "privacy") {
    return (
      <div className="fd-sw-pane">
        <SettingsHeader
          title="Privacy & Data"
          description="Control local activity capture, retention, AOI sync, export, and history erasure."
        />

        <div className="fd-sw-section-label">Tracking Consent</div>
        <div className="fd-sw-card">
          <div className="fd-sw-row">
            <div>
              <div className="fd-sw-row-title">Enable activity tracking</div>
              <div className="fd-sw-row-sub">App identity, foreground timing, and idle state only — never keystrokes or screenshots</div>
            </div>
            <ToggleControl
              checked={settings.activityTrackingEnabled !== false}
              onChange={(v) => patch({ activityTrackingEnabled: v })}
              ariaLabel="Enable activity tracking"
            />
          </div>
          <div className="fd-sw-row">
            <div>
              <div className="fd-sw-row-title">Pause tracking</div>
              <div className="fd-sw-row-sub">Temporarily stop recording without modifying existing history</div>
            </div>
            <ToggleControl
              checked={Boolean(settings.activityPaused)}
              onChange={(v) => patch({ activityPaused: v })}
              ariaLabel="Pause tracking"
            />
          </div>
          <div className="fd-sw-row">
            <div>
              <div className="fd-sw-row-title">Private session mode</div>
              <div className="fd-sw-row-sub">Halt all new sessions immediately during sensitive work</div>
            </div>
            <ToggleControl
              checked={Boolean(settings.activityPrivateMode)}
              onChange={(v) => patch({ activityPrivateMode: v })}
              ariaLabel="Private session mode"
            />
          </div>
          <div className="fd-sw-row">
            <div>
              <div className="fd-sw-row-title">Excluded apps</div>
              <div className="fd-sw-row-sub">Ignored completely from timeline and summaries</div>
            </div>
            <input
              className="fd-sw-input"
              style={{ width: 210 }}
              placeholder="keepass.exe, bank_app.exe"
              value={settings.activityExcludedApps ?? ""}
              onChange={(e) => patch({ activityExcludedApps: e.target.value })}
            />
          </div>
        </div>

        <div className="fd-sw-section-label">Sync &amp; Retention</div>
        <div className="fd-sw-card">
          <div className="fd-sw-row">
            <div>
              <div className="fd-sw-row-title">Sync structured summaries to AOI</div>
              <div className="fd-sw-row-sub">
                Off by default (local-only).
                {live?.syncState.lastSyncAttemptMs
                  ? ` Last: ${live.syncState.lastSyncOk ? "OK" : live.syncState.lastSyncError || "Failed"}`
                  : ""}
                {syncMsg ? ` · ${syncMsg}` : ""}
              </div>
            </div>
            <div style={{ display: "inline-flex", alignItems: "center", gap: 8 }}>
              <button type="button" className="fd-sw-btn" onClick={() => void handleSync()}>
                <RefreshCw size={12} /> Sync now
              </button>
              <ToggleControl
                checked={Boolean(settings.activitySyncEnabled)}
                onChange={(v) => patch({ activitySyncEnabled: v })}
                ariaLabel="Sync structured summaries to AOI"
              />
            </div>
          </div>
          <div className="fd-sw-row">
            <div>
              <div className="fd-sw-row-title">Idle timeout / Retention window</div>
              <div className="fd-sw-row-sub">Seconds before idle pause; days before old records prune</div>
            </div>
            <div style={{ display: "inline-flex", alignItems: "center", gap: 6 }}>
              <input
                type="number"
                className="fd-sw-input"
                style={{ width: 64 }}
                min={30}
                max={1800}
                aria-label="Idle timeout seconds"
                value={settings.activityIdleTimeoutSec ?? 180}
                onChange={(e) => patch({ activityIdleTimeoutSec: Math.max(30, Number(e.target.value) || 180) })}
              />
              <span className="fd-sw-row-sub">s</span>
              <input
                type="number"
                className="fd-sw-input"
                style={{ width: 58 }}
                min={7}
                max={365}
                aria-label="Retention days"
                value={settings.activityRetentionDays ?? 90}
                onChange={(e) => patch({ activityRetentionDays: Math.max(7, Number(e.target.value) || 90) })}
              />
              <span className="fd-sw-row-sub">d</span>
            </div>
          </div>
        </div>

        <div className="fd-sw-section-label">Data Controls</div>
        <div className="fd-sw-card">
          <div className="fd-sw-row">
            <div>
              <div className="fd-sw-row-title">Export local history</div>
              <div className="fd-sw-row-sub">Download recorded sessions and mappings as JSON</div>
            </div>
            <button type="button" className="fd-sw-btn" onClick={() => void handleExport()}>
              <Download size={12} /> Export JSON
            </button>
          </div>
          <div className="fd-sw-row">
            <div>
              <div className="fd-sw-row-title">Clear activity history</div>
              <div className="fd-sw-row-sub">Permanently removes local timeline sessions and daily summaries</div>
            </div>
            <button type="button" className="fd-sw-btn danger" onClick={() => setConfirmClearOpen(true)}>
              <Trash2 size={12} /> Clear history…
            </button>
          </div>
        </div>

        {errorMsg && <div className="fd-sw-error-banner">{errorMsg}</div>}

        <ConfirmDialog
          open={confirmClearOpen}
          title="Clear activity history?"
          message="This permanently deletes all local activity sessions, trends, and daily summaries. Custom app identity mappings are preserved."
          confirmLabel="Clear history"
          danger
          onCancel={() => setConfirmClearOpen(false)}
          onConfirm={() => {
            void desktopBridge.clearActivityHistory().then(() => {
              setConfirmClearOpen(false);
              void loadData();
            });
          }}
        />
      </div>
    );
  }

  const timelineSlice = filteredSessions.slice((timelinePage - 1) * 12, timelinePage * 12);
  const mappingSlice = filteredMappings.slice((mappingPage - 1) * 8, mappingPage * 8);

  return (
    <div className="fd-sw-pane">
      <SettingsHeader
        title="Activity Intelligence"
        description="Local usage summaries, chronological sessions, journal notes, and app identity mappings."
        action={
          <button type="button" className="fd-sw-btn" onClick={() => void loadData()} title="Refresh activity data">
            <RefreshCw size={12} /> {loading ? "Loading…" : "Refresh"}
          </button>
        }
      />

      <SubTabs
        ariaLabel="Activity sections"
        active={tab}
        onChange={setTab}
        tabs={[
          { id: "overview", label: "Overview" },
          { id: "timeline", label: "Timeline", count: filteredSessions.length },
          { id: "journal", label: "Journal" },
          { id: "mappings", label: "Mappings", count: mappings.length },
        ]}
      />

      {errorMsg && <div className="fd-sw-error-banner">{errorMsg}</div>}

      {tab === "overview" && (
        <>
          <div className="fd-sw-stat-grid">
            <div className="fd-sw-stat-box">
              <div className="fd-sw-stat-label">Active</div>
              <div className="fd-sw-stat-val">{formatActivityDuration(rangeSummary?.totalActiveMs ?? 0)}</div>
            </div>
            <div className="fd-sw-stat-box">
              <div className="fd-sw-stat-label">Focus / Prod</div>
              <div className="fd-sw-stat-val">{formatActivityDuration(rangeSummary?.productivityMs ?? 0)}</div>
            </div>
            <div className="fd-sw-stat-box">
              <div className="fd-sw-stat-label">Gaming</div>
              <div className="fd-sw-stat-val">{formatActivityDuration(rangeSummary?.gamingMs ?? 0)}</div>
            </div>
            <div className="fd-sw-stat-box">
              <div className="fd-sw-stat-label">Idle · Switches</div>
              <div className="fd-sw-stat-val" style={{ fontSize: 13 }}>
                {formatActivityDuration(rangeSummary?.totalIdleMs ?? 0)} · {rangeSummary?.switchCount ?? 0}
              </div>
            </div>
          </div>

          <div className="fd-sw-card">
            <div className="fd-sw-row" style={{ gap: 8, flexWrap: "wrap" }}>
              <div style={{ display: "inline-flex", alignItems: "center", gap: 6 }}>
                <input type="date" className="fd-sw-input" value={date} onChange={(e) => setDate(e.target.value)} />
                <div className="fd-sw-seg">
                  {(["day", "week", "month"] as const).map((r) => (
                    <button
                      key={r}
                      type="button"
                      className={`fd-sw-seg-btn ${rangeMode === r ? "active" : ""}`}
                      onClick={() => setRangeMode(r)}
                    >
                      {r === "day" ? "Day" : r === "week" ? "Week" : "Month"}
                    </button>
                  ))}
                </div>
              </div>
              <div style={{ display: "inline-flex", alignItems: "center", gap: 6 }}>
                <div className="fd-sw-search-wrap" style={{ width: 150 }}>
                  <Search size={12} className="fd-sw-search-icon" />
                  <input
                    className="fd-sw-input fd-sw-search-input"
                    placeholder="Filter app…"
                    value={search}
                    onChange={(e) => setSearch(e.target.value)}
                  />
                </div>
                <select className="fd-sw-input" value={category} onChange={(e) => setCategory(e.target.value)}>
                  {CATEGORIES.map((c) => (
                    <option key={c} value={c}>{c === "all" ? "All categories" : c}</option>
                  ))}
                </select>
              </div>
            </div>

            {rangeMode !== "day" && rangeSummary && rangeSummary.dailyTrend.length > 0 && (
              <div className="fd-sw-row fd-sw-row-col">
                <div className="fd-sw-row-title" style={{ fontSize: 11.5 }}>Daily Active Trend</div>
                <div style={{ display: "flex", alignItems: "flex-end", gap: 4, height: 38 }}>
                  {rangeSummary.dailyTrend.map((pt) => (
                    <div
                      key={pt.date}
                      title={`${pt.date}: ${formatActivityDuration(pt.activeMs)}`}
                      style={{
                        flex: 1,
                        height: `${Math.max(10, Math.round((pt.activeMs / maxTrendMs) * 100))}%`,
                        background: "var(--accent)",
                        borderRadius: "3px 3px 1px 1px",
                        minWidth: 6,
                        opacity: 0.78,
                      }}
                    />
                  ))}
                </div>
              </div>
            )}

            <div className="fd-sw-row">
              <div>
                <div className="fd-sw-row-title">Show active app in collapsed Notch</div>
                <div className="fd-sw-row-sub">Compact app name and timer when idle with no alerts</div>
              </div>
              <ToggleControl
                checked={Boolean(settings.activityShowInCollapsed)}
                onChange={(v) => patch({ activityShowInCollapsed: v })}
                ariaLabel="Show current app in collapsed Notch"
              />
            </div>
          </div>

          <div className="fd-sw-section-label">Application Usage</div>
          <div className="fd-sw-card">
            {filteredApps.length === 0 ? (
              <div className="fd-sw-empty">No tracked application sessions match this filter.</div>
            ) : (
              filteredApps.slice(0, 8).map((app) => (
                <div key={app.appId} className="fd-sw-row fd-sw-row-col" style={{ gap: 5 }}>
                  <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 8 }}>
                    <div style={{ display: "flex", alignItems: "center", gap: 6, minWidth: 0 }}>
                      {icons[app.appId] && (
                        <img src={icons[app.appId]} alt="" width={14} height={14} style={{ borderRadius: 3 }} />
                      )}
                      <span className="fd-sw-row-title fd-truncate">{app.displayName}</span>
                      <span className="fd-act-pill-tag">{app.category}</span>
                    </div>
                    <span className="fd-sw-row-sub" style={{ fontVariantNumeric: "tabular-nums", whiteSpace: "nowrap" }}>
                      {formatActivityDuration(app.activeMs)} · {app.sessionCount}
                    </span>
                  </div>
                  <div className="fd-act-bar-track">
                    <div className="fd-act-bar-fill" style={{ width: `${Math.max(4, Math.round((app.activeMs / maxAppMs) * 100))}%` }} />
                  </div>
                </div>
              ))
            )}
          </div>

          <div className="fd-sw-section-label">Contextual Workflows ({workflows.length})</div>
          <div className="fd-sw-card">
            {workflows.length === 0 ? (
              <div className="fd-sw-empty">Recurring app combinations (≥2 within 20m) appear automatically.</div>
            ) : (
              workflows.slice(0, 5).map((wf) => (
                <div key={wf.workflowId} className="fd-sw-row" style={{ gap: 8, flexWrap: "wrap" }}>
                  <div style={{ minWidth: 0, flex: 1 }}>
                    <div className="fd-sw-row-title" style={{ display: "flex", alignItems: "center", gap: 6 }}>
                      <span className="fd-truncate">{wf.name}</span>
                      <span className="fd-act-pill-tag">{wf.status}</span>
                    </div>
                    <div className="fd-sw-row-sub">
                      {wf.appNames.join(" + ")} · {wf.occurrences}×
                    </div>
                  </div>
                  <div style={{ display: "inline-flex", alignItems: "center", gap: 5 }}>
                    <input
                      className="fd-sw-input"
                      style={{ width: 108 }}
                      placeholder="Project"
                      value={wfProjects[wf.workflowId] ?? wf.projectName}
                      onChange={(e) => setWfProjects((p) => ({ ...p, [wf.workflowId]: e.target.value }))}
                    />
                    <button
                      type="button"
                      className="fd-sw-order-btn"
                      title="Confirm workflow"
                      aria-label="Confirm workflow"
                      onClick={() => {
                        void desktopBridge
                          .updateActivityWorkflow(wf.workflowId, "confirmed", wf.name, wfProjects[wf.workflowId] ?? wf.projectName)
                          .then(setWorkflows);
                      }}
                    >
                      <Check size={12} />
                    </button>
                    <button
                      type="button"
                      className="fd-sw-order-btn"
                      title="Reject workflow"
                      aria-label="Reject workflow"
                      onClick={() => {
                        void desktopBridge
                          .updateActivityWorkflow(wf.workflowId, "rejected", wf.name, "")
                          .then(setWorkflows);
                      }}
                    >
                      <X size={12} />
                    </button>
                  </div>
                </div>
              ))
            )}
          </div>
        </>
      )}

      {tab === "timeline" && (
        <div className="fd-sw-card">
          <div className="fd-sw-row" style={{ gap: 8, flexWrap: "wrap" }}>
            <input type="date" className="fd-sw-input" value={date} onChange={(e) => setDate(e.target.value)} />
            <div className="fd-sw-search-wrap" style={{ flex: 1, minWidth: 140 }}>
              <Search size={12} className="fd-sw-search-icon" />
              <input
                className="fd-sw-input fd-sw-search-input"
                placeholder="Search timeline sessions…"
                value={search}
                onChange={(e) => setSearch(e.target.value)}
              />
            </div>
            <select className="fd-sw-input" value={category} onChange={(e) => setCategory(e.target.value)}>
              {CATEGORIES.map((c) => (
                <option key={c} value={c}>{c === "all" ? "All categories" : c}</option>
              ))}
            </select>
          </div>
          {timelineSlice.length === 0 ? (
            <div className="fd-sw-empty">No foreground sessions recorded for {date}.</div>
          ) : (
            <div style={{ overflowX: "auto" }}>
              <table className="fd-act-table">
                <thead>
                  <tr>
                    <th>Time</th>
                    <th>Application</th>
                    <th>Category</th>
                    <th>Duration</th>
                    <th>Source</th>
                  </tr>
                </thead>
                <tbody>
                  {timelineSlice.map((s) => (
                    <tr key={s.sessionId}>
                      <td>{new Date(s.startTsMs).toLocaleTimeString("en-GB", { hour: "2-digit", minute: "2-digit", hour12: false })}</td>
                      <td>{s.displayName}</td>
                      <td><span className="fd-act-pill-tag">{s.category}</span></td>
                      <td>{formatActivityDuration(s.activeDurationMs)}</td>
                      <td style={{ color: "var(--text-muted)", fontSize: 10 }}>
                        {s.reconciled ? "recovered" : s.identitySource.replace("_", " ")}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
          <PaginationBar
            page={timelinePage}
            pageSize={12}
            total={filteredSessions.length}
            onPageChange={setTimelinePage}
          />
        </div>
      )}

      {tab === "journal" && (
        <div className="fd-sw-card">
          <div className="fd-sw-row" style={{ gap: 8 }}>
            <span className="fd-sw-row-title">Daily Digital Journal</span>
            <input type="date" className="fd-sw-input" value={date} onChange={(e) => setDate(e.target.value)} />
          </div>
          {journal && journal.factualRecap.length > 0 && (
            <div className="fd-sw-row fd-sw-row-col" style={{ gap: 3 }}>
              <div className="fd-sw-row-title" style={{ fontSize: 11.5 }}>Measured Recap</div>
              {journal.factualRecap.map((line, idx) => (
                <div key={idx} className="fd-sw-row-sub">• {line}</div>
              ))}
              {journal.confirmedProjects.length > 0 && (
                <div className="fd-sw-row-sub">Projects: {journal.confirmedProjects.join(", ")}</div>
              )}
            </div>
          )}
          <div className="fd-sw-row fd-sw-row-col" style={{ gap: 8 }}>
            <textarea
              className="fd-sw-input"
              style={{ width: "100%", minHeight: 84, resize: "vertical" }}
              placeholder="Add a personal note or manual correction for this day (stored separately from measured facts)…"
              value={journalNote}
              onChange={(e) => setJournalNote(e.target.value)}
            />
            <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: 8 }}>
              <input
                className="fd-sw-input"
                style={{ flex: 1 }}
                placeholder="Project tags (comma-separated, e.g. AOI, Skripsi)"
                value={journalTags}
                onChange={(e) => setJournalTags(e.target.value)}
              />
              <button type="button" className="fd-sw-btn primary" onClick={() => void handleSaveJournal()}>
                <Save size={12} /> {journalSaved ? "Saved" : "Save note"}
              </button>
            </div>
          </div>
        </div>
      )}

      {tab === "mappings" && (
        <div className="fd-sw-card">
          <div className="fd-sw-row" style={{ gap: 6, flexWrap: "wrap" }}>
            <div className="fd-sw-search-wrap" style={{ flex: 1, minWidth: 150 }}>
              <Search size={12} className="fd-sw-search-icon" />
              <input
                className="fd-sw-input fd-sw-search-input"
                placeholder="Search display name or exe…"
                value={mappingSearch}
                onChange={(e) => setMappingSearch(e.target.value)}
              />
            </div>
            <select className="fd-sw-input" value={mappingCategory} onChange={(e) => setMappingCategory(e.target.value)}>
              {CATEGORIES.map((c) => (
                <option key={c} value={c}>{c === "all" ? "All categories" : c}</option>
              ))}
            </select>
            <select className="fd-sw-input" value={mappingSort} onChange={(e) => setMappingSort(e.target.value as "name" | "key" | "category")}>
              <option value="name">Sort: Name</option>
              <option value="key">Sort: Executable</option>
              <option value="category">Sort: Category</option>
            </select>
            <button type="button" className="fd-sw-btn primary" onClick={openAddMapping}>
              <Plus size={12} /> Add mapping
            </button>
          </div>

          {mappingSlice.length === 0 ? (
            <div className="fd-sw-empty">
              {mappings.length === 0
                ? "No custom app identity mappings yet. Add one to override a resolved product name or category."
                : "No mappings match your search filter."}
            </div>
          ) : (
            mappingSlice.map((m) => (
              <div key={m.matchKey} className="fd-sw-row">
                <div style={{ minWidth: 0 }}>
                  <div className="fd-sw-row-title" style={{ display: "flex", alignItems: "center", gap: 6 }}>
                    <span className="fd-truncate">{m.displayName}</span>
                    <span className="fd-act-pill-tag">{m.category || "auto"}</span>
                    {m.excluded && <span className="fd-act-pill-tag">Excluded</span>}
                  </div>
                  <div className="fd-sw-row-sub fd-truncate" style={{ fontFamily: "var(--font-mono)", fontSize: 10.5 }}>
                    {m.matchKey}
                  </div>
                </div>
                <button
                  type="button"
                  className="fd-sw-order-btn"
                  aria-label={`Edit ${m.displayName}`}
                  title="Edit mapping"
                  onClick={() => openEditMapping(m)}
                >
                  <Pencil size={12} />
                </button>
              </div>
            ))
          )}

          <PaginationBar
            page={mappingPage}
            pageSize={8}
            total={filteredMappings.length}
            onPageChange={setMappingPage}
          />
        </div>
      )}

      <ModalDialog
        open={mappingModalOpen}
        title={editingMappingKey ? "Edit App Mapping" : "Add App Mapping"}
        description="Override how Friday names or classifies an executable."
        onClose={() => setMappingModalOpen(false)}
        footer={
          <>
            <button type="button" className="fd-sw-btn" onClick={() => setMappingModalOpen(false)}>
              Cancel
            </button>
            <button type="button" className="fd-sw-btn primary" onClick={() => void handleSaveMapping()}>
              Save mapping
            </button>
          </>
        }
      >
        <div className="fd-sw-modal-field">
          <label className="fd-sw-row-title">Executable key or full path</label>
          <input
            className="fd-sw-input"
            value={formKey}
            disabled={Boolean(editingMappingKey)}
            placeholder="e.g. VALORANT-Win64-Shipping.exe"
            onChange={(e) => {
              setFormKey(e.target.value);
              setFormError(null);
            }}
          />
        </div>
        <div className="fd-sw-modal-field">
          <label className="fd-sw-row-title">Display name</label>
          <input
            className="fd-sw-input"
            value={formName}
            placeholder="e.g. VALORANT"
            onChange={(e) => {
              setFormName(e.target.value);
              setFormError(null);
            }}
          />
        </div>
        <div className="fd-sw-modal-field">
          <label className="fd-sw-row-title">Category</label>
          <select className="fd-sw-input" value={formCat} onChange={(e) => setFormCat(e.target.value)}>
            {CATEGORIES.filter((c) => c !== "all").map((c) => (
              <option key={c} value={c}>{c}</option>
            ))}
          </select>
        </div>
        <div className="fd-sw-row" style={{ paddingBottom: 0 }}>
          <div>
            <div className="fd-sw-row-title">Exclude from tracking</div>
            <div className="fd-sw-row-sub">Skip recording this app entirely</div>
          </div>
          <ToggleControl checked={formExcl} onChange={setFormExcl} ariaLabel="Exclude mapped app" />
        </div>
        {formError && <div className="fd-sw-error-banner">{formError}</div>}
      </ModalDialog>
    </div>
  );
}
