import * as React from "react";
import {
  AlertCircle,
  BookOpen,
  Bug,
  CheckCircle2,
  FileText,
  Image as ImageIcon,
  Radar,
  RefreshCw,
  Save,
  Search,
  ShieldAlert,
  ShieldCheck,
  Terminal,
  Trash2,
  Upload,
} from "lucide-react";

import { ApiAuthError, buildHeaders, ensureOk } from "@/lib/api/http";
import { cn } from "@/lib/utils";

interface BugBountyViewProps {
  onAuthRequired?: () => void;
  onAskFriday?: (prompt: string) => void;
}

type TabId = "overview" | "scope" | "findings" | "evidence" | "reports" | "learning";

interface OverviewResponse {
  ok: boolean;
  enabled: boolean;
  isolated_db_path: string;
  counts: Record<string, number>;
  rewards_total_usd: number;
  recent_audit: Array<{
    id: number;
    action: string;
    target: string;
    allowed: boolean;
    reason: string;
    created_at: string;
  }>;
}

interface ProgramItem {
  id: string;
  platform: string;
  handle: string;
  name: string;
  program_type: string;
  safe_harbor: boolean;
  status: string;
  reward_min: number;
  reward_max: number;
  in_scope: string[];
  out_of_scope: string[];
  automation_policy: string;
  rate_limit_rps: number;
}

interface FindingItem {
  id: string;
  program_id: string;
  asset: string;
  title: string;
  vuln_class: string;
  severity: string;
  status: string;
  confidence: string;
  lesson_id: string;
  reward_amount: number;
  repro_steps?: string[];
  proven_impact?: string;
  impact?: string;
}

interface EvidenceItem {
  id: string;
  finding_id: string;
  kind: string;
  label: string;
  content_redacted: string;
  sha256: string;
  mime_type: string;
  file_size: number;
  storage_relpath: string;
  created_at: string;
}

interface EvidenceGate {
  ready: boolean;
  required: string[];
  missing: Array<{ requirement: string; reason: string }>;
  active_evidence_count: number;
}

interface ReportItem {
  id: string;
  finding_id: string;
  title: string;
  platform: string;
  severity: string;
  status: string;
  markdown_body: string;
  redaction_verified: boolean;
}

interface LessonItem {
  id: string;
  title: string;
  difficulty: string;
  summary: string;
  reference_url: string;
  lab_hint: string;
  status: string;
}

interface OperationsStatus {
  worker_running: boolean;
  worker_state: string;
  idle_reason?: string;
  current_stage?: string;
  last_stage?: string;
  assets_processed?: number;
  scheduler_active: boolean;
  last_success_at: string;
  next_tick_at: string;
  next_scheduled_research_at?: string;
  queue_counts: Record<string, number>;
  notifications: Array<{
    id: string;
    severity: string;
    title: string;
    what_happened: string;
    action_required: string;
    link_tab: string;
  }>;
  llm_routing?: {
    configured: boolean;
    source: string;
    model: string;
    daily_tokens_used: number;
    daily_token_budget: number;
    budget_exhausted: boolean;
  } | null;
}

const FINDING_STATUS_OPTIONS = [
  "candidate",
  "needs_review",
  "validating",
  "validated",
  "false_positive",
  "rejected",
  "report_ready",
  "triaged",
  "resolved",
  "closed",
];

async function bbFetch<T>(path: string, init?: RequestInit): Promise<T> {
  const method = init?.method ?? "GET";
  const isFormData = typeof FormData !== "undefined" && init?.body instanceof FormData;
  const headers = buildHeaders(method, Boolean(init?.body) && !isFormData, true);
  const resp = await fetch(path, { ...init, headers, credentials: "include" });
  await ensureOk(resp);
  return (await resp.json()) as T;
}

