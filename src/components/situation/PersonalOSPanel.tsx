import * as React from "react";
import { Bell, Compass, Inbox, Layers, Plus, RefreshCw, ShieldCheck, Target } from "lucide-react";

import { Badge } from "@/components/ui/badge";
import { PaginationControls } from "@/components/ui/pagination-controls";
import { ApiAuthError, nexusApi } from "@/lib/api";
import { cn } from "@/lib/utils";
import type {
  AutomationRuleItem,
  PersonalGoalItem,
  PersonalProjectItem,
  ProactiveNotificationItem,
  WorldStateResponse,
} from "@/types/nexus";

export interface PersonalOSPanelProps {
  onAuthRequired: () => void;
}

type OsTab = "world" | "goals" | "proactive" | "inbox";

const IS_JSDOM =
  typeof navigator !== "undefined" && /jsdom/i.test(navigator.userAgent);

export function PersonalOSPanel({ onAuthRequired }: PersonalOSPanelProps) {
  const [tab, setTab] = React.useState<OsTab>("world");
  const [world, setWorld] = React.useState<WorldStateResponse | null>(null);
  const [goals, setGoals] = React.useState<PersonalGoalItem[]>([]);
  const [projects, setProjects] = React.useState<PersonalProjectItem[]>([]);
  const [notices, setNotices] = React.useState<ProactiveNotificationItem[]>([]);
  const [rules, setRules] = React.useState<AutomationRuleItem[]>([]);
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
      const [ws, gl, pr, no, au] = await Promise.all([
        nexusApi.fetchWorldState(refreshWorld),
        nexusApi.fetchGoals(),
        nexusApi.fetchProjects(),
        nexusApi.fetchProactive(),
        nexusApi.fetchOsAutomations(),
      ]);
      setWorld(ws);
      setGoals(gl.goals ?? []);
      setProjects(pr.projects ?? []);
      setNotices(no.notifications ?? []);
      setRules(au.rules ?? []);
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
      const res = await nexusApi.ingestInbox(inboxText.trim());
      setInboxStatus(`Classified as ${res.classification} -> ${res.routed_to}`);
      setInboxText("");
    } catch (err) {
      if (err instanceof ApiAuthError) onAuthRequired();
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

  return (
    <section className="rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-surface)] p-4">
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-[var(--border-subtle)] pb-3">
        <div className="flex items-center gap-2">
          <Compass className="size-4 text-[var(--accent-signal)]" strokeWidth={1.6} />
          <h3 className="text-sm font-semibold text-[var(--text-primary)]">
            Personal OS & Situational Engine
          </h3>
          <Badge variant="neutral" className="text-[10px]">
            {domainEntries.length} domains · {goals.length} goals
          </Badge>
        </div>

        <div className="flex flex-wrap items-center gap-1.5">
          {(
            [
              ["world", "World State", Compass],
              ["goals", "Goals & Projects", Target],
              ["proactive", "Proactive & Rules", Bell],
              ["inbox", "Inbox & Ambient", Inbox],
            ] as const
          ).map(([id, label, Icon]) => (
            <button
              key={id}
              type="button"
              onClick={() => setTab(id)}
              className={cn(
                "inline-flex h-7 items-center gap-1.5 rounded-md border px-2.5 text-xs transition-colors",
                tab === id
                  ? "border-[var(--accent-signal)]/50 bg-[var(--accent-signal)]/15 text-[var(--accent-soft)]"
                  : "border-[var(--border-subtle)] bg-[var(--bg-elevated)] text-[var(--text-secondary)] hover:text-[var(--text-primary)]",
              )}
            >
              <Icon className="size-3.5" strokeWidth={1.5} />
              <span>{label}</span>
            </button>
          ))}

          <button
            type="button"
            onClick={() => void loadAll(true)}
            disabled={loading}
            className="inline-flex h-7 items-center gap-1 rounded-md border border-[var(--border-subtle)] bg-[var(--bg-elevated)] px-2 text-xs text-[var(--text-secondary)] hover:text-[var(--text-primary)] disabled:opacity-50"
          >
            <RefreshCw className={cn("size-3", loading && "animate-spin")} />
            <span>Sync</span>
          </button>
        </div>
      </div>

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
          <form onSubmit={(e) => void handleInboxSubmit(e)} className="flex gap-2">
            <input
              type="text"
              value={inboxText}
              onChange={(e) => setInboxText(e.target.value)}
              placeholder="Universal Inbox: drop a task, URL, note, or memory correction..."
              className="h-8 flex-1 rounded-md border border-[var(--border-subtle)] bg-[var(--bg-elevated)] px-2.5 text-xs text-[var(--text-primary)] placeholder:text-[var(--text-muted)]"
            />
            <button
              type="submit"
              className="inline-flex h-8 items-center gap-1 rounded-md border border-[var(--accent-signal)]/40 bg-[var(--accent-signal)]/15 px-3 text-xs font-medium text-[var(--accent-soft)]"
            >
              <Layers className="size-3.5" />
              <span>Ingest</span>
            </button>
          </form>
          {inboxStatus && <p className="text-[11px] text-emerald-400">{inboxStatus}</p>}
          <div className="flex items-center justify-between rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-elevated)] p-2.5 text-xs">
            <div className="flex items-center gap-2">
              <ShieldCheck className="size-4 text-[var(--accent-signal)]" />
              <span>Opt-in Session-Scoped Ambient Context</span>
            </div>
            <button
              type="button"
              onClick={() => void handleToggleAmbient()}
              className={cn(
                "rounded-md border px-2.5 py-1 text-[11px] font-medium",
                ambientOn
                  ? "border-emerald-500/40 bg-emerald-500/15 text-emerald-300"
                  : "border-[var(--border-subtle)] bg-[var(--bg-surface)] text-[var(--text-secondary)]",
              )}
            >
              {ambientOn ? "Active (Revoke)" : "Disabled (Opt-In)"}
            </button>
          </div>
        </div>
      )}
    </section>
  );
}
