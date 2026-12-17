import * as React from "react";
import { motion } from "motion/react";
import {
  AlertTriangle,
  Check,
  Cloud,
  Copy,
  CreditCard,
  Database,
  Download,
  Edit3,
  ExternalLink,
  Eye,
  EyeOff,
  FileKey2,
  Globe,
  History,
  Key,
  KeyRound,
  Lock,
  Mail,
  Pin,
  Plus,
  RefreshCw,
  RotateCcw,
  Search,
  Server,
  ShieldAlert,
  ShieldCheck,
  Sparkles,
  Terminal,
  Trash2,
  Upload,
  Wifi,
  X,
} from "lucide-react";

import { MemphisEditorialMasthead, MemphisTelemetryRibbon } from "@/components/memphis";
import {
  ActiveFilterSummary,
  SavedViewsControl,
  useSavedViews,
  type ActiveFilterToken,
} from "@/components/filters";
import { ApiAuthError, nexusApi } from "@/lib/api";
import type {
  VaultAuditEvent,
  VaultCategory,
  VaultCustomField,
  VaultEnvironment,
  VaultItemMetadata,
  VaultRevealResponse,
  VaultStatusResponse,
} from "@/types/nexus";

export interface VaultViewProps {
  onAuthRequired?: () => void;
}

const CATEGORY_META: Record<
  VaultCategory,
  { label: string; icon: React.ComponentType<{ className?: string }>; accent: string; spine: string }
> = {
  vps_server: { label: "VPS & Servers", icon: Server, accent: "text-[var(--status-success-text)]", spine: "bg-[var(--memphis-teal)]" },
  email: { label: "Email Accounts", icon: Mail, accent: "text-[var(--status-info-text)]", spine: "bg-[var(--memphis-cobalt)]" },
  api_key: { label: "API Keys & Tokens", icon: Key, accent: "text-[var(--status-warning-text)]", spine: "bg-[var(--memphis-mustard)]" },
  cloud_account: { label: "Cloud & Hosting", icon: Cloud, accent: "text-[var(--status-success-text)]", spine: "bg-[var(--memphis-teal)]" },
  database: { label: "Databases", icon: Database, accent: "text-[var(--memphis-lavender)]", spine: "bg-[var(--memphis-lavender)]" },
  web_login: { label: "Web & SaaS", icon: Globe, accent: "text-[var(--status-info-text)]", spine: "bg-[var(--memphis-cobalt)]" },
  ssh_key: { label: "SSH & Cert Keys", icon: FileKey2, accent: "text-[var(--status-success-text)]", spine: "bg-[var(--memphis-teal)]" },
  domain_dns: { label: "Domains & DNS", icon: Globe, accent: "text-[var(--memphis-lavender)]", spine: "bg-[var(--memphis-lavender)]" },
  finance_billing: { label: "Billing & Cards", icon: CreditCard, accent: "text-[var(--status-danger-text)]", spine: "bg-[var(--memphis-coral)]" },
  software_license: { label: "Licenses", icon: KeyRound, accent: "text-[var(--status-warning-text)]", spine: "bg-[var(--memphis-mustard)]" },
  wifi_network: { label: "Wi-Fi & VPN", icon: Wifi, accent: "text-[var(--status-success-text)]", spine: "bg-[var(--memphis-teal)]" },
  other: { label: "Other Secrets", icon: Lock, accent: "text-[var(--text-secondary)]", spine: "bg-[var(--border-strong)]" },
};

const ENV_BADGE: Record<VaultEnvironment, string> = {
  prod: "border-[var(--memphis-coral)]/50 bg-[var(--memphis-coral-bg)] text-[var(--status-danger-text)]",
  staging: "border-[var(--memphis-mustard)]/60 bg-[var(--memphis-mustard-bg)] text-[var(--status-warning-text)]",
  dev: "border-[var(--memphis-cobalt)]/50 bg-[var(--memphis-cobalt-bg)] text-[var(--status-info-text)]",
  work: "border-[var(--memphis-lavender)]/50 bg-[var(--memphis-lavender-bg)] text-[var(--memphis-lavender)]",
  personal: "border-[var(--memphis-teal)]/50 bg-[var(--memphis-teal-bg)] text-[var(--status-success-text)]",
};

const SECRET_LABELS: Record<string, string> = {
  password: "Password",
  api_key: "API Key",
  token: "Bearer / Access Token",
  private_key: "Private Key (PEM / OpenSSH)",
  recovery_codes: "Recovery / Backup Codes",
  totp_secret: "2FA / TOTP Secret",
  connection_string: "Connection String / URI",
  secret_notes: "Encrypted Private Notes",
};

interface FormState {
  id?: string;
  title: string;
  category: VaultCategory;
  provider: string;
  environment: VaultEnvironment;
  username: string;
  email: string;
  host: string;
  private_ip: string;
  tailscale_ip: string;
  port: string;
  url: string;
  tagsText: string;
  notes: string;
  pinned: boolean;
  expires_at: string;
  rotate_every_days: number;
  password: string;
  api_key: string;
  token: string;
  private_key: string;
  recovery_codes: string;
  totp_secret: string;
  connection_string: string;
  secret_notes: string;
  custom_fields: VaultCustomField[];
  secretsLoaded: boolean;
}

function emptyForm(category: VaultCategory = "vps_server"): FormState {
  return {
    title: "",
    category,
    provider: "",
    environment: "prod",
    username: "",
    email: "",
    host: "",
    private_ip: "",
    tailscale_ip: "",
    port: category === "vps_server" ? "22" : "",
    url: "",
    tagsText: "",
    notes: "",
    pinned: false,
    expires_at: "",
    rotate_every_days: 0,
    password: "",
    api_key: "",
    token: "",
    private_key: "",
    recovery_codes: "",
    totp_secret: "",
    connection_string: "",
    secret_notes: "",
    custom_fields: [],
    secretsLoaded: true,
  };
}