export default function BugBountyView({ onAuthRequired, onAskFriday }: BugBountyViewProps) {
  const [tab, setTab] = React.useState<TabId>("overview");
  const [loading, setLoading] = React.useState(true);
  const [error, setError] = React.useState<string | null>(null);
  const [notice, setNotice] = React.useState<string | null>(null);

  const [overview, setOverview] = React.useState<OverviewResponse | null>(null);
  const [programs, setPrograms] = React.useState<ProgramItem[]>([]);
  const [findings, setFindings] = React.useState<FindingItem[]>([]);
  const [evidence, setEvidence] = React.useState<EvidenceItem[]>([]);
  const [reports, setReports] = React.useState<ReportItem[]>([]);
  const [lessons, setLessons] = React.useState<LessonItem[]>([]);
  const [ops, setOps] = React.useState<OperationsStatus | null>(null);

  // Selection & filter states
  const [scopeProgramId, setScopeProgramId] = React.useState("");
  const [scopeTarget, setScopeTarget] = React.useState("127.0.0.1");
  const [scopeResult, setScopeResult] = React.useState<{ allowed: boolean; reason: string } | null>(null);

  const [findingQuery, setFindingQuery] = React.useState("");
  const [findingStatusFilter, setFindingStatusFilter] = React.useState("all");
  const [selectedFindingId, setSelectedFindingId] = React.useState("");
  const [selectedGate, setSelectedGate] = React.useState<EvidenceGate | null>(null);

  // Evidence forms
  const [evFindingId, setEvFindingId] = React.useState("");
  const [evLabel, setEvLabel] = React.useState("");
  const [evContent, setEvContent] = React.useState("");
  const [evVerifyMap, setEvVerifyMap] = React.useState<Record<string, boolean>>({});
  const [uploadFile, setUploadFile] = React.useState<File | null>(null);

  // Report editing
  const [selectedReport, setSelectedReport] = React.useState<ReportItem | null>(null);
  const [reportDraftText, setReportDraftText] = React.useState("");
  const [savingReport, setSavingReport] = React.useState(false);

  const loadAll = React.useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const [ov, pg, fn, rp, ls, op] = await Promise.all([
        bbFetch<OverviewResponse>("/api/bugbounty/overview"),
        bbFetch<{ programs: ProgramItem[] }>("/api/bugbounty/programs"),
        bbFetch<{ findings: FindingItem[] }>("/api/bugbounty/findings"),
        bbFetch<{ reports: ReportItem[] }>("/api/bugbounty/reports"),
        bbFetch<{ lessons: LessonItem[] }>("/api/bugbounty/learning"),
        bbFetch<OperationsStatus>("/api/bugbounty/operations").catch(() => null),
      ]);
      setOverview(ov);
      setPrograms(pg.programs);
      setFindings(fn.findings);
      setReports(rp.reports);
      setLessons(ls.lessons);
      if (op) setOps(op);
      if (pg.programs.length > 0) {
        setScopeProgramId((prev) => prev || pg.programs[0].id);
      }
      if (fn.findings.length > 0) {
        setSelectedFindingId((prev) => prev || fn.findings[0].id);
        setEvFindingId((prev) => prev || fn.findings[0].id);
      }
      if (rp.reports.length > 0) {
        setSelectedReport((prev) => prev ?? rp.reports[0]);
        setReportDraftText((prev) => prev || rp.reports[0].markdown_body);
      }
    } catch (err) {
      if (err instanceof ApiAuthError && err.recoverable) {
        onAuthRequired?.();
      }
      setError(err instanceof Error ? err.message : "Failed to load Bug Bounty Research Engine.");
    } finally {
      setLoading(false);
    }
  }, [onAuthRequired]);

  const loadEvidence = React.useCallback(async (findingId?: string) => {
    try {
      const qs = findingId ? `?finding_id=${encodeURIComponent(findingId)}` : "";
      const res = await bbFetch<{ evidence: EvidenceItem[] }>(`/api/bugbounty/evidence${qs}`);
      setEvidence(res.evidence);
    } catch {
      // Surface only on explicit user actions to keep background view calm
    }
  }, []);

  const loadFindingGate = React.useCallback(async (findingId: string) => {
    if (!findingId) {
      setSelectedGate(null);
      return;
    }
    try {
      const res = await bbFetch<{ evidence_gate: EvidenceGate }>(`/api/bugbounty/findings/${findingId}`);
      setSelectedGate(res.evidence_gate);
    } catch {
      setSelectedGate(null);
    }
  }, []);

  React.useEffect(() => {
    void loadAll();
  }, [loadAll]);

  React.useEffect(() => {
    if (tab === "evidence") {
      void loadEvidence(evFindingId || undefined);
    }
  }, [tab, evFindingId, loadEvidence]);

  React.useEffect(() => {
    if (tab === "findings" && selectedFindingId) {
      void loadFindingGate(selectedFindingId);
    }
  }, [tab, selectedFindingId, loadFindingGate]);

  const filteredFindings = React.useMemo(() => {
    return findings.filter((f) => {
      if (findingStatusFilter !== "all" && f.status !== findingStatusFilter) return false;
      if (findingQuery.trim()) {
        const q = findingQuery.toLowerCase();
        return (
          f.title.toLowerCase().includes(q) ||
          f.vuln_class.toLowerCase().includes(q) ||
          f.asset.toLowerCase().includes(q)
        );
      }
      return true;
    });
  }, [findings, findingQuery, findingStatusFilter]);

  const selectedFinding = findings.find((f) => f.id === selectedFindingId) ?? null;

  const handleScopeCheck = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!scopeProgramId || !scopeTarget.trim()) return;
    try {
      const res = await bbFetch<{ allowed: boolean; reason: string }>("/api/bugbounty/scope/check", {
        method: "POST",
        body: JSON.stringify({ program_id: scopeProgramId, target: scopeTarget.trim() }),
      });
      setScopeResult(res);
    } catch (err) {
      setScopeResult({ allowed: false, reason: err instanceof Error ? err.message : "Scope check failed." });
    }
  };

  const handleFindingStatusChange = async (findingId: string, status: string) => {
    setError(null);
    setNotice(null);
    try {
      await bbFetch(`/api/bugbounty/findings/${findingId}`, {
        method: "PATCH",
        body: JSON.stringify({ status, confidence: status === "validated" || status === "report_ready" ? "high" : "medium" }),
      });
      setNotice(`Finding status updated to "${status}".`);
      await loadAll();
      await loadFindingGate(findingId);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Status update blocked.");
    }
  };

  const handleAddHttpEvidence = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!evFindingId || !evLabel.trim() || !evContent.trim()) return;
    setError(null);
    try {
      await bbFetch("/api/bugbounty/evidence", {
        method: "POST",
        body: JSON.stringify({ finding_id: evFindingId, kind: "http_artifact", label: evLabel.trim(), content: evContent }),
      });
      setEvLabel("");
      setEvContent("");
      setNotice("Sanitized HTTP artifact saved with SHA-256 hash.");
      await loadEvidence(evFindingId);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to save HTTP evidence.");
    }
  };

  const handleUploadEvidence = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!evFindingId || !uploadFile) return;
    setError(null);
    try {
      const contentBase64 = await new Promise<string>((resolve, reject) => {
        const reader = new FileReader();
        reader.onload = () => resolve(String(reader.result || ""));
        reader.onerror = () => reject(new Error("Failed to read file."));
        reader.readAsDataURL(uploadFile);
      });
      await bbFetch("/api/bugbounty/evidence/upload", {
        method: "POST",
        body: JSON.stringify({
          finding_id: evFindingId,
          label: evLabel.trim() || uploadFile.name,
          filename: uploadFile.name,
          content_base64: contentBase64,
        }),
      });
      setUploadFile(null);
      setEvLabel("");
      setNotice("Media evidence uploaded, validated, and hashed.");
      await loadEvidence(evFindingId);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Upload rejected.");
    }
  };

  const handleVerifyEvidence = async (id: string) => {
    try {
      const res = await bbFetch<{ ok: boolean }>(`/api/bugbounty/evidence/${id}/verify`, { method: "POST" });
      setEvVerifyMap((prev) => ({ ...prev, [id]: res.ok }));
    } catch {
      setEvVerifyMap((prev) => ({ ...prev, [id]: false }));
    }
  };

  const handleDeleteEvidence = async (id: string) => {
    setError(null);
    try {
      await bbFetch(`/api/bugbounty/evidence/${id}`, { method: "DELETE" });
      setNotice("Evidence soft-deleted and audited.");
      await loadEvidence(evFindingId || undefined);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to delete evidence.");
    }
  };

  const handleSaveReport = async () => {
    if (!selectedReport) return;
    setSavingReport(true);
    setError(null);
    try {
      const res = await bbFetch<{ report: ReportItem }>(`/api/bugbounty/reports/${selectedReport.id}`, {
        method: "PATCH",
        body: JSON.stringify({ markdown_body: reportDraftText }),
      });
      setSelectedReport(res.report);
      setReportDraftText(res.report.markdown_body);
      setNotice("Report draft saved and re-verified for secret redaction.");
      await loadAll();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to save report draft.");
    } finally {
      setSavingReport(false);
    }
  };

  const handleLessonToggle = async (lesson: LessonItem) => {
    const next = lesson.status === "completed" ? "in_progress" : "completed";
    try {
      await bbFetch("/api/bugbounty/learning/progress", {
        method: "POST",
        body: JSON.stringify({ lesson_id: lesson.id, status: next }),
      });
      void loadAll();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to update learning progress.");
    }
  };

  const handleAckNotification = async (id: string) => {
    try {
      await bbFetch(`/api/bugbounty/notifications/${id}/ack`, { method: "POST" });
      await loadAll();
    } catch {
      // keep calm
    }
  };

  const tabs: Array<{ id: TabId; label: string; icon: React.ComponentType<{ className?: string }> }> = [
    { id: "overview", label: "Overview", icon: Bug },
    { id: "scope", label: "Scope & Policy", icon: ShieldCheck },
    { id: "findings", label: "Findings", icon: ShieldAlert },
    { id: "evidence", label: "Evidence", icon: ImageIcon },
    { id: "reports", label: "Reports", icon: FileText },
    { id: "learning", label: "Learning Lab", icon: BookOpen },
  ];

  const counts = overview?.counts ?? {};

  return (
    <div className="flex h-full min-h-0 w-full flex-1 flex-col bg-[var(--bg-base)] lg:overflow-hidden">
      <header className="shrink-0 border-b border-[var(--border-default)] bg-[var(--surface-1)] px-5 py-3">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div className="flex items-center gap-3">
            <div className="flex size-8 items-center justify-center rounded-md border border-[var(--border-strong)] bg-[var(--surface-2)] text-[var(--memphis-coral)]">
              <Bug className="size-4" />
            </div>
            <div>
              <h1 className="font-[var(--font-display)] text-[15px] font-semibold tracking-tight text-[var(--text-primary)]">
                Bug Bounty Research Engine
              </h1>
              <p className="font-[var(--font-mono)] text-[11px] text-[var(--text-muted)]">
                Isolated store · Fail-closed policy · Manual submission only
              </p>
            </div>
          </div>

          <div className="flex items-center gap-2">
            {onAskFriday && (
              <button
                type="button"
                onClick={() => onAskFriday("Summarize my isolated bug bounty workspace and suggest my next authorized learning step.")}
                className="inline-flex items-center gap-1.5 rounded-md border border-[var(--border-default)] bg-[var(--surface-2)] px-3 py-1.5 text-xs font-medium text-[var(--text-primary)] hover:border-[var(--border-strong)]"
              >
                <Terminal className="size-3.5" />
                Ask Friday
              </button>
            )}
            <button
              type="button"
              onClick={() => void loadAll()}
              disabled={loading}
              className="inline-flex items-center gap-1.5 rounded-md border border-[var(--border-default)] bg-[var(--surface-2)] px-3 py-1.5 text-xs font-medium text-[var(--text-primary)] hover:border-[var(--border-strong)] disabled:opacity-50"
            >
              <RefreshCw className={cn("size-3.5", loading && "animate-spin")} />
              Refresh
            </button>
          </div>
        </div>

        <nav className="mt-3 flex flex-wrap gap-1">
          {tabs.map(({ id, label, icon: Icon }) => (
            <button
              key={id}
              type="button"
              onClick={() => setTab(id)}
              className={cn(
                "inline-flex items-center gap-1.5 rounded-md px-3 py-1.5 text-xs font-medium transition-colors",
                tab === id
                  ? "bg-[var(--surface-3)] text-[var(--text-primary)] ring-1 ring-[var(--border-strong)]"
                  : "text-[var(--text-secondary)] hover:bg-[var(--surface-2)] hover:text-[var(--text-primary)]",
              )}
            >
              <Icon className="size-3.5" />
              {label}
            </button>
          ))}
        </nav>
      </header>

      <div className="min-h-0 flex-1 overflow-y-auto p-5">
        {error && (
          <div role="alert" className="mb-4 flex items-center gap-2 rounded-md border border-[var(--memphis-coral)]/50 bg-[var(--memphis-coral-bg)] px-3 py-2 text-xs text-[var(--status-danger-text)]">
            <AlertCircle className="size-3.5 shrink-0" />
            <span>{error}</span>
          </div>
        )}
        {notice && (
          <div className="mb-4 flex items-center justify-between rounded-md border border-[var(--memphis-teal)]/50 bg-[var(--memphis-teal-bg)] px-3 py-2 text-xs text-[var(--status-success-text)]">
            <span>{notice}</span>
            <button type="button" onClick={() => setNotice(null)} className="text-[11px] underline">
              Dismiss
            </button>
          </div>
        )}

        {tab === "overview" && (
          <div className="grid gap-4 lg:grid-cols-12">
            <div className="grid grid-cols-2 gap-3 sm:grid-cols-4 lg:col-span-12">
              {[
                { label: "Programs", value: counts.programs ?? 0 },
                { label: "Authorized", value: counts.authorized_programs ?? 0 },
                { label: "Validated Bugs", value: counts.findings_validated ?? 0 },
                { label: "Rewards (USD)", value: `$${overview?.rewards_total_usd ?? 0}` },
              ].map((stat) => (
                <div key={stat.label} className="rounded-md border border-[var(--border-default)] bg-[var(--surface-1)] p-3.5">
                  <div className="font-[var(--font-mono)] text-[10px] uppercase tracking-wider text-[var(--text-muted)]">
                    {stat.label}
                  </div>
                  <div className="mt-1 font-[var(--font-display)] text-xl font-semibold text-[var(--text-primary)]">
                    {stat.value}
                  </div>
                </div>
              ))}
            </div>

            {ops && (
              <section className="rounded-md border border-[var(--border-default)] bg-[var(--surface-1)] px-4 py-3 lg:col-span-12">
                <div className="flex flex-wrap items-center justify-between gap-3 text-xs">
                  <div className="flex flex-wrap items-center gap-4 font-[var(--font-mono)] text-[11px]">
                    <span>Worker: <strong className={ops.worker_running ? "text-[var(--status-success-text)]" : "text-[var(--status-warning-text)]"}>{ops.worker_state}</strong></span>
                    <span>Stage: <strong>{ops.current_stage || ops.last_stage || "—"}</strong></span>
                    <span>Assets: <strong>{ops.assets_processed ?? 0}</strong></span>
                    <span>Queue: <strong>{ops.queue_counts.queued ?? 0} queued / {ops.queue_counts.completed ?? 0} done</strong></span>
                    {ops.llm_routing && (
                      <span>LLM: <strong>{ops.llm_routing.configured ? `${ops.llm_routing.source} (${ops.llm_routing.model})` : "unconfigured"}</strong> · {ops.llm_routing.daily_tokens_used}/{ops.llm_routing.daily_token_budget} tok</span>
                    )}
                  </div>
                  {ops.next_scheduled_research_at && (
                    <span className="font-[var(--font-mono)] text-[10px] text-[var(--text-muted)]">Next cycle: {ops.next_scheduled_research_at.slice(0, 19)}Z</span>
                  )}
                </div>
                {ops.idle_reason && (
                  <p className="mt-1.5 text-[11px] text-[var(--text-muted)]">{ops.idle_reason}</p>
                )}
                {ops.notifications.length > 0 && (
                  <div className="mt-2.5 space-y-1.5 border-t border-[var(--border-subtle)] pt-2.5">
                    {ops.notifications.map((n) => (
                      <div key={n.id} className="flex flex-wrap items-center justify-between gap-2 rounded border border-[var(--memphis-mustard)]/40 bg-[var(--memphis-mustard-bg)] px-3 py-1.5 text-xs">
                        <div>
                          <strong className="text-[var(--text-primary)]">{n.title}</strong>
                          <span className="ml-2 text-[var(--text-secondary)]">{n.action_required}</span>
                        </div>
                        <button type="button" onClick={() => void handleAckNotification(n.id)} className="rounded border border-[var(--border-default)] bg-[var(--surface-1)] px-2 py-0.5 text-[10px] font-medium text-[var(--text-primary)]">
                          Acknowledge
                        </button>
                      </div>
                    ))}
                  </div>
                )}
              </section>
            )}

            <section className="rounded-md border border-[var(--border-default)] bg-[var(--surface-1)] p-4 lg:col-span-7">
              <div className="flex items-center justify-between">
                <h2 className="text-sm font-semibold text-[var(--text-primary)]">Registered Programs</h2>
                <span className="font-[var(--font-mono)] text-[11px] text-[var(--text-muted)]">{programs.length} total</span>
              </div>
              <div className="mt-3 space-y-2">
                {programs.map((p) => (
                  <div key={p.id} className="flex items-center justify-between gap-3 rounded border border-[var(--border-subtle)] bg-[var(--surface-2)] px-3 py-2.5">
                    <div className="min-w-0">
                      <div className="truncate text-sm font-medium text-[var(--text-primary)]">{p.name}</div>
                      <div className="font-[var(--font-mono)] text-[11px] text-[var(--text-muted)]">
                        {p.platform}:{p.handle} · {p.program_type} · max {p.rate_limit_rps} rps
                      </div>
                    </div>
                    <span className="shrink-0 rounded border border-[var(--border-default)] bg-[var(--surface-1)] px-2 py-0.5 font-[var(--font-mono)] text-[10px] uppercase text-[var(--text-secondary)]">
                      {p.status}
                    </span>
                  </div>
                ))}
                {programs.length === 0 && <p className="text-xs text-[var(--text-muted)]">No programs registered yet.</p>}
              </div>
            </section>

            <section className="rounded-md border border-[var(--border-default)] bg-[var(--surface-1)] p-4 lg:col-span-5">
              <h2 className="flex items-center gap-1.5 text-sm font-semibold text-[var(--text-primary)]">
                <Radar className="size-4 text-[var(--text-secondary)]" />
                Recent Policy Audit
              </h2>
              <div className="mt-3 max-h-64 space-y-1.5 overflow-y-auto pr-1">
                {(overview?.recent_audit ?? []).map((entry) => (
                  <div key={entry.id} className="rounded border border-[var(--border-subtle)] bg-[var(--surface-2)] px-2.5 py-1.5 text-[11px]">
                    <div className="flex items-center justify-between font-[var(--font-mono)]">
                      <span className="text-[var(--text-primary)]">{entry.action}</span>
                      <span className={entry.allowed ? "text-[var(--status-success-text)]" : "text-[var(--status-danger-text)]"}>
                        {entry.allowed ? "ALLOW" : "DENY"}
                      </span>
                    </div>
                    <div className="truncate text-[var(--text-muted)]">{entry.reason}</div>
                  </div>
                ))}
                {(overview?.recent_audit ?? []).length === 0 && <p className="text-xs text-[var(--text-muted)]">No audit events recorded yet.</p>}
              </div>
            </section>
          </div>
        )}

        {tab === "scope" && (
          <div className="grid gap-4 lg:grid-cols-12">
            <form onSubmit={(e) => void handleScopeCheck(e)} className="rounded-md border border-[var(--border-default)] bg-[var(--surface-1)] p-4 lg:col-span-6">
              <h2 className="text-sm font-semibold text-[var(--text-primary)]">Deterministic Scope Check</h2>
              <p className="mt-1 text-xs text-[var(--text-muted)]">
                Scope enforcement runs outside the LLM and fails closed on ambiguous, obfuscated, or out-of-scope hosts.
              </p>
              <div className="mt-3 space-y-3">
                <select
                  value={scopeProgramId}
                  onChange={(e) => setScopeProgramId(e.target.value)}
                  className="w-full rounded border border-[var(--border-default)] bg-[var(--surface-2)] px-3 py-2 text-xs text-[var(--text-primary)]"
                >
                  {programs.map((p) => (
                    <option key={p.id} value={p.id}>{p.name} ({p.platform})</option>
                  ))}
                </select>
                <input
                  type="text"
                  value={scopeTarget}
                  onChange={(e) => setScopeTarget(e.target.value)}
                  placeholder="https://app.example.com"
                  className="w-full rounded border border-[var(--border-default)] bg-[var(--surface-2)] px-3 py-2 font-[var(--font-mono)] text-xs text-[var(--text-primary)]"
                />
                <button
                  type="submit"
                  className="rounded-md border border-[var(--border-strong)] bg-[var(--surface-2)] px-4 py-1.5 text-xs font-medium text-[var(--text-primary)] hover:bg-[var(--surface-3)]"
                >
                  Verify Scope
                </button>
              </div>
              {scopeResult && (
                <div className={cn("mt-3 rounded border p-2.5 text-xs", scopeResult.allowed ? "border-[var(--memphis-teal)]/50 bg-[var(--memphis-teal-bg)] text-[var(--status-success-text)]" : "border-[var(--memphis-coral)]/50 bg-[var(--memphis-coral-bg)] text-[var(--status-danger-text)]")}>
                  <strong>{scopeResult.allowed ? "ALLOWED:" : "DENIED:"}</strong> {scopeResult.reason}
                </div>
              )}
            </form>

            <div className="rounded-md border border-[var(--border-default)] bg-[var(--surface-1)] p-4 lg:col-span-6">
              <h2 className="text-sm font-semibold text-[var(--text-primary)]">Safety Boundaries</h2>
              <ul className="mt-3 space-y-1.5 text-xs text-[var(--text-secondary)]">
                <li>• Dedicated SQLite database: <code className="font-[var(--font-mono)]">{overview?.isolated_db_path ?? "bugbounty.db"}</code></li>
                <li>• Out-of-scope rules override wildcards; apex excluded from <code className="font-[var(--font-mono)]">*.domain</code>.</li>
                <li>• Rejects obfuscated IPs, userinfo <code className="font-[var(--font-mono)]">@</code>, backslashes, and third-party SaaS.</li>
                <li>• Active testing requires explicit human approval; submission is manual only.</li>
              </ul>
            </div>
          </div>
        )}

        {tab === "findings" && (
          <div className="grid gap-4 lg:grid-cols-12">
            <div className="rounded-md border border-[var(--border-default)] bg-[var(--surface-1)] p-4 lg:col-span-7">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <h2 className="text-sm font-semibold text-[var(--text-primary)]">Findings ({filteredFindings.length})</h2>
                <div className="flex items-center gap-2">
                  <div className="relative">
                    <Search className="pointer-events-none absolute left-2 top-1/2 size-3.5 -translate-y-1/2 text-[var(--text-muted)]" />
                    <input
                      value={findingQuery}
                      onChange={(e) => setFindingQuery(e.target.value)}
                      placeholder="Filter findings..."
                      className="w-40 rounded border border-[var(--border-default)] bg-[var(--surface-2)] py-1 pl-7 pr-2 text-xs text-[var(--text-primary)]"
                    />
                  </div>
                  <select
                    value={findingStatusFilter}
                    onChange={(e) => setFindingStatusFilter(e.target.value)}
                    className="rounded border border-[var(--border-default)] bg-[var(--surface-2)] px-2 py-1 text-xs text-[var(--text-primary)]"
                  >
                    <option value="all">All statuses</option>
                    {FINDING_STATUS_OPTIONS.map((s) => <option key={s} value={s}>{s}</option>)}
                  </select>
                </div>
              </div>

              <div className="mt-3 space-y-2">
                {filteredFindings.map((f) => (
                  <button
                    key={f.id}
                    type="button"
                    onClick={() => setSelectedFindingId(f.id)}
                    className={cn(
                      "flex w-full items-center justify-between gap-2 rounded border px-3 py-2.5 text-left text-xs",
                      selectedFindingId === f.id
                        ? "border-[var(--border-strong)] bg-[var(--surface-3)]"
                        : "border-[var(--border-subtle)] bg-[var(--surface-2)] hover:border-[var(--border-default)]",
                    )}
                  >
                    <div className="min-w-0">
                      <div className="truncate font-medium text-[var(--text-primary)]">{f.title}</div>
                      <div className="font-[var(--font-mono)] text-[11px] text-[var(--text-muted)]">
                        {f.vuln_class} · {f.asset}
                      </div>
                    </div>
                    <div className="flex shrink-0 items-center gap-1.5 font-[var(--font-mono)] text-[10px] uppercase">
                      <span className="rounded border border-[var(--border-default)] px-1.5 py-0.5 text-[var(--text-secondary)]">{f.severity}</span>
                      <span className="rounded border border-[var(--border-default)] px-1.5 py-0.5 text-[var(--text-primary)]">{f.status}</span>
                    </div>
                  </button>
                ))}
                {filteredFindings.length === 0 && (
                  <p className="text-xs text-[var(--text-muted)]">No matching findings. New scanner outputs always start as candidates until manually validated.</p>
                )}
              </div>
            </div>

            <div className="rounded-md border border-[var(--border-default)] bg-[var(--surface-1)] p-4 lg:col-span-5">
              <h2 className="text-sm font-semibold text-[var(--text-primary)]">Quality Gate & Lifecycle</h2>
              {selectedFinding ? (
                <div className="mt-3 space-y-3 text-xs">
                  <div>
                    <div className="font-medium text-[var(--text-primary)]">{selectedFinding.title}</div>
                    <div className="font-[var(--font-mono)] text-[11px] text-[var(--text-muted)]">Confidence: {selectedFinding.confidence} · Current: {selectedFinding.status}</div>
                  </div>
                  <div className="flex flex-wrap items-center gap-2">
                    <label className="text-[11px] text-[var(--text-muted)]">Transition to:</label>
                    <select
                      value={selectedFinding.status}
                      onChange={(e) => void handleFindingStatusChange(selectedFinding.id, e.target.value)}
                      className="rounded border border-[var(--border-default)] bg-[var(--surface-2)] px-2 py-1 text-xs text-[var(--text-primary)]"
                    >
                      {FINDING_STATUS_OPTIONS.map((s) => <option key={s} value={s}>{s}</option>)}
                    </select>
                  </div>
                  {selectedGate && (
                    <div className={cn("rounded border p-2.5", selectedGate.ready ? "border-[var(--memphis-teal)]/50 bg-[var(--memphis-teal-bg)]" : "border-[var(--memphis-mustard)]/50 bg-[var(--memphis-mustard-bg)]")}>
                      <div className="font-semibold text-[var(--text-primary)]">
                        {selectedGate.ready ? "Report-Ready Gate: Passed" : "Missing Before Report Ready"}
                      </div>
                      {!selectedGate.ready && (
                        <ul className="mt-1.5 space-y-1 text-[11px] text-[var(--text-secondary)]">
                          {selectedGate.missing.map((m) => <li key={m.requirement}>• {m.reason}</li>)}
                        </ul>
                      )}
                    </div>
                  )}
                </div>
              ) : (
                <p className="mt-3 text-xs text-[var(--text-muted)]">Select a finding to inspect its evidence gate and lifecycle.</p>
              )}
            </div>
          </div>
        )}

        {tab === "evidence" && (
          <div className="grid gap-4 lg:grid-cols-12">
            <div className="space-y-4 lg:col-span-5">
              <form onSubmit={(e) => void handleAddHttpEvidence(e)} className="rounded-md border border-[var(--border-default)] bg-[var(--surface-1)] p-4">
                <h2 className="text-sm font-semibold text-[var(--text-primary)]">Attach Sanitized HTTP Artifact</h2>
                <p className="mt-0.5 text-[11px] text-[var(--text-muted)]">Tokens, cookies, API keys, and JWTs are automatically redacted before storage.</p>
                <div className="mt-3 space-y-2.5">
                  <select value={evFindingId} onChange={(e) => setEvFindingId(e.target.value)} className="w-full rounded border border-[var(--border-default)] bg-[var(--surface-2)] px-2.5 py-1.5 text-xs text-[var(--text-primary)]">
                    <option value="">Select finding...</option>
                    {findings.map((f) => <option key={f.id} value={f.id}>{f.title}</option>)}
                  </select>
                  <input value={evLabel} onChange={(e) => setEvLabel(e.target.value)} placeholder="Label (e.g. Cross-account GET)" className="w-full rounded border border-[var(--border-default)] bg-[var(--surface-2)] px-2.5 py-1.5 text-xs text-[var(--text-primary)]" />
                  <textarea value={evContent} onChange={(e) => setEvContent(e.target.value)} rows={4} placeholder="GET /api/v1/resource/1 HTTP/1.1..." className="w-full rounded border border-[var(--border-default)] bg-[var(--surface-2)] px-2.5 py-1.5 font-[var(--font-mono)] text-[11px] text-[var(--text-primary)]" />
                  <button type="submit" disabled={!evFindingId} className="rounded border border-[var(--border-strong)] bg-[var(--surface-2)] px-3 py-1.5 text-xs font-medium text-[var(--text-primary)] disabled:opacity-50">Save HTTP Artifact</button>
                </div>
              </form>

              <form onSubmit={(e) => void handleUploadEvidence(e)} className="rounded-md border border-[var(--border-default)] bg-[var(--surface-1)] p-4">
                <h2 className="flex items-center gap-1.5 text-sm font-semibold text-[var(--text-primary)]">
                  <Upload className="size-3.5" />
                  Upload Screenshot / Video
                </h2>
                <p className="mt-0.5 text-[11px] text-[var(--text-muted)]">PNG/JPG/WebP (≤5 MB) or MP4/WebM (≤25 MB), verified by magic bytes.</p>
                <div className="mt-3 space-y-2.5">
                  <input type="file" accept="image/png,image/jpeg,image/webp,video/mp4,video/webm" onChange={(e) => setUploadFile(e.target.files?.[0] ?? null)} className="w-full text-xs text-[var(--text-secondary)]" />
                  <button type="submit" disabled={!evFindingId || !uploadFile} className="rounded border border-[var(--border-strong)] bg-[var(--surface-2)] px-3 py-1.5 text-xs font-medium text-[var(--text-primary)] disabled:opacity-50">Upload Evidence</button>
                </div>
              </form>
            </div>

            <div className="rounded-md border border-[var(--border-default)] bg-[var(--surface-1)] p-4 lg:col-span-7">
              <h2 className="text-sm font-semibold text-[var(--text-primary)]">Stored Evidence ({evidence.length})</h2>
              <div className="mt-3 space-y-2.5">
                {evidence.map((ev) => (
                  <div key={ev.id} className="rounded border border-[var(--border-subtle)] bg-[var(--surface-2)] p-3 text-xs">
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <div>
                        <span className="font-medium text-[var(--text-primary)]">{ev.label}</span>
                        <span className="ml-2 font-[var(--font-mono)] text-[10px] uppercase text-[var(--text-muted)]">{ev.kind} · {ev.mime_type}</span>
                      </div>
                      <div className="flex items-center gap-2">
                        <button type="button" onClick={() => void handleVerifyEvidence(ev.id)} className="rounded border border-[var(--border-default)] px-2 py-0.5 text-[10px] text-[var(--text-secondary)] hover:text-[var(--text-primary)]">
                          {evVerifyMap[ev.id] === undefined ? "Verify SHA-256" : evVerifyMap[ev.id] ? "Integrity OK" : "Mismatch!"}
                        </button>
                        <button type="button" onClick={() => void handleDeleteEvidence(ev.id)} aria-label="Delete evidence" className="text-[var(--text-muted)] hover:text-[var(--status-danger-text)]">
                          <Trash2 className="size-3.5" />
                        </button>
                      </div>
                    </div>
                    <div className="mt-1 font-[var(--font-mono)] text-[10px] text-[var(--text-muted)]">SHA-256: {ev.sha256.slice(0, 24)}…</div>
                    {ev.storage_relpath && ev.mime_type.startsWith("image/") ? (
                      <img src={`/api/bugbounty/evidence/${ev.id}/file`} alt={ev.label} className="mt-2 max-h-48 rounded border border-[var(--border-subtle)] object-contain" />
                    ) : (
                      <pre className="mt-2 max-h-32 overflow-auto rounded bg-[var(--code-bg)] p-2 font-[var(--font-mono)] text-[10px] text-[var(--text-secondary)] whitespace-pre-wrap">{ev.content_redacted}</pre>
                    )}
                  </div>
                ))}
                {evidence.length === 0 && <p className="text-xs text-[var(--text-muted)]">No evidence attached yet.</p>}
              </div>
            </div>
          </div>
        )}

        {tab === "reports" && (
          <div className="grid gap-4 lg:grid-cols-12">
            <div className="rounded-md border border-[var(--border-default)] bg-[var(--surface-1)] p-4 lg:col-span-4">
              <h2 className="text-sm font-semibold text-[var(--text-primary)]">Report Drafts ({reports.length})</h2>
              <div className="mt-3 space-y-2">
                {reports.map((r) => (
                  <button
                    key={r.id}
                    type="button"
                    onClick={() => {
                      setSelectedReport(r);
                      setReportDraftText(r.markdown_body);
                    }}
                    className={cn("w-full rounded border px-3 py-2 text-left text-xs", selectedReport?.id === r.id ? "border-[var(--border-strong)] bg-[var(--surface-3)]" : "border-[var(--border-subtle)] bg-[var(--surface-2)]")}
                  >
                    <div className="font-medium text-[var(--text-primary)]">{r.title}</div>
                    <div className="font-[var(--font-mono)] text-[10px] text-[var(--text-muted)]">{r.platform} · {r.severity} · {r.status}</div>
                  </button>
                ))}
                {reports.length === 0 && <p className="text-xs text-[var(--text-muted)]">No drafts yet.</p>}
              </div>
            </div>
            <div className="rounded-md border border-[var(--border-default)] bg-[var(--surface-1)] p-4 lg:col-span-8">
              <div className="flex items-center justify-between">
                <h2 className="text-sm font-semibold text-[var(--text-primary)]">Draft Editor (Redacted · Manual Submit Only)</h2>
                <button
                  type="button"
                  disabled={!selectedReport || savingReport}
                  onClick={() => void handleSaveReport()}
                  className="inline-flex items-center gap-1.5 rounded border border-[var(--border-strong)] bg-[var(--surface-2)] px-3 py-1 text-xs font-medium text-[var(--text-primary)] disabled:opacity-50"
                >
                  <Save className="size-3.5" />
                  {savingReport ? "Saving…" : "Save Draft"}
                </button>
              </div>
              <textarea
                value={reportDraftText}
                onChange={(e) => setReportDraftText(e.target.value)}
                rows={18}
                placeholder="Select a report draft to edit…"
                className="mt-3 w-full rounded border border-[var(--border-subtle)] bg-[var(--code-bg)] p-3 font-[var(--font-mono)] text-[11px] text-[var(--text-secondary)]"
              />
            </div>
          </div>
        )}

        {tab === "learning" && (
          <div className="grid gap-3 md:grid-cols-2">
            {lessons.map((lesson) => (
              <div key={lesson.id} className="flex flex-col justify-between rounded-md border border-[var(--border-default)] bg-[var(--surface-1)] p-4">
                <div>
                  <div className="flex items-start justify-between gap-2">
                    <h3 className="text-sm font-semibold text-[var(--text-primary)]">{lesson.title}</h3>
                    <span className="rounded border border-[var(--border-default)] bg-[var(--surface-2)] px-1.5 py-0.5 font-[var(--font-mono)] text-[10px] uppercase text-[var(--text-muted)]">{lesson.difficulty}</span>
                  </div>
                  <p className="mt-1.5 text-xs text-[var(--text-secondary)]">{lesson.summary}</p>
                  <p className="mt-2 font-[var(--font-mono)] text-[11px] text-[var(--status-success-text)]">Lab: {lesson.lab_hint}</p>
                </div>
                <div className="mt-3 flex items-center justify-between gap-2 border-t border-[var(--border-subtle)] pt-2.5">
                  <a href={lesson.reference_url} target="_blank" rel="noreferrer" className="text-xs font-medium text-[var(--status-info-text)] underline">Authoritative Reference</a>
                  <button type="button" onClick={() => void handleLessonToggle(lesson)} className="inline-flex items-center gap-1 rounded border border-[var(--border-default)] bg-[var(--surface-2)] px-2.5 py-1 text-[11px] font-medium text-[var(--text-primary)]">
                    <CheckCircle2 className="size-3.5" />
                    {lesson.status === "completed" ? "Completed" : "Mark Complete"}
                  </button>
                </div>
              </div>
            ))}
          </div>
        )}
      </div>
    </div>
  );
}