export function VaultView({ onAuthRequired }: VaultViewProps) {
  const [status, setStatus] = React.useState<VaultStatusResponse | null>(null);
  const [items, setItems] = React.useState<VaultItemMetadata[]>([]);
  const [loading, setLoading] = React.useState(true);
  const [error, setError] = React.useState<string | null>(null);

  const [query, setQuery] = React.useState("");
  const [category, setCategory] = React.useState<string>("all");
  const [environment, setEnvironment] = React.useState<string>("all");
  const {
    views: savedVaultViews,
    saveView: saveVaultView,
    deleteView: deleteVaultView,
  } = useSavedViews<{
    query: string;
    category: string;
    environment: string;
    onlyPinned: boolean;
  }>("credentials-vault");
  const [showTrash, setShowTrash] = React.useState(false);
  const [onlyPinned, setOnlyPinned] = React.useState(false);

  const [selectedId, setSelectedId] = React.useState<string | null>(null);
  const [revealed, setRevealed] = React.useState<VaultRevealResponse | null>(null);
  const [revealSecondsLeft, setRevealSecondsLeft] = React.useState(0);
  const [revealing, setRevealing] = React.useState(false);
  const [historyPreview, setHistoryPreview] = React.useState<{
    version_id: number;
    created_at: string;
    secrets: Record<string, unknown>;
  } | null>(null);

  const [copiedKey, setCopiedKey] = React.useState<string | null>(null);
  const [clipboardTimer, setClipboardTimer] = React.useState<number | null>(null);

  const [formOpen, setFormOpen] = React.useState(false);
  const [form, setForm] = React.useState<FormState>(() => emptyForm("vps_server"));
  const [saving, setSaving] = React.useState(false);

  const [auditOpen, setAuditOpen] = React.useState(false);
  const [auditEvents, setAuditEvents] = React.useState<VaultAuditEvent[]>([]);

  const [backupOpen, setBackupOpen] = React.useState(false);
  const [backupPass, setBackupPass] = React.useState("");
  const [backupMsg, setBackupMsg] = React.useState<string | null>(null);
  const [listPage, setListPage] = React.useState(1);
  const VAULT_PAGE_SIZE = 8;

  React.useEffect(() => {
    setListPage(1);
  }, [query, category, environment, onlyPinned, showTrash]);

  const totalVaultPages = Math.max(1, Math.ceil(items.length / VAULT_PAGE_SIZE));
  const safeVaultPage = Math.min(listPage, totalVaultPages);
  const pagedItems = React.useMemo(
    () => items.slice((safeVaultPage - 1) * VAULT_PAGE_SIZE, safeVaultPage * VAULT_PAGE_SIZE),
    [items, safeVaultPage],
  );

  const loadVault = React.useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const [st, list] = await Promise.all([
        nexusApi.fetchVaultStatus(),
        nexusApi.fetchVaultItems({
          q: query.trim() || undefined,
          category,
          environment,
          trash: showTrash,
          pinned: onlyPinned,
        }),
      ]);
      setStatus(st);
      setItems(list.items);
      setSelectedId((prev) =>
        prev && list.items.some((i) => i.id === prev) ? prev : list.items[0]?.id ?? null,
      );
    } catch (err) {
      if (err instanceof ApiAuthError) {
        onAuthRequired?.();
        return;
      }
      setError(err instanceof Error ? err.message : "Failed to load credentials vault.");
    } finally {
      setLoading(false);
    }
  }, [query, category, environment, showTrash, onlyPinned, onAuthRequired]);

  React.useEffect(() => {
    const t = window.setTimeout(() => void loadVault(), 120);
    return () => window.clearTimeout(t);
  }, [loadVault]);

  // Clear revealed secrets when switching items
  React.useEffect(() => {
    setRevealed(null);
    setRevealSecondsLeft(0);
    setHistoryPreview(null);
  }, [selectedId]);

  // Auto-hide revealed secrets after 30 seconds
  React.useEffect(() => {
    if (revealSecondsLeft <= 0) {
      if (revealed) setRevealed(null);
      if (historyPreview) setHistoryPreview(null);
      return;
    }
    const id = window.setTimeout(() => setRevealSecondsLeft((s) => s - 1), 1000);
    return () => window.clearTimeout(id);
  }, [revealSecondsLeft, revealed, historyPreview]);

  const selectedItem = React.useMemo(
    () => items.find((i) => i.id === selectedId) ?? null,
    [items, selectedId],
  );

  const copyValue = async (key: string, value: string, isSecret = false) => {
    if (!value) return;
    try {
      await navigator.clipboard.writeText(value);
      setCopiedKey(key);
      window.setTimeout(() => setCopiedKey((cur) => (cur === key ? null : cur)), 2000);
      if (isSecret) {
        if (clipboardTimer) window.clearTimeout(clipboardTimer);
        const timerId = window.setTimeout(() => {
          void navigator.clipboard.writeText("").catch(() => {});
        }, 30_000);
        setClipboardTimer(timerId);
      }
    } catch {
      setError("Clipboard permission denied by browser.");
    }
  };

  const handleReveal = async (itemId: string) => {
    setRevealing(true);
    setError(null);
    try {
      const res = await nexusApi.revealVaultItem(itemId);
      setRevealed(res);
      setRevealSecondsLeft(30);
    } catch (err) {
      if (err instanceof ApiAuthError) {
        onAuthRequired?.();
        return;
      }
      setError(err instanceof Error ? err.message : "Failed to decrypt secrets.");
    } finally {
      setRevealing(false);
    }
  };

  const handleRevealHistory = async (itemId: string, versionId: number) => {
    try {
      const res = await nexusApi.revealVaultHistory(itemId, versionId);
      setHistoryPreview({
        version_id: res.version_id,
        created_at: res.created_at,
        secrets: res.secrets as Record<string, unknown>,
      });
      setRevealSecondsLeft(30);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to reveal history version.");
    }
  };

  const openCreateModal = (cat?: VaultCategory) => {
    setForm(emptyForm(cat ?? (category !== "all" ? (category as VaultCategory) : "vps_server")));
    setFormOpen(true);
  };

  const openEditModal = async (item: VaultItemMetadata) => {
    let sec: VaultRevealResponse["secrets"] = {};
    if (item.has_secret) {
      try {
        const rev = await nexusApi.revealVaultItem(item.id);
        sec = rev.secrets;
      } catch {
        // Fallback: keep secrets blank if reveal fails
      }
    }
    const mergedCustom: VaultCustomField[] = [
      ...(item.public_fields ?? []),
      ...(sec.custom_fields ?? []),
    ];
    setForm({
      id: item.id,
      title: item.title,
      category: item.category,
      provider: item.provider,
      environment: item.environment,
      username: item.username,
      email: item.email,
      host: item.host,
      private_ip: item.private_ip,
      tailscale_ip: item.tailscale_ip,
      port: item.port,
      url: item.url,
      tagsText: (item.tags ?? []).join(", "),
      notes: item.notes,
      pinned: item.pinned,
      expires_at: item.expires_at ? item.expires_at.slice(0, 10) : "",
      rotate_every_days: item.rotate_every_days || 0,
      password: sec.password ?? "",
      api_key: sec.api_key ?? "",
      token: sec.token ?? "",
      private_key: sec.private_key ?? "",
      recovery_codes: sec.recovery_codes ?? "",
      totp_secret: sec.totp_secret ?? "",
      connection_string: sec.connection_string ?? "",
      secret_notes: sec.secret_notes ?? "",
      custom_fields: mergedCustom,
      secretsLoaded: true,
    });
    setFormOpen(true);
  };

  const handleSaveForm = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!form.title.trim()) return;
    setSaving(true);
    setError(null);
    const payload = {
      title: form.title.trim(),
      category: form.category,
      provider: form.provider.trim(),
      environment: form.environment,
      username: form.username.trim(),
      email: form.email.trim(),
      host: form.host.trim(),
      private_ip: form.private_ip.trim(),
      tailscale_ip: form.tailscale_ip.trim(),
      port: form.port.trim(),
      url: form.url.trim(),
      tags: form.tagsText
        .split(",")
        .map((t) => t.trim())
        .filter(Boolean),
      notes: form.notes,
      pinned: form.pinned,
      expires_at: form.expires_at ? `${form.expires_at}T00:00:00Z` : "",
      rotate_every_days: Number(form.rotate_every_days) || 0,
      custom_fields: form.custom_fields.filter((f) => f.label.trim()),
      secrets: {
        password: form.password,
        api_key: form.api_key,
        token: form.token,
        private_key: form.private_key,
        recovery_codes: form.recovery_codes,
        totp_secret: form.totp_secret,
        connection_string: form.connection_string,
        secret_notes: form.secret_notes,
      },
    };
    try {
      const res = form.id
        ? await nexusApi.updateVaultItem(form.id, payload)
        : await nexusApi.createVaultItem(payload);
      setFormOpen(false);
      setSelectedId(res.item.id);
      setRevealed(null);
      await loadVault();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to save credential.");
    } finally {
      setSaving(false);
    }
  };

  const handleGenerateInto = async (field: "password" | "api_key" | "token", mode: "password" | "hex" | "urlsafe") => {
    try {
      const res = await nexusApi.generateVaultSecret({
        length: mode === "hex" ? 32 : 24,
        mode,
        include_symbols: mode === "password",
      });
      setForm((prev) => ({ ...prev, [field]: res.value }));
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to generate secret.");
    }
  };

  const handleTogglePin = async (item: VaultItemMetadata) => {
    try {
      await nexusApi.updateVaultItem(item.id, { pinned: !item.pinned });
      await loadVault();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to update pin.");
    }
  };

  const handleDelete = async (item: VaultItemMetadata, permanent = false) => {
    if (permanent && !window.confirm(`Permanently purge "${item.title}"? This cannot be undone.`)) {
      return;
    }
    try {
      await nexusApi.deleteVaultItem(item.id, permanent);
      setRevealed(null);
      await loadVault();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to delete credential.");
    }
  };

  const handleRestore = async (item: VaultItemMetadata) => {
    try {
      await nexusApi.restoreVaultItem(item.id);
      await loadVault();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to restore credential.");
    }
  };

  const openAuditDrawer = async () => {
    setAuditOpen(true);
    try {
      const res = await nexusApi.fetchVaultAudit(100);
      setAuditEvents(res.events);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load audit log.");
    }
  };

  const handleExport = async () => {
    setBackupMsg(null);
    if (backupPass.trim().length < 8) {
      setBackupMsg("Passphrase minimal 8 karakter.");
      return;
    }
    try {
      const bundle = await nexusApi.exportVaultBundle(backupPass.trim());
      const blob = new Blob([JSON.stringify(bundle, null, 2)], { type: "application/json" });
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      a.download = `aoi-vault-backup-${new Date().toISOString().slice(0, 10)}.json`;
      a.click();
      URL.revokeObjectURL(url);
      setBackupMsg(`Exported encrypted backup (${String(bundle.item_count ?? 0)} items).`);
    } catch (err) {
      setBackupMsg(err instanceof Error ? err.message : "Export failed.");
    }
  };

  const handleImportFile = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    if (!file) return;
    setBackupMsg(null);
    if (backupPass.trim().length < 8) {
      setBackupMsg("Masukkan passphrase backup (minimal 8 karakter) dulu sebelum pilih file.");
      e.target.value = "";
      return;
    }
    try {
      const text = await file.text();
      const bundle = JSON.parse(text) as Record<string, unknown>;
      const res = await nexusApi.importVaultBundle(bundle, backupPass.trim());
      setBackupMsg(`Imported ${res.imported} credentials successfully.`);
      await loadVault();
    } catch (err) {
      setBackupMsg(err instanceof Error ? err.message : "Import failed (cek passphrase/file).");
    } finally {
      e.target.value = "";
    }
  };

  const sshCommand = React.useMemo(() => {
    if (!selectedItem) return "";
    const host = selectedItem.tailscale_ip || selectedItem.host;
    if (!host) return "";
    const user = selectedItem.username || "ubuntu";
    const portFlag = selectedItem.port && selectedItem.port !== "22" ? ` -p ${selectedItem.port}` : "";
    return `ssh ${user}@${host}${portFlag}`;
  }, [selectedItem]);

  return (
    <div className="mx-auto flex h-full min-h-0 w-full max-w-[1520px] flex-1 flex-col gap-4 p-4 sm:p-6 lg:overflow-hidden lg:px-8">
      {/* Unboxed Asymmetric Editorial Masthead */}
      <MemphisEditorialMasthead
        eyebrow="ENCRYPTED ARCHIVE · ZERO-LEAK STORAGE"
        title="Credentials Vault"
        subtitle="Encrypted at rest · Auto-hide 30s · Versioned secret rotation · Strictly isolated from LLM context."
        tone="teal"
        badge={
          <span className="inline-flex items-center gap-1 rounded-full border border-[var(--memphis-ink-border)] bg-[var(--memphis-teal-bg)] px-2.5 py-0.5 font-mono text-[10px] font-bold uppercase tracking-wider text-[var(--status-success-text)]">
            <ShieldCheck className="size-3" />
            {status?.encryption_backend ?? "encrypted"}
          </span>
        }
        actions={
          <>
            <button
              type="button"
              onClick={() => void openAuditDrawer()}
              className="aoi-btn-secondary h-9 text-xs"
            >
              <History className="size-3.5" />
              <span>Audit Log</span>
            </button>
            <button
              type="button"
              onClick={() => {
                setBackupMsg(null);
                setBackupOpen(true);
              }}
              className="aoi-btn-secondary h-9 text-xs"
            >
              <Download className="size-3.5" />
              <span>Encrypted Backup</span>
            </button>
            <button
              type="button"
              onClick={() => openCreateModal()}
              className="aoi-btn-primary h-9 text-xs"
            >
              <Plus className="size-3.5" />
              <span>Add Credential</span>
            </button>
          </>
        }
      />

      {/* Unboxed Editorial Telemetry Ribbon (replaces generic 5-KPI-card row) */}
      {status && (
        <MemphisTelemetryRibbon
          metrics={[
            { label: "Active", value: status.total_active, tone: "teal" },
            {
              label: "Expiring",
              value: status.health.expired + status.health.expiring_soon,
              tone: status.health.expired + status.health.expiring_soon > 0 ? "mustard" : "teal",
            },
            {
              label: "Rotation Due",
              value: status.health.rotation_overdue,
              tone: status.health.rotation_overdue > 0 ? "mustard" : "teal",
            },
            {
              label: "Weak / Reused",
              value: `${status.health.weak_passwords} / ${status.health.reused_passwords}`,
              tone: status.health.weak_passwords + status.health.reused_passwords > 0 ? "coral" : "teal",
            },
            { label: "Trash", value: status.trash_count, tone: "default" },
          ]}
        />
      )}

      {error && (
        <div role="alert" className="flex items-center justify-between rounded-lg border-2 border-[var(--memphis-coral)] bg-[var(--memphis-coral-bg)] px-3.5 py-2 text-xs text-[var(--status-danger-text)]">
          <div className="flex items-center gap-2">
            <AlertTriangle className="size-4 shrink-0" />
            <span>{error}</span>
          </div>
          <button type="button" onClick={() => setError(null)} className="hover:opacity-75">
            <X className="size-3.5" />
          </button>
        </div>
      )}

      {/* Interactive Horizontal Category Shelf + Clean Search Strip */}
      <div className="flex shrink-0 flex-col gap-2.5">
        <div className="flex flex-wrap items-center gap-2">
          <div className="relative min-w-[240px] flex-1">
            <Search className="pointer-events-none absolute left-3.5 top-1/2 size-4 -translate-y-1/2 text-[var(--text-muted)]" />
            <input
              type="text"
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              placeholder="Search title, IP, email, username, provider, tag..."
              className="h-10 w-full rounded-lg border border-[var(--border-default)] bg-[var(--surface-1)] pl-10 pr-3.5 text-[13px] text-[var(--text-primary)] placeholder:text-[var(--text-muted)] focus:border-[var(--memphis-ink-border)] focus:outline-none"
            />
          </div>
          <select
            aria-label="Category filter"
            value={category}
            onChange={(e) => setCategory(e.target.value)}
            className="h-10 rounded-lg border border-[var(--border-default)] bg-[var(--surface-1)] px-3 font-mono text-xs text-[var(--text-primary)] lg:hidden"
          >
            <option value="all">All Categories</option>
            {Object.entries(CATEGORY_META).map(([key, meta]) => (
              <option key={key} value={key}>
                {meta.label} {status?.by_category?.[key] ? `(${status.by_category[key]})` : ""}
              </option>
            ))}
          </select>
          <select
            aria-label="Environment filter"
            value={environment}
            onChange={(e) => setEnvironment(e.target.value)}
            className="h-10 rounded-lg border border-[var(--border-default)] bg-[var(--surface-1)] px-3 font-mono text-xs text-[var(--text-primary)]"
          >
            <option value="all">All Envs</option>
            <option value="prod">prod</option>
            <option value="staging">staging</option>
            <option value="dev">dev</option>
            <option value="work">work</option>
            <option value="personal">personal</option>
          </select>
          <button
            type="button"
            onClick={() => setOnlyPinned((p) => !p)}
            className={`inline-flex h-10 items-center gap-1.5 rounded-lg border px-3 font-mono text-xs font-semibold transition-all ${
              onlyPinned
                ? "border-2 border-[var(--memphis-ink-border)] bg-[var(--memphis-mustard)] text-[#171717] shadow-[2px_2px_0_var(--memphis-shadow)]"
                : "border-[var(--border-default)] bg-[var(--surface-1)] text-[var(--text-secondary)] hover:text-[var(--text-primary)]"
            }`}
          >
            <Pin className="size-3.5" />
            <span>Pinned</span>
          </button>
          <button
            type="button"
            onClick={() => setShowTrash((t) => !t)}
            className={`inline-flex h-10 items-center gap-1.5 rounded-lg border px-3 font-mono text-xs font-semibold transition-all ${
              showTrash
                ? "border-2 border-[var(--memphis-ink-border)] bg-[var(--memphis-coral)] text-white shadow-[2px_2px_0_var(--memphis-shadow)]"
                : "border-[var(--border-default)] bg-[var(--surface-1)] text-[var(--text-secondary)] hover:text-[var(--text-primary)]"
            }`}
          >
            <Trash2 className="size-3.5" />
            <span>Trash ({status?.trash_count ?? 0})</span>
          </button>
          <SavedViewsControl
            views={savedVaultViews}
            currentState={{ query, category, environment, onlyPinned }}
            onApply={(s) => {
              setQuery(s.query);
              setCategory(s.category);
              setEnvironment(s.environment);
              setOnlyPinned(s.onlyPinned);
              setShowTrash(false);
            }}
            onSave={saveVaultView}
            onDelete={deleteVaultView}
            onRestoreDefault={() => {
              setQuery("");
              setCategory("all");
              setEnvironment("all");
              setOnlyPinned(false);
              setShowTrash(false);
            }}
          />
          <button
            type="button"
            onClick={() => void loadVault()}
            aria-label="Refresh vault"
            className="flex size-10 items-center justify-center rounded-lg border border-[var(--border-default)] bg-[var(--surface-1)] text-[var(--text-secondary)] hover:text-[var(--text-primary)]"
          >
            <RefreshCw className={`size-4 ${loading ? "animate-spin" : ""}`} />
          </button>
        </div>

        {/* Active Vault Filter Tokens */}
        <ActiveFilterSummary
          tokens={[
            ...(category !== "all"
              ? [{
                  id: "cat",
                  label: "Category",
                  value: CATEGORY_META[category as VaultCategory]?.label ?? category,
                  tone: "teal" as const,
                  onRemove: () => setCategory("all"),
                }]
              : []),
            ...(environment !== "all"
              ? [{
                  id: "env",
                  label: "Env",
                  value: environment,
                  tone: "cobalt" as const,
                  onRemove: () => setEnvironment("all"),
                }]
              : []),
            ...(onlyPinned
              ? [{
                  id: "pinned",
                  label: "Scope",
                  value: "Pinned",
                  tone: "mustard" as const,
                  onRemove: () => setOnlyPinned(false),
                }]
              : []),
            ...(showTrash
              ? [{
                  id: "trash",
                  label: "Scope",
                  value: "Trash",
                  tone: "coral" as const,
                  onRemove: () => setShowTrash(false),
                }]
              : []),
            ...(query.trim()
              ? [{
                  id: "q",
                  label: "Search",
                  value: query.trim(),
                  tone: "default" as const,
                  onRemove: () => setQuery(""),
                }]
              : []),
          ] satisfies ActiveFilterToken[]}
          resultCount={items.length}
          resultLabel="credentials"
          onClearAll={() => {
            setQuery("");
            setCategory("all");
            setEnvironment("all");
            setOnlyPinned(false);
            setShowTrash(false);
          }}
        />

        {/* Horizontal Archival Category Shelf (Desktop) */}
        <div className="hidden items-center gap-1.5 overflow-x-auto pb-0.5 lg:flex" role="tablist" aria-label="Vault categories">
          <button
            type="button"
            role="tab"
            aria-selected={category === "all"}
            onClick={() => setCategory("all")}
            className={`shrink-0 rounded-full border px-3 py-1 font-mono text-[11px] font-semibold transition-all ${
              category === "all"
                ? "border-2 border-[var(--memphis-ink-border)] bg-[var(--memphis-mustard)] text-[#171717] shadow-[2px_2px_0_var(--memphis-shadow)]"
                : "border-[var(--border-subtle)] bg-transparent text-[var(--text-secondary)] hover:border-[var(--border-default)] hover:text-[var(--text-primary)]"
            }`}
          >
            All ({status?.total_active ?? items.length})
          </button>
          {Object.entries(CATEGORY_META).map(([key, meta]) => {
            const count = status?.by_category?.[key] ?? 0;
            const active = category === key;
            if (count === 0 && !active) return null;
            return (
              <button
                key={key}
                type="button"
                role="tab"
                aria-selected={active}
                onClick={() => setCategory(key)}
                className={`inline-flex shrink-0 items-center gap-1.5 rounded-full border px-3 py-1 font-mono text-[11px] font-semibold transition-all ${
                  active
                    ? "border-2 border-[var(--memphis-ink-border)] bg-[var(--surface-1)] text-[var(--text-primary)] shadow-[2px_2px_0_var(--memphis-shadow)]"
                    : "border-[var(--border-subtle)] bg-transparent text-[var(--text-secondary)] hover:border-[var(--border-default)] hover:text-[var(--text-primary)]"
                }`}
              >
                <span aria-hidden="true" className={`size-2 rounded-full ${meta.spine}`} />
                <span>{meta.label}</span>
                <span className="opacity-65">{count}</span>
              </button>
            );
          })}
        </div>
      </div>

      {/* Asymmetric Secure Archive Workspace: Hover-Expanding Spine Ledger (Left) + Editorial Dossier Inspector (Right) */}
      <div className="grid min-h-0 flex-1 grid-cols-1 gap-6 lg:grid-cols-12 lg:overflow-hidden">
        {/* Left: Calm Hairline Credential Ledger */}
        <div className="flex min-h-0 flex-col gap-2 overflow-hidden lg:col-span-5 xl:col-span-4">
          <div className="flex min-h-0 flex-1 flex-col gap-2 overflow-y-auto pr-1">
          {!loading && items.length === 0 ? (
            <div className="surface-editorial flex flex-1 flex-col items-center justify-center gap-3.5 p-8 text-center">
              <Lock className="size-10 text-[var(--text-muted)]" />
              <div>
                <p className="font-editorial text-xl text-[var(--text-primary)]">
                  {showTrash ? "Trash is empty" : "No credentials stored yet"}
                </p>
                <p className="mt-1.5 max-w-xs text-[13px] leading-relaxed text-[var(--text-muted)]">
                  Store VPS IPs, SSH keys, emails, API tokens, DB URIs, domains, or any custom secret — encrypted at rest.
                </p>
              </div>
              {!showTrash && (
                <button
                  type="button"
                  onClick={() => openCreateModal("vps_server")}
                  className="aoi-btn-primary h-9 text-xs"
                >
                  <Plus className="size-4" />
                  <span>Add First Credential</span>
                </button>
              )}
            </div>
          ) : (
            pagedItems.map((item) => {
              const meta = CATEGORY_META[item.category] ?? CATEGORY_META.other;
              const Icon = meta.icon;
              const active = item.id === selectedId;
              return (
                <motion.button
                  key={item.id}
                  type="button"
                  onClick={() => setSelectedId(item.id)}
                  whileHover={{ x: 3 }}
                  transition={{ type: "spring", stiffness: 460, damping: 28 }}
                  className={`group relative flex w-full items-stretch overflow-hidden rounded-xl text-left transition-colors ${
                    active
                      ? "border-2 border-[var(--memphis-ink-border)] bg-[var(--surface-1)] shadow-[4px_4px_0_var(--memphis-shadow)]"
                      : "border border-[var(--border-subtle)] bg-[var(--surface-1)]/70 hover:border-[var(--border-default)] hover:bg-[var(--surface-1)]"
                  }`}
                >
                  {/* Color-coded Memphis provider spine */}
                  <span aria-hidden="true" className={`w-1.5 shrink-0 ${meta.spine}`} />
                  <div className="flex min-w-0 flex-1 items-start gap-3 px-3.5 py-3">
                    <div className={`mt-0.5 rounded-lg border border-[var(--border-subtle)] bg-[var(--surface-2)] p-1.5 ${meta.accent}`}>
                      <Icon className="size-4" />
                    </div>
                    <div className="min-w-0 flex-1">
                      <div className="flex items-center justify-between gap-2">
                        <span className="truncate font-display text-[13px] font-semibold text-[var(--text-primary)]">
                          {item.title}
                        </span>
                        {item.pinned && <Pin className="size-3 shrink-0 text-[var(--status-warning-text)]" />}
                      </div>
                      <div className="mt-0.5 truncate font-mono text-[11px] text-[var(--text-muted)]">
                        {item.host || item.tailscale_ip || item.email || item.username || item.provider || meta.label}
                      </div>
                      <div className="mt-2 flex flex-wrap items-center gap-1.5">
                        <span className={`rounded border px-1.5 py-0.5 font-mono text-[10px] font-semibold ${ENV_BADGE[item.environment]}`}>
                          {item.environment}
                        </span>
                        {item.has_secret && (
                          <span className="rounded bg-[var(--surface-2)] px-1.5 py-0.5 font-mono text-[10px] text-[var(--text-secondary)]">
                            {item.secret_keys.length} secret{item.secret_keys.length > 1 ? "s" : ""}
                          </span>
                        )}
                        {(item.expiry_status === "expired" || item.expiry_status === "expiring_soon") && (
                          <span className="rounded border border-[var(--memphis-mustard)]/60 bg-[var(--memphis-mustard-bg)] px-1.5 py-0.5 font-mono text-[10px] font-semibold text-[var(--status-warning-text)]">
                            {item.expiry_status === "expired" ? "expired" : `exp ${item.days_until_expiry}d`}
                          </span>
                        )}
                        {item.password_reused && (
                          <span className="rounded border border-[var(--memphis-coral)]/50 bg-[var(--memphis-coral-bg)] px-1.5 py-0.5 font-mono text-[10px] font-semibold text-[var(--status-danger-text)]">
                            reused pw
                          </span>
                        )}
                      </div>
                    </div>
                  </div>
                </motion.button>
              );
            })
          )}
          </div>
          {items.length > VAULT_PAGE_SIZE && (
            <div className="flex shrink-0 items-center justify-between border-t border-[var(--border-default)] pt-2.5 font-mono text-[11px] text-[var(--text-muted)]">
              <span>
                {(safeVaultPage - 1) * VAULT_PAGE_SIZE + 1}–{Math.min(safeVaultPage * VAULT_PAGE_SIZE, items.length)} of {items.length}
              </span>
              <div className="flex items-center gap-1.5">
                <button
                  type="button"
                  disabled={safeVaultPage <= 1}
                  onClick={() => setListPage((p) => Math.max(1, p - 1))}
                  className="rounded border border-[var(--border-default)] bg-[var(--surface-1)] px-2.5 py-1 text-[var(--text-primary)] hover:border-[var(--memphis-ink-border)] disabled:cursor-not-allowed disabled:opacity-40"
                >
                  Prev
                </button>
                <span className="px-1 text-[var(--text-secondary)]">
                  {safeVaultPage}/{totalVaultPages}
                </span>
                <button
                  type="button"
                  disabled={safeVaultPage >= totalVaultPages}
                  onClick={() => setListPage((p) => Math.min(totalVaultPages, p + 1))}
                  className="rounded border border-[var(--border-default)] bg-[var(--surface-1)] px-2.5 py-1 text-[var(--text-primary)] hover:border-[var(--memphis-ink-border)] disabled:cursor-not-allowed disabled:opacity-40"
                >
                  Next
                </button>
              </div>
            </div>
          )}
        </div>

        {/* Right: Editorial Dossier Inspector */}
        <div className="surface-editorial flex min-h-0 flex-col overflow-y-auto p-5 sm:p-6 lg:col-span-7 xl:col-span-8">
          {!selectedItem ? (
            <div className="flex flex-1 flex-col items-center justify-center gap-2.5 text-center">
              <div className="flex size-12 items-center justify-center rounded-full border-2 border-[var(--memphis-ink-border)] bg-[var(--memphis-teal-bg)] text-[var(--status-success-text)]">
                <ShieldCheck className="size-6" />
              </div>
              <p className="font-editorial text-2xl text-[var(--text-primary)]">Select a dossier to inspect</p>
              <p className="max-w-sm text-xs text-[var(--text-muted)]">
                Inspect structured connection metadata or explicitly decrypt secrets with 30-second auto-hide protection.
              </p>
            </div>
          ) : (
            <motion.div
              key={selectedItem.id}
              initial={{ opacity: 0, y: 6 }}
              animate={{ opacity: 1, y: 0 }}
              transition={{ duration: 0.16, ease: "easeOut" }}
              className="flex flex-col gap-5"
            >
              {/* Editorial Dossier Masthead */}
              <div className="flex flex-wrap items-start justify-between gap-3 border-b border-[var(--border-default)] pb-4">
                <div className="min-w-0">
                  <div className="flex flex-wrap items-center gap-2">
                    <span
                      aria-hidden="true"
                      className={`inline-block size-2.5 rounded-full ${(CATEGORY_META[selectedItem.category] ?? CATEGORY_META.other).spine}`}
                    />
                    <span className="font-mono text-[10px] font-bold uppercase tracking-[0.16em] text-[var(--text-muted)]">
                      {CATEGORY_META[selectedItem.category]?.label ?? selectedItem.category}
                    </span>
                    <span className={`rounded border px-1.5 py-0.5 font-mono text-[10px] font-semibold ${ENV_BADGE[selectedItem.environment]}`}>
                      {selectedItem.environment}
                    </span>
                  </div>
                  <h2 className="mt-1.5 font-editorial text-[30px] leading-tight text-[var(--text-primary)]">
                    {selectedItem.title}
                  </h2>
                  {selectedItem.provider && (
                    <p className="mt-0.5 font-mono text-xs text-[var(--text-secondary)]">{selectedItem.provider}</p>
                  )}
                </div>

                <div className="flex items-center gap-1.5">
                  {!showTrash ? (
                    <>
                      <button
                        type="button"
                        onClick={() => void handleTogglePin(selectedItem)}
                        className={`rounded-lg border p-2 transition-colors ${
                          selectedItem.pinned
                            ? "border-[var(--memphis-ink-border)] bg-[var(--memphis-mustard)] text-[#171717]"
                            : "border-[var(--border-default)] bg-[var(--surface-2)] text-[var(--text-secondary)] hover:text-[var(--text-primary)]"
                        }`}
                        title={selectedItem.pinned ? "Unpin" : "Pin"}
                      >
                        <Pin className="size-3.5" />
                      </button>
                      <button
                        type="button"
                        onClick={() => void openEditModal(selectedItem)}
                        className="aoi-btn-secondary h-8 px-3 text-xs"
                      >
                        <Edit3 className="size-3.5" />
                        <span>Edit</span>
                      </button>
                      <button
                        type="button"
                        onClick={() => void handleDelete(selectedItem, false)}
                        className="rounded-lg border border-[var(--memphis-coral)]/45 bg-[var(--memphis-coral-bg)] p-2 text-[var(--status-danger-text)] hover:opacity-85"
                        title="Move to Trash"
                      >
                        <Trash2 className="size-3.5" />
                      </button>
                    </>
                  ) : (
                    <>
                      <button
                        type="button"
                        onClick={() => void handleRestore(selectedItem)}
                        className="aoi-btn-secondary h-8 px-3 text-xs"
                      >
                        <RotateCcw className="size-3.5" />
                        <span>Restore</span>
                      </button>
                      <button
                        type="button"
                        onClick={() => void handleDelete(selectedItem, true)}
                        className="inline-flex h-8 items-center gap-1 rounded-lg border-2 border-[var(--memphis-ink-border)] bg-[var(--memphis-coral)] px-3 font-mono text-xs font-bold text-white"
                      >
                        <Trash2 className="size-3.5" />
                        <span>Purge Forever</span>
                      </button>
                    </>
                  )}
                </div>
              </div>

              {/* Quick SSH Command Strip for VPS */}
              {selectedItem.category === "vps_server" && sshCommand && (
                <div className="flex items-center justify-between gap-3 rounded-lg border border-[var(--memphis-teal)]/50 bg-[var(--memphis-teal-bg)] px-3.5 py-2.5">
                  <div className="flex min-w-0 items-center gap-2 font-mono text-xs font-semibold text-[var(--status-success-text)]">
                    <Terminal className="size-3.5 shrink-0" />
                    <span className="truncate">{sshCommand}</span>
                  </div>
                  <button
                    type="button"
                    onClick={() => void copyValue("ssh", sshCommand)}
                    className="inline-flex shrink-0 items-center gap-1 rounded-md border border-[var(--memphis-ink-border)] bg-[var(--surface-1)] px-2.5 py-1 font-mono text-[11px] font-semibold text-[var(--text-primary)] hover:bg-[var(--surface-2)]"
                  >
                    {copiedKey === "ssh" ? <Check className="size-3" /> : <Copy className="size-3" />}
                    <span>{copiedKey === "ssh" ? "Copied" : "Copy SSH"}</span>
                  </button>
                </div>
              )}

              {/* Calm Hairline Metadata Ledger */}
              <div className="grid grid-cols-1 gap-x-6 gap-y-1 border-y border-[var(--border-subtle)] py-2 sm:grid-cols-2">
                {(
                  [
                    ["Username", selectedItem.username],
                    ["Email", selectedItem.email],
                    ["Host / Public IP", selectedItem.host],
                    ["Tailscale IP", selectedItem.tailscale_ip],
                    ["Private IP", selectedItem.private_ip],
                    ["Port", selectedItem.port],
                  ] as const
                )
                  .filter(([, val]) => Boolean(val))
                  .map(([label, val]) => (
                    <div
                      key={label}
                      className="flex items-center justify-between gap-2 border-b border-[var(--border-subtle)]/60 py-2 last:border-b-0"
                    >
                      <div className="min-w-0">
                        <div className="font-mono text-[10px] uppercase tracking-[0.14em] text-[var(--text-muted)]">{label}</div>
                        <div className="truncate font-mono text-xs font-medium text-[var(--text-primary)]">{val}</div>
                      </div>
                      <button
                        type="button"
                        onClick={() => void copyValue(label, val)}
                        className="shrink-0 rounded p-1.5 text-[var(--text-muted)] hover:bg-[var(--surface-2)] hover:text-[var(--text-primary)]"
                        title={`Copy ${label}`}
                      >
                        {copiedKey === label ? <Check className="size-3.5 text-[var(--status-success-text)]" /> : <Copy className="size-3.5" />}
                      </button>
                    </div>
                  ))}

                {selectedItem.url && (
                  <div className="flex items-center justify-between gap-2 border-b border-[var(--border-subtle)]/60 py-2 sm:col-span-2">
                    <div className="min-w-0">
                      <div className="font-mono text-[10px] uppercase tracking-[0.14em] text-[var(--text-muted)]">URL / Console</div>
                      <div className="truncate font-mono text-xs font-medium text-[var(--status-info-text)]">{selectedItem.url}</div>
                    </div>
                    <div className="flex items-center gap-1">
                      <button
                        type="button"
                        onClick={() => void copyValue("url", selectedItem.url)}
                        className="rounded p-1.5 text-[var(--text-muted)] hover:bg-[var(--surface-2)] hover:text-[var(--text-primary)]"
                      >
                        {copiedKey === "url" ? <Check className="size-3.5 text-[var(--status-success-text)]" /> : <Copy className="size-3.5" />}
                      </button>
                      <a
                        href={selectedItem.url}
                        target="_blank"
                        rel="noopener noreferrer"
                        className="rounded p-1.5 text-[var(--text-muted)] hover:bg-[var(--surface-2)] hover:text-[var(--status-info-text)]"
                      >
                        <ExternalLink className="size-3.5" />
                      </a>
                    </div>
                  </div>
                )}

                {(selectedItem.public_fields ?? []).map((f) => (
                  <div
                    key={f.label}
                    className="flex items-center justify-between gap-2 border-b border-[var(--border-subtle)]/60 py-2"
                  >
                    <div className="min-w-0">
                      <div className="font-mono text-[10px] uppercase tracking-[0.14em] text-[var(--text-muted)]">{f.label}</div>
                      <div className="truncate font-mono text-xs font-medium text-[var(--text-primary)]">{f.value}</div>
                    </div>
                    <button
                      type="button"
                      onClick={() => void copyValue(`pub:${f.label}`, f.value)}
                      className="shrink-0 rounded p-1.5 text-[var(--text-muted)] hover:bg-[var(--surface-2)] hover:text-[var(--text-primary)]"
                    >
                      {copiedKey === `pub:${f.label}` ? <Check className="size-3.5 text-[var(--status-success-text)]" /> : <Copy className="size-3.5" />}
                    </button>
                  </div>
                ))}
              </div>

              {/* Isolated Encrypted Secret Chamber (Strictly Theme-Aware, Zero-Leak) */}
              <div className="surface-memphis p-4">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div className="flex items-center gap-2">
                    <span className="inline-flex size-6 items-center justify-center rounded-md border border-[var(--memphis-ink-border)] bg-[var(--memphis-teal)] text-[#171717]">
                      <Lock className="size-3.5" />
                    </span>
                    <span className="font-display text-xs font-bold uppercase tracking-wider text-[var(--text-primary)]">
                      Encrypted Secrets ({selectedItem.secret_keys.length})
                    </span>
                    {revealSecondsLeft > 0 && (
                      <span className="rounded-full border border-[var(--memphis-ink-border)] bg-[var(--memphis-mustard)] px-2 py-0.5 font-mono text-[10px] font-bold text-[#171717]">
                        auto-hide {revealSecondsLeft}s
                      </span>
                    )}
                  </div>
                  {selectedItem.has_secret && (
                    <button
                      type="button"
                      disabled={revealing}
                      onClick={() =>
                        revealed
                          ? (setRevealed(null), setRevealSecondsLeft(0))
                          : void handleReveal(selectedItem.id)
                      }
                      className={revealed ? "aoi-btn-secondary h-8 px-3 text-xs" : "aoi-btn-primary h-8 px-3 text-xs"}
                    >
                      {revealed ? <EyeOff className="size-3.5" /> : <Eye className="size-3.5" />}
                      <span>{revealing ? "Decrypting..." : revealed ? "Hide Now" : "Reveal Secrets"}</span>
                    </button>
                  )}
                </div>

                {!selectedItem.has_secret ? (
                  <p className="mt-2.5 text-xs text-[var(--text-muted)]">No secret fields stored on this item.</p>
                ) : !revealed ? (
                  <div className="mt-3 flex flex-wrap gap-2">
                    {selectedItem.secret_keys.map((k) => (
                      <span
                        key={k}
                        className="rounded-md border border-[var(--border-default)] bg-[var(--surface-inset)] px-2.5 py-1 font-mono text-[11px] text-[var(--text-secondary)]"
                      >
                        {SECRET_LABELS[k] ?? k.replace(/^custom:/, "")}: ••••••••••••
                      </span>
                    ))}
                  </div>
                ) : (
                  <div className="mt-3 flex flex-col gap-2">
                    {Object.entries(revealed.secrets)
                      .filter(([k, v]) => k !== "custom_fields" && typeof v === "string" && v.length > 0)
                      .map(([k, v]) => (
                        <div
                          key={k}
                          className="flex items-start justify-between gap-2 rounded-lg border border-[var(--border-default)] bg-[var(--surface-inset)] p-3"
                        >
                          <div className="min-w-0 flex-1">
                            <div className="font-mono text-[10px] font-bold uppercase tracking-wider text-[var(--status-success-text)]">
                              {SECRET_LABELS[k] ?? k}
                            </div>
                            <pre className="mt-1 max-h-36 overflow-auto whitespace-pre-wrap break-all font-mono text-xs text-[var(--text-primary)]">
                              {String(v)}
                            </pre>
                          </div>
                          <button
                            type="button"
                            onClick={() => void copyValue(`sec:${k}`, String(v), true)}
                            className="aoi-btn-secondary h-7 shrink-0 px-2.5 text-[11px]"
                            title="Copy (auto-clears clipboard in 30s)"
                          >
                            {copiedKey === `sec:${k}` ? "Copied (30s)" : "Copy"}
                          </button>
                        </div>
                      ))}

                    {(revealed.secrets.custom_fields ?? []).map((cf) => (
                      <div
                        key={cf.label}
                        className="flex items-start justify-between gap-2 rounded border border-emerald-500/20 bg-[var(--surface-2)] p-2.5"
                      >
                        <div className="min-w-0 flex-1">
                          <div className="text-[10px] uppercase tracking-wider text-emerald-300/80">{cf.label}</div>
                          <pre className="mt-0.5 max-h-28 overflow-auto whitespace-pre-wrap break-all font-mono text-xs text-[var(--text-primary)]">
                            {cf.value}
                          </pre>
                        </div>
                        <button
                          type="button"
                          onClick={() => void copyValue(`sec:c:${cf.label}`, cf.value, true)}
                          className="shrink-0 rounded border border-[var(--border-subtle)] bg-[var(--surface-1)] px-2 py-1 text-[11px] text-[var(--text-secondary)] hover:text-[var(--text-primary)]"
                        >
                          {copiedKey === `sec:c:${cf.label}` ? "Copied (30s)" : "Copy"}
                        </button>
                      </div>
                    ))}

                    {/* Version History Recovery */}
                    {revealed.history.length > 0 && (
                      <div className="mt-2 border-t border-[var(--border-subtle)] pt-2">
                        <div className="text-[11px] font-medium text-[var(--text-muted)]">
                          Previous Secret Versions ({revealed.history.length}) — click to recover
                        </div>
                        <div className="mt-1.5 flex flex-wrap gap-1.5">
                          {revealed.history.map((h) => (
                            <button
                              key={h.version_id}
                              type="button"
                              onClick={() => void handleRevealHistory(selectedItem.id, h.version_id)}
                              className="rounded border border-[var(--border-subtle)] bg-[var(--surface-2)] px-2 py-1 font-mono text-[10px] text-[var(--text-secondary)] hover:border-amber-500/40 hover:text-amber-200"
                            >
                              v#{h.version_id} · {h.created_at.slice(0, 16).replace("T", " ")}
                            </button>
                          ))}
                        </div>
                        {historyPreview && (
                          <pre className="mt-2 max-h-32 overflow-auto rounded border border-amber-500/30 bg-[var(--surface-2)] p-2 font-mono text-[11px] text-amber-200">
                            {JSON.stringify(historyPreview.secrets, null, 2)}
                          </pre>
                        )}
                      </div>
                    )}
                  </div>
                )}
              </div>

              {/* Notes & Tags */}
              {selectedItem.notes && (
                <div className="rounded-md border border-[var(--border-subtle)] bg-[var(--surface-2)] p-3">
                  <div className="text-[10px] uppercase tracking-wider text-[var(--text-muted)]">Notes</div>
                  <p className="mt-1 whitespace-pre-wrap text-xs text-[var(--text-secondary)]">{selectedItem.notes}</p>
                </div>
              )}

              {selectedItem.tags.length > 0 && (
                <div className="flex flex-wrap gap-1.5">
                  {selectedItem.tags.map((t) => (
                    <span
                      key={t}
                      className="rounded-full border border-[var(--border-subtle)] bg-[var(--surface-2)] px-2 py-0.5 font-mono text-[10px] text-[var(--text-secondary)]"
                    >
                      #{t}
                    </span>
                  ))}
                </div>
              )}
            </motion.div>
          )}
        </div>
      </div>

      {/* Add / Edit Modal */}
      {formOpen && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-[var(--overlay-backdrop)] p-4 backdrop-blur-xs">
          <form
            onSubmit={(e) => void handleSaveForm(e)}
            className="flex max-h-[90vh] w-full max-w-2xl flex-col overflow-hidden rounded-xl border border-[var(--border-default)] bg-[var(--surface-1)]"
          >
            <div className="flex items-center justify-between border-b border-[var(--border-subtle)] px-4 py-3">
              <div className="flex items-center gap-2">
                <KeyRound className="size-4 text-emerald-400" />
                <h3 className="text-sm font-semibold text-[var(--text-primary)]">
                  {form.id ? "Edit Credential" : "Add New Credential"}
                </h3>
              </div>
              <button type="button" onClick={() => setFormOpen(false)} className="text-[var(--text-muted)] hover:text-[var(--text-primary)]">
                <X className="size-4" />
              </button>
            </div>

            <div className="flex flex-1 flex-col gap-3 overflow-y-auto p-4 text-xs">
              <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
                <label className="flex flex-col gap-1">
                  <span className="text-[var(--text-muted)]">Title *</span>
                  <input
                    required
                    value={form.title}
                    onChange={(e) => setForm({ ...form, title: e.target.value })}
                    placeholder="e.g. Oracle Batam 12GB / Gmail Utama / OpenAI API"
                    className="rounded border border-[var(--border-default)] bg-[var(--surface-2)] px-2.5 py-1.5 text-[var(--text-primary)]"
                  />
                </label>
                <label className="flex flex-col gap-1">
                  <span className="text-[var(--text-muted)]">Category</span>
                  <select
                    value={form.category}
                    onChange={(e) => setForm({ ...form, category: e.target.value as VaultCategory })}
                    className="rounded border border-[var(--border-default)] bg-[var(--surface-2)] px-2.5 py-1.5 text-[var(--text-primary)]"
                  >
                    {Object.entries(CATEGORY_META).map(([k, m]) => (
                      <option key={k} value={k}>
                        {m.label}
                      </option>
                    ))}
                  </select>
                </label>
                <label className="flex flex-col gap-1">
                  <span className="text-[var(--text-muted)]">Provider / Service</span>
                  <input
                    value={form.provider}
                    onChange={(e) => setForm({ ...form, provider: e.target.value })}
                    placeholder="Oracle Cloud, Google, Tencent, GitHub..."
                    className="rounded border border-[var(--border-default)] bg-[var(--surface-2)] px-2.5 py-1.5 text-[var(--text-primary)]"
                  />
                </label>
                <label className="flex flex-col gap-1">
                  <span className="text-[var(--text-muted)]">Environment</span>
                  <select
                    value={form.environment}
                    onChange={(e) => setForm({ ...form, environment: e.target.value as VaultEnvironment })}
                    className="rounded border border-[var(--border-default)] bg-[var(--surface-2)] px-2.5 py-1.5 text-[var(--text-primary)]"
                  >
                    <option value="prod">prod</option>
                    <option value="staging">staging</option>
                    <option value="dev">dev</option>
                    <option value="work">work</option>
                    <option value="personal">personal</option>
                  </select>
                </label>
                <label className="flex flex-col gap-1">
                  <span className="text-[var(--text-muted)]">Username / SSH User</span>
                  <input
                    value={form.username}
                    onChange={(e) => setForm({ ...form, username: e.target.value })}
                    placeholder="ubuntu / root / bleu"
                    className="rounded border border-[var(--border-default)] bg-[var(--surface-2)] px-2.5 py-1.5 font-mono text-[var(--text-primary)]"
                  />
                </label>
                <label className="flex flex-col gap-1">
                  <span className="text-[var(--text-muted)]">Email</span>
                  <input
                    value={form.email}
                    onChange={(e) => setForm({ ...form, email: e.target.value })}
                    placeholder="user@example.com"
                    className="rounded border border-[var(--border-default)] bg-[var(--surface-2)] px-2.5 py-1.5 font-mono text-[var(--text-primary)]"
                  />
                </label>
                <label className="flex flex-col gap-1">
                  <span className="text-[var(--text-muted)]">Public IP / Hostname</span>
                  <input
                    value={form.host}
                    onChange={(e) => setForm({ ...form, host: e.target.value })}
                    placeholder="168.110.201.48"
                    className="rounded border border-[var(--border-default)] bg-[var(--surface-2)] px-2.5 py-1.5 font-mono text-[var(--text-primary)]"
                  />
                </label>
                <label className="flex flex-col gap-1">
                  <span className="text-[var(--text-muted)]">Tailscale IP</span>
                  <input
                    value={form.tailscale_ip}
                    onChange={(e) => setForm({ ...form, tailscale_ip: e.target.value })}
                    placeholder="100.103.133.90"
                    className="rounded border border-[var(--border-default)] bg-[var(--surface-2)] px-2.5 py-1.5 font-mono text-[var(--text-primary)]"
                  />
                </label>
                <label className="flex flex-col gap-1">
                  <span className="text-[var(--text-muted)]">Private IP</span>
                  <input
                    value={form.private_ip}
                    onChange={(e) => setForm({ ...form, private_ip: e.target.value })}
                    placeholder="10.0.0.224"
                    className="rounded border border-[var(--border-default)] bg-[var(--surface-2)] px-2.5 py-1.5 font-mono text-[var(--text-primary)]"
                  />
                </label>
                <label className="flex flex-col gap-1">
                  <span className="text-[var(--text-muted)]">Port</span>
                  <input
                    value={form.port}
                    onChange={(e) => setForm({ ...form, port: e.target.value })}
                    placeholder="22 / 5432 / 443"
                    className="rounded border border-[var(--border-default)] bg-[var(--surface-2)] px-2.5 py-1.5 font-mono text-[var(--text-primary)]"
                  />
                </label>
                <label className="flex flex-col gap-1 sm:col-span-2">
                  <span className="text-[var(--text-muted)]">URL / Console Link</span>
                  <input
                    value={form.url}
                    onChange={(e) => setForm({ ...form, url: e.target.value })}
                    placeholder="https://..."
                    className="rounded border border-[var(--border-default)] bg-[var(--surface-2)] px-2.5 py-1.5 font-mono text-[var(--text-primary)]"
                  />
                </label>
              </div>

              {/* Encrypted Secret Fields */}
              <div className="rounded-lg border border-emerald-500/20 bg-emerald-500/[0.03] p-3">
                <div className="mb-2 flex items-center gap-1.5 text-xs font-medium text-emerald-300">
                  <Lock className="size-3.5" />
                  <span>Encrypted Secret Fields (Stored Encrypted at Rest)</span>
                </div>
                <div className="grid grid-cols-1 gap-2.5">
                  <div className="flex flex-col gap-1">
                    <div className="flex items-center justify-between">
                      <span className="text-[var(--text-muted)]">Password</span>
                      <button
                        type="button"
                        onClick={() => void handleGenerateInto("password", "password")}
                        className="inline-flex items-center gap-1 text-[11px] text-emerald-300 hover:underline"
                      >
                        <Sparkles className="size-3" /> Generate Strong Password
                      </button>
                    </div>
                    <input
                      value={form.password}
                      onChange={(e) => setForm({ ...form, password: e.target.value })}
                      placeholder="Leave empty if key-only"
                      className="rounded border border-[var(--border-default)] bg-[var(--surface-2)] px-2.5 py-1.5 font-mono text-[var(--text-primary)]"
                    />
                  </div>
                  <div className="grid grid-cols-1 gap-2.5 sm:grid-cols-2">
                    <div className="flex flex-col gap-1">
                      <div className="flex items-center justify-between">
                        <span className="text-[var(--text-muted)]">API Key</span>
                        <button
                          type="button"
                          onClick={() => void handleGenerateInto("api_key", "urlsafe")}
                          className="text-[11px] text-emerald-300 hover:underline"
                        >
                          Generate
                        </button>
                      </div>
                      <input
                        value={form.api_key}
                        onChange={(e) => setForm({ ...form, api_key: e.target.value })}
                        className="rounded border border-[var(--border-default)] bg-[var(--surface-2)] px-2.5 py-1.5 font-mono text-[var(--text-primary)]"
                      />
                    </div>
                    <div className="flex flex-col gap-1">
                      <div className="flex items-center justify-between">
                        <span className="text-[var(--text-muted)]">Token / Secret</span>
                        <button
                          type="button"
                          onClick={() => void handleGenerateInto("token", "hex")}
                          className="text-[11px] text-emerald-300 hover:underline"
                        >
                          Generate Hex
                        </button>
                      </div>
                      <input
                        value={form.token}
                        onChange={(e) => setForm({ ...form, token: e.target.value })}
                        className="rounded border border-[var(--border-default)] bg-[var(--surface-2)] px-2.5 py-1.5 font-mono text-[var(--text-primary)]"
                      />
                    </div>
                  </div>
                  <label className="flex flex-col gap-1">
                    <span className="text-[var(--text-muted)]">Connection String / DB URI</span>
                    <input
                      value={form.connection_string}
                      onChange={(e) => setForm({ ...form, connection_string: e.target.value })}
                      placeholder="postgresql://user:pass@host:5432/db"
                      className="rounded border border-[var(--border-default)] bg-[var(--surface-2)] px-2.5 py-1.5 font-mono text-[var(--text-primary)]"
                    />
                  </label>
                  <label className="flex flex-col gap-1">
                    <span className="text-[var(--text-muted)]">Private Key / PEM / Recovery Codes</span>
                    <textarea
                      rows={3}
                      value={form.private_key}
                      onChange={(e) => setForm({ ...form, private_key: e.target.value })}
                      placeholder="-----BEGIN OPENSSH PRIVATE KEY----- ..."
                      className="rounded border border-[var(--border-default)] bg-[var(--surface-2)] px-2.5 py-1.5 font-mono text-[var(--text-primary)]"
                    />
                  </label>
                  <label className="flex flex-col gap-1">
                    <span className="text-[var(--text-muted)]">2FA / TOTP Secret or Recovery Codes</span>
                    <input
                      value={form.recovery_codes}
                      onChange={(e) => setForm({ ...form, recovery_codes: e.target.value })}
                      className="rounded border border-[var(--border-default)] bg-[var(--surface-2)] px-2.5 py-1.5 font-mono text-[var(--text-primary)]"
                    />
                  </label>
                </div>
              </div>

              {/* Custom Unlimited Fields */}
              <div className="rounded-lg border border-[var(--border-subtle)] bg-[var(--surface-2)]/60 p-3">
                <div className="mb-2 flex items-center justify-between">
                  <span className="font-medium text-[var(--text-secondary)]">Custom Fields (Any Key/Value)</span>
                  <button
                    type="button"
                    onClick={() =>
                      setForm({
                        ...form,
                        custom_fields: [...form.custom_fields, { label: "", value: "", is_secret: false }],
                      })
                    }
                    className="inline-flex items-center gap-1 rounded border border-[var(--border-default)] px-2 py-0.5 text-[11px] text-[var(--text-primary)] hover:bg-[var(--surface-2)]"
                  >
                    <Plus className="size-3" /> Add Field
                  </button>
                </div>
                <div className="flex flex-col gap-2">
                  {form.custom_fields.map((cf, idx) => (
                    <div key={idx} className="flex flex-wrap items-center gap-1.5">
                      <input
                        value={cf.label}
                        onChange={(e) => {
                          const next = [...form.custom_fields];
                          next[idx] = { ...cf, label: e.target.value };
                          setForm({ ...form, custom_fields: next });
                        }}
                        placeholder="Label (e.g. OCID, Tenant, IMAP)"
                        className="w-36 rounded border border-[var(--border-default)] bg-[var(--surface-1)] px-2 py-1 text-[var(--text-primary)]"
                      />
                      <input
                        value={cf.value}
                        onChange={(e) => {
                          const next = [...form.custom_fields];
                          next[idx] = { ...cf, value: e.target.value };
                          setForm({ ...form, custom_fields: next });
                        }}
                        placeholder="Value"
                        className="min-w-[160px] flex-1 rounded border border-[var(--border-default)] bg-[var(--surface-1)] px-2 py-1 font-mono text-[var(--text-primary)]"
                      />
                      <label className="inline-flex items-center gap-1 text-[11px] text-[var(--text-muted)]">
                        <input
                          type="checkbox"
                          checked={cf.is_secret}
                          onChange={(e) => {
                            const next = [...form.custom_fields];
                            next[idx] = { ...cf, is_secret: e.target.checked };
                            setForm({ ...form, custom_fields: next });
                          }}
                        />
                        Secret
                      </label>
                      <button
                        type="button"
                        onClick={() =>
                          setForm({
                            ...form,
                            custom_fields: form.custom_fields.filter((_, i) => i !== idx),
                          })
                        }
                        className="p-1 text-[var(--text-muted)] hover:text-rose-400"
                      >
                        <X className="size-3.5" />
                      </button>
                    </div>
                  ))}
                </div>
              </div>

              {/* Tags, Expiration, Notes */}
              <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
                <label className="flex flex-col gap-1">
                  <span className="text-[var(--text-muted)]">Tags (comma-separated)</span>
                  <input
                    value={form.tagsText}
                    onChange={(e) => setForm({ ...form, tagsText: e.target.value })}
                    placeholder="oracle, batam, prod"
                    className="rounded border border-[var(--border-default)] bg-[var(--surface-2)] px-2.5 py-1.5 text-[var(--text-primary)]"
                  />
                </label>
                <label className="flex flex-col gap-1">
                  <span className="text-[var(--text-muted)]">Expires On (Optional)</span>
                  <input
                    type="date"
                    value={form.expires_at}
                    onChange={(e) => setForm({ ...form, expires_at: e.target.value })}
                    className="rounded border border-[var(--border-default)] bg-[var(--surface-2)] px-2.5 py-1.5 text-[var(--text-primary)]"
                  />
                </label>
                <label className="flex flex-col gap-1">
                  <span className="text-[var(--text-muted)]">Rotate Every (Days)</span>
                  <input
                    type="number"
                    min={0}
                    max={3650}
                    value={form.rotate_every_days}
                    onChange={(e) => setForm({ ...form, rotate_every_days: Number(e.target.value) })}
                    className="rounded border border-[var(--border-default)] bg-[var(--surface-2)] px-2.5 py-1.5 text-[var(--text-primary)]"
                  />
                </label>
              </div>
              <label className="flex flex-col gap-1">
                <span className="text-[var(--text-muted)]">Non-Secret Notes</span>
                <textarea
                  rows={2}
                  value={form.notes}
                  onChange={(e) => setForm({ ...form, notes: e.target.value })}
                  placeholder="Operational notes, renewal reminders, billing info..."
                  className="rounded border border-[var(--border-default)] bg-[var(--surface-2)] px-2.5 py-1.5 text-[var(--text-primary)]"
                />
              </label>
            </div>

            <div className="flex items-center justify-end gap-2 border-t border-[var(--border-subtle)] px-4 py-3">
              <button
                type="button"
                onClick={() => setFormOpen(false)}
                className="rounded border border-[var(--border-default)] px-3 py-1.5 text-xs text-[var(--text-secondary)] hover:text-[var(--text-primary)]"
              >
                Cancel
              </button>
              <button
                type="submit"
                disabled={saving}
                className="rounded border border-emerald-500/40 bg-emerald-500/20 px-4 py-1.5 text-xs font-medium text-emerald-200 hover:bg-emerald-500/30 disabled:opacity-50"
              >
                {saving ? "Encrypting & Saving..." : form.id ? "Save Changes" : "Save to Vault"}
              </button>
            </div>
          </form>
        </div>
      )}

      {/* Audit Log Modal */}
      {auditOpen && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-[var(--overlay-backdrop)] p-4 backdrop-blur-xs">
          <div className="flex max-h-[80vh] w-full max-w-xl flex-col overflow-hidden rounded-xl border border-[var(--border-default)] bg-[var(--surface-1)]">
            <div className="flex items-center justify-between border-b border-[var(--border-subtle)] px-4 py-3">
              <div className="flex items-center gap-2">
                <ShieldAlert className="size-4 text-amber-400" />
                <h3 className="text-sm font-semibold text-[var(--text-primary)]">Vault Access Audit Trail</h3>
              </div>
              <button type="button" onClick={() => setAuditOpen(false)} className="text-[var(--text-muted)] hover:text-[var(--text-primary)]">
                <X className="size-4" />
              </button>
            </div>
            <div className="flex-1 overflow-y-auto p-3">
              {auditEvents.length === 0 ? (
                <p className="p-4 text-center text-xs text-[var(--text-muted)]">No audit events yet.</p>
              ) : (
                <div className="flex flex-col gap-1.5">
                  {auditEvents.map((ev) => (
                    <div
                      key={ev.id}
                      className="flex items-center justify-between gap-2 rounded border border-[var(--border-subtle)] bg-[var(--surface-2)] px-3 py-2 text-xs"
                    >
                      <div className="min-w-0">
                        <span className="font-mono font-semibold text-emerald-300">{ev.action}</span>
                        {ev.item_title && <span className="ml-2 text-[var(--text-primary)]">{ev.item_title}</span>}
                        {ev.detail && <div className="truncate font-mono text-[10px] text-[var(--text-muted)]">{ev.detail}</div>}
                      </div>
                      <span className="shrink-0 font-mono text-[10px] text-[var(--text-muted)]">
                        {ev.created_at.slice(0, 19).replace("T", " ")}
                      </span>
                    </div>
                  ))}
                </div>
              )}
            </div>
          </div>
        </div>
      )}

      {/* Encrypted Backup / Restore Modal */}
      {backupOpen && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-[var(--overlay-backdrop)] p-4 backdrop-blur-xs">
          <div className="flex w-full max-w-md flex-col gap-3 rounded-xl border border-[var(--border-default)] bg-[var(--surface-1)] p-4">
            <div className="flex items-center justify-between">
              <h3 className="text-sm font-semibold text-[var(--text-primary)]">Encrypted Vault Backup & Restore</h3>
              <button type="button" onClick={() => setBackupOpen(false)} className="text-[var(--text-muted)] hover:text-[var(--text-primary)]">
                <X className="size-4" />
              </button>
            </div>
            <p className="text-xs text-[var(--text-muted)]">
              Exports are encrypted with a dedicated PBKDF2 + Fernet passphrase so the backup file is safe to keep offline.
            </p>
            <input
              type="password"
              value={backupPass}
              onChange={(e) => setBackupPass(e.target.value)}
              placeholder="Backup passphrase (min 8 chars)"
              className="rounded border border-[var(--border-default)] bg-[var(--surface-2)] px-3 py-2 text-xs text-[var(--text-primary)]"
            />
            {backupMsg && <p className="font-mono text-xs text-emerald-300">{backupMsg}</p>}
            <div className="flex items-center gap-2">
              <button
                type="button"
                onClick={() => void handleExport()}
                className="inline-flex flex-1 items-center justify-center gap-1.5 rounded border border-emerald-500/40 bg-emerald-500/15 px-3 py-2 text-xs font-medium text-emerald-200 hover:bg-emerald-500/25"
              >
                <Download className="size-3.5" /> Export Encrypted JSON
              </button>
              <label className="inline-flex flex-1 cursor-pointer items-center justify-center gap-1.5 rounded border border-[var(--border-default)] bg-[var(--surface-2)] px-3 py-2 text-xs text-[var(--text-primary)] hover:border-[var(--border-strong)]">
                <Upload className="size-3.5" /> Import Backup
                <input type="file" accept=".json,application/json" onChange={(e) => void handleImportFile(e)} className="hidden" />
              </label>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}

export default VaultView;
