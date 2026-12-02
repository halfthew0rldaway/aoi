import * as React from "react";
import {
  AlertCircle,
  BookOpen,
  Calendar,
  CheckCircle2,
  Database,
  Download,
  ExternalLink,
  Eye,
  FilePlus2,
  FileText,
  Folder,
  FolderPlus,
  GraduationCap,
  HardDrive,
  Link2,
  Mail,
  Pause,
  Pencil,
  Play,
  RefreshCw,
  Search,
  Shield,
  Trash2,
  Unlink,
  Upload,
  Video,
} from "lucide-react";

import { Button } from "@/components/ui/button";
import { PaginationControls } from "@/components/ui/pagination-controls";
import { Skeleton } from "@/components/ui/skeleton";
import { nexusApi, requiresCredentialPrompt } from "@/lib/api";
import { cn } from "@/lib/utils";
import type {
  GoogleAccountRecord,
  GoogleAccountsResponse,
  GoogleCollegeOverviewResponse,
  GoogleDriveFileItem,
  GoogleIndexedDocItem,
} from "@/types/nexus";

export interface GoogleDriveViewProps {
  onAuthRequired: () => void;
  onAskFriday?: (prompt: string) => void;
}

type DriveSubTab = "explorer" | "indexed" | "college";

function fmtBytes(bytes?: number | null): string {
  if (bytes == null || bytes < 0) return "—";
  if (bytes >= 1024 ** 4) return `${(bytes / 1024 ** 4).toFixed(2)} TB`;
  if (bytes >= 1024 ** 3) return `${(bytes / 1024 ** 3).toFixed(1)} GB`;
  if (bytes >= 1024 ** 2) return `${(bytes / 1024 ** 2).toFixed(1)} MB`;
  if (bytes >= 1024) return `${Math.round(bytes / 1024)} KB`;
  return `${bytes} B`;
}

export function GoogleDriveView({ onAuthRequired, onAskFriday }: GoogleDriveViewProps) {
  const [accountsResp, setAccountsResp] = React.useState<GoogleAccountsResponse | null>(null);
  const [selectedKey, setSelectedKey] = React.useState<string>("personal_drive");
  const [subTab, setSubTab] = React.useState<DriveSubTab>("explorer");
  const [loading, setLoading] = React.useState(true);
  const [busy, setBusy] = React.useState<string | null>(null);
  const [banner, setBanner] = React.useState<{ ok: boolean; text: string } | null>(null);

  // Explorer state
  const [breadcrumbs, setBreadcrumbs] = React.useState<Array<{ id: string; name: string }>>([
    { id: "root", name: "My Drive" },
  ]);
  const [searchQuery, setSearchQuery] = React.useState("");
  const [recentOnly, setRecentOnly] = React.useState(false);
  const [sharedOnly, setSharedOnly] = React.useState(false);
  const [mimeFilter, setMimeFilter] = React.useState<string>("");
  const [orderBy, setOrderBy] = React.useState<string>("folder,modifiedTime desc");
  const [filesPage, setFilesPage] = React.useState(1);
  const [nextPageToken, setNextPageToken] = React.useState<string | null>(null);
  const [files, setFiles] = React.useState<GoogleDriveFileItem[]>([]);
  const [filesLoading, setFilesLoading] = React.useState(false);
  const [previewDoc, setPreviewDoc] = React.useState<{
    name: string;
    preview: string;
    truncated?: boolean;
    web_view_link?: string;
  } | null>(null);
  const [newFolderName, setNewFolderName] = React.useState("");
  const [showNewDocForm, setShowNewDocForm] = React.useState(false);
  const [newDocTitle, setNewDocTitle] = React.useState("");
  const [newDocContent, setNewDocContent] = React.useState("");
  const uploadInputRef = React.useRef<HTMLInputElement | null>(null);

  // College Gmail search & reader state
  const [gmailQuery, setGmailQuery] = React.useState("");
  const [gmailResults, setGmailResults] = React.useState<
    Array<{ id: string; subject: string; from: string; date: string; snippet: string; url: string }> | null
  >(null);
  const [activeEmail, setActiveEmail] = React.useState<{
    subject: string;
    from: string;
    date: string;
    body: string;
    meet_links: string[];
    attachments: string[];
    url: string;
  } | null>(null);

  // Selective index state
  const [selections, setSelections] = React.useState<
    Array<{ account_key: string; target_id: string; target_kind: string; name: string; include_subfolders: number }>
  >([]);
  const [indexedDocs, setIndexedDocs] = React.useState<GoogleIndexedDocItem[]>([]);
  const [knowledgeQuery, setKnowledgeQuery] = React.useState("");
  const [knowledgeHits, setKnowledgeHits] = React.useState<
    Array<{ doc_key: string; file_name: string; section_ref: string; excerpt: string; source_url: string }>
  >([]);

  // College Workspace state
  const [collegeData, setCollegeData] = React.useState<GoogleCollegeOverviewResponse | null>(null);
  const [collegeLoading, setCollegeLoading] = React.useState(false);
  const [indexedPage, setIndexedPage] = React.useState(1);
  const [collegeEventsPage, setCollegeEventsPage] = React.useState(1);
  const [collegeAssignmentsPage, setCollegeAssignmentsPage] = React.useState(1);
  const [collegeEmailsPage, setCollegeEmailsPage] = React.useState(1);

  const loadAccounts = React.useCallback(async () => {
    setLoading(true);
    try {
      const res = await nexusApi.fetchGoogleAccounts();
      setAccountsResp(res);
    } catch (err) {
      if (requiresCredentialPrompt(err)) onAuthRequired();
      else setBanner({ ok: false, text: err instanceof Error ? err.message : "Failed to load Google accounts." });
    } finally {
      setLoading(false);
    }
  }, [onAuthRequired]);

  const activeAccount: GoogleAccountRecord | null = React.useMemo(
    () => accountsResp?.accounts.find((a) => a.account_key === selectedKey) ?? accountsResp?.accounts[0] ?? null,
    [accountsResp, selectedKey],
  );

  const loadIndex = React.useCallback(async (akey: string) => {
    try {
      const res = await nexusApi.fetchGoogleIndex(akey);
      setSelections(res.selections);
      setIndexedDocs(res.indexed_docs);
    } catch {
      // ignore
    }
  }, []);

  const currentFolderId = breadcrumbs[breadcrumbs.length - 1]?.id ?? "root";

  const loadFiles = React.useCallback(
    async (
      akey: string,
      folderId: string,
      q: string,
      recent: boolean,
      shared = false,
      mime = "",
      pageToken?: string | null,
      order = "folder,modifiedTime desc",
    ) => {
      setFilesLoading(true);
      try {
        const res = await nexusApi.fetchGoogleDriveFiles(akey, {
          folder_id: folderId,
          q: q.trim() || undefined,
          recent,
          shared_with_me: shared,
          mime_filter: mime || undefined,
          page_token: pageToken || undefined,
          order_by: order,
        });
        if (res.ok) {
          setFiles((prev) => (pageToken ? [...prev, ...res.files] : res.files));
          if (!pageToken) setFilesPage(1);
          setNextPageToken(res.next_page_token ?? null);
        } else {
          if (!pageToken) setFiles([]);
          setNextPageToken(null);
        }
      } catch (err) {
        if (requiresCredentialPrompt(err)) onAuthRequired();
        if (!pageToken) setFiles([]);
        setNextPageToken(null);
      } finally {
        setFilesLoading(false);
      }
    },
    [onAuthRequired],
  );

  React.useEffect(() => {
    void loadAccounts();
  }, [loadAccounts]);

  React.useEffect(() => {
    const onMsg = (ev: MessageEvent) => {
      if (ev.data && ev.data.type === "aoi-google-connected") {
        setBanner({ ok: true, text: `Connected ${ev.data.account}.` });
        void loadAccounts();
      }
    };
    window.addEventListener("message", onMsg);
    return () => window.removeEventListener("message", onMsg);
  }, [loadAccounts]);

  React.useEffect(() => {
    if (!activeAccount) return;
    void loadIndex(activeAccount.account_key);
    if (activeAccount.connected) {
      void loadFiles(activeAccount.account_key, currentFolderId, searchQuery, recentOnly, sharedOnly, mimeFilter, null, orderBy);
    } else {
      setFiles([]);
      setNextPageToken(null);
    }
  }, [activeAccount?.account_key, activeAccount?.connected, currentFolderId, searchQuery, recentOnly, sharedOnly, mimeFilter, orderBy, loadFiles, loadIndex]);

  const handleConnect = async (
    includeWrite = false,
    options?: { includeCalendarScope?: boolean; includeCalendarWriteScope?: boolean; includeClassroomScope?: boolean },
  ) => {
    if (!activeAccount) return;
    setBusy("oauth");
    setBanner(null);
    try {
      const res = await nexusApi.startGoogleOAuth(activeAccount.account_key, includeWrite, options);
      if (res.ok && res.authorization_url) {
        window.open(res.authorization_url, "_blank", "noopener,noreferrer,width=560,height=680");
        setBanner({ ok: true, text: "Opened Google OAuth consent window. Complete sign-in there to connect." });
      } else {
        setBanner({ ok: false, text: res.detail || res.error || "OAuth not configured on server." });
      }
    } catch (err) {
      if (requiresCredentialPrompt(err)) onAuthRequired();
      else setBanner({ ok: false, text: err instanceof Error ? err.message : "OAuth start failed." });
    } finally {
      setBusy(null);
    }
  };

  const handleDisconnect = async () => {
    if (!activeAccount) return;
    if (!window.confirm(`Disconnect ${activeAccount.label} and purge all locally indexed excerpts for this account? Cloud files will NOT be deleted.`)) {
      return;
    }
    setBusy("disconnect");
    try {
      const res = await nexusApi.disconnectGoogleAccount(activeAccount.account_key);
      if (res.ok) {
        setBanner({
          ok: true,
          text: `Disconnected ${activeAccount.label} and purged ${res.purged_indexed_docs ?? 0} locally indexed docs.`,
        });
        setPreviewDoc(null);
        await loadAccounts();
      }
    } catch (err) {
      if (requiresCredentialPrompt(err)) onAuthRequired();
    } finally {
      setBusy(null);
    }
  };

  const handleToggleSelection = async (item: GoogleDriveFileItem) => {
    if (!activeAccount) return;
    setBusy(`sel:${item.id}`);
    try {
      await nexusApi.setGoogleIndexSelection({
        account_key: activeAccount.account_key,
        target_id: item.id,
        target_kind: item.is_folder ? "folder" : "file",
        name: item.name,
        include_subfolders: true,
        enabled: !item.selected_for_index,
      });
      await loadIndex(activeAccount.account_key);
      await loadFiles(activeAccount.account_key, currentFolderId, searchQuery, recentOnly);
    } catch (err) {
      if (requiresCredentialPrompt(err)) onAuthRequired();
    } finally {
      setBusy(null);
    }
  };

  const handleSyncIndex = async () => {
    if (!activeAccount) return;
    setBusy("sync");
    setBanner(null);
    try {
      const res = await nexusApi.syncGoogleIndex(activeAccount.account_key);
      if (res.ok) {
        setBanner({
          ok: true,
          text: `Selective sync complete: ${res.indexed ?? 0} indexed, ${res.skipped ?? 0} unchanged/skipped.`,
        });
        await loadIndex(activeAccount.account_key);
        await loadAccounts();
      } else {
        setBanner({ ok: false, text: res.detail || res.error || "Sync failed." });
      }
    } catch (err) {
      if (requiresCredentialPrompt(err)) onAuthRequired();
    } finally {
      setBusy(null);
    }
  };

  const handlePreview = async (item: GoogleDriveFileItem) => {
    if (!activeAccount) return;
    setBusy(`prev:${item.id}`);
    try {
      if (item.mime_type === "application/vnd.google-apps.document") {
        const docRes = await nexusApi.readGoogleDoc(activeAccount.account_key, item.id);
        if (docRes.ok && docRes.content != null) {
          setPreviewDoc({
            name: docRes.title || item.name,
            preview: docRes.content,
            truncated: docRes.truncated,
            web_view_link: docRes.web_view_link,
          });
          return;
        }
      }
      const res = await nexusApi.previewGoogleDriveFile(activeAccount.account_key, item.id);
      if (res.ok && res.preview != null) {
        setPreviewDoc({
          name: res.name || item.name,
          preview: res.preview,
          truncated: res.truncated,
          web_view_link: res.web_view_link,
        });
      } else {
        setBanner({ ok: false, text: res.error || "Preview unsupported for this file type." });
      }
    } catch (err) {
      if (requiresCredentialPrompt(err)) onAuthRequired();
    } finally {
      setBusy(null);
    }
  };

  const handleCreateFolder = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!activeAccount || !newFolderName.trim()) return;
    setBusy("mkdir");
    try {
      const res = await nexusApi.createGoogleDriveFolder(
        activeAccount.account_key,
        newFolderName.trim(),
        currentFolderId,
      );
      if (res.ok) {
        setNewFolderName("");
        setBanner({ ok: true, text: "Folder created." });
        await loadFiles(activeAccount.account_key, currentFolderId, searchQuery, recentOnly, sharedOnly, mimeFilter, null, orderBy);
      } else {
        setBanner({ ok: false, text: res.detail || res.error || "Failed to create folder." });
      }
    } catch (err) {
      if (requiresCredentialPrompt(err)) onAuthRequired();
    } finally {
      setBusy(null);
    }
  };

  const handleUploadFile = async (file: File) => {
    if (!activeAccount) return;
    if (file.size > 25 * 1024 * 1024) {
      setBanner({ ok: false, text: "File exceeds 25 MB upload safety limit." });
      return;
    }
    setBusy("upload");
    setBanner(null);
    try {
      const res = await nexusApi.uploadGoogleDriveFile(activeAccount.account_key, file, currentFolderId, false);
      if (res.ok) {
        setBanner({ ok: true, text: `Uploaded "${res.file?.name || file.name}" to Google Drive.` });
        await loadFiles(activeAccount.account_key, currentFolderId, searchQuery, recentOnly, sharedOnly, mimeFilter, null, orderBy);
      } else {
        setBanner({ ok: false, text: res.detail || res.error || "Upload failed." });
      }
    } catch (err) {
      if (requiresCredentialPrompt(err)) onAuthRequired();
      else setBanner({ ok: false, text: err instanceof Error ? err.message : "Upload failed." });
    } finally {
      setBusy(null);
    }
  };

  const handleCreateDoc = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!activeAccount || !newDocTitle.trim()) return;
    setBusy("newdoc");
    setBanner(null);
    try {
      const res = await nexusApi.createGoogleDoc(activeAccount.account_key, {
        title: newDocTitle.trim(),
        content: newDocContent,
        folder_id: currentFolderId,
      });
      if (res.ok) {
        setNewDocTitle("");
        setNewDocContent("");
        setShowNewDocForm(false);
        setBanner({ ok: true, text: `Created Google Doc "${res.file?.name || newDocTitle.trim()}".` });
        await loadFiles(activeAccount.account_key, currentFolderId, searchQuery, recentOnly, sharedOnly, mimeFilter, null, orderBy);
      } else {
        setBanner({ ok: false, text: res.detail || res.error || "Failed to create Google Doc." });
      }
    } catch (err) {
      if (requiresCredentialPrompt(err)) onAuthRequired();
      else setBanner({ ok: false, text: err instanceof Error ? err.message : "Failed to create Google Doc." });
    } finally {
      setBusy(null);
    }
  };

  const handleRenameItem = async (item: GoogleDriveFileItem) => {
    if (!activeAccount) return;
    const nextName = window.prompt(`Rename "${item.name}" to:`, item.name);
    if (!nextName || !nextName.trim() || nextName.trim() === item.name) return;
    setBusy(`ren:${item.id}`);
    try {
      const res = await nexusApi.renameGoogleDriveFile(activeAccount.account_key, item.id, nextName.trim());
      if (res.ok) {
        setBanner({ ok: true, text: `Renamed to "${nextName.trim()}".` });
        await loadFiles(activeAccount.account_key, currentFolderId, searchQuery, recentOnly, sharedOnly, mimeFilter, null, orderBy);
      } else {
        setBanner({ ok: false, text: res.detail || res.error || "Rename failed." });
      }
    } catch (err) {
      if (requiresCredentialPrompt(err)) onAuthRequired();
    } finally {
      setBusy(null);
    }
  };

  const handleSearchGmail = async (e: React.FormEvent) => {
    e.preventDefault();
    setBusy("gmail");
    try {
      const res = await nexusApi.searchGoogleGmail("college_workspace", gmailQuery.trim() || "newer_than:14d", 15);
      if (res.ok) {
        setGmailResults(res.messages);
        setCollegeEmailsPage(1);
      } else {
        setBanner({ ok: false, text: res.error || "Gmail search failed." });
      }
    } catch (err) {
      if (requiresCredentialPrompt(err)) onAuthRequired();
    } finally {
      setBusy(null);
    }
  };

  const handleReadEmail = async (messageId: string) => {
    setBusy(`mail:${messageId}`);
    try {
      const res = await nexusApi.readGoogleGmailMessage("college_workspace", messageId);
      if (res.ok) {
        setActiveEmail({
          subject: res.subject || "(No subject)",
          from: res.from || "",
          date: res.date || "",
          body: res.body || "",
          meet_links: res.meet_links || [],
          attachments: res.attachments || [],
          url: res.url || `https://mail.google.com/mail/u/0/#inbox/${messageId}`,
        });
      } else {
        setBanner({ ok: false, text: res.error || "Could not load email body." });
      }
    } catch (err) {
      if (requiresCredentialPrompt(err)) onAuthRequired();
    } finally {
      setBusy(null);
    }
  };

  const handleSearchKnowledge = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!activeAccount || knowledgeQuery.trim().length < 2) return;
    setBusy("ksearch");
    try {
      const res = await nexusApi.searchGoogleKnowledge(knowledgeQuery.trim(), activeAccount.account_key);
      setKnowledgeHits(res.results);
    } finally {
      setBusy(null);
    }
  };

  const loadCollegeOverview = async () => {
    setCollegeLoading(true);
    try {
      const res = await nexusApi.fetchGoogleCollegeOverview();
      setCollegeData(res);
    } finally {
      setCollegeLoading(false);
    }
  };

  if (loading && !accountsResp) {
    return (
      <div className="mx-auto flex w-full max-w-[1440px] flex-col gap-4 p-4 sm:p-6">
        <Skeleton className="h-10 w-64" />
        <Skeleton className="h-32 w-full" />
        <Skeleton className="h-64 w-full" />
      </div>
    );
  }

  const oauth = accountsResp?.oauth;
  const quotaPct =
    activeAccount?.storage_used_bytes != null &&
    activeAccount?.storage_limit_bytes &&
    activeAccount.storage_limit_bytes > 0
      ? Math.min(100, Math.round((activeAccount.storage_used_bytes / activeAccount.storage_limit_bytes) * 100))
      : null;

  return (
    <div className="mx-auto flex w-full max-w-[1440px] flex-col gap-5 bg-[var(--bg-base)] p-4 sm:p-6">
      {/* Header + Independent Account Switcher */}
      <section className="surface-card overflow-hidden">
        <div className="flex flex-col gap-3 p-4 sm:flex-row sm:items-center sm:justify-between">
          <div className="min-w-0 space-y-0.5">
            <h1 className="heading-page text-[var(--text-primary)]">
              Google Drive &amp; Workspace
            </h1>
            <p className="text-[13px] text-[var(--text-secondary)]">
              Separate OAuth accounts with strict namespace isolation, read-only default scopes, and selective incremental indexing.
            </p>
          </div>
          <Button variant="secondary" size="sm" onClick={() => void loadAccounts()}>
            <RefreshCw className="size-3.5" strokeWidth={1.5} />
            <span>Refresh</span>
          </Button>
        </div>

        {/* Account Cards (College Workspace vs Personal Drive) */}
        <div className="grid grid-cols-1 divide-y divide-[var(--border-subtle)] border-t border-[var(--border-subtle)] md:grid-cols-2 md:divide-x md:divide-y-0">
          {(accountsResp?.accounts ?? []).map((acct) => {
            const isSelected = acct.account_key === activeAccount?.account_key;
            const isCollege = acct.account_key === "college_workspace";
            return (
              <button
                key={acct.account_key}
                type="button"
                onClick={() => {
                  setSelectedKey(acct.account_key);
                  setBreadcrumbs([{ id: "root", name: "My Drive" }]);
                  setPreviewDoc(null);
                  setSubTab("explorer");
                }}
                className={cn(
                  "flex flex-col gap-1.5 p-4 text-left transition-colors",
                  isSelected ? "bg-[var(--surface-2)]/70" : "hover:bg-[var(--surface-1)]",
                )}
              >
                <div className="flex items-center justify-between gap-2">
                  <div className="flex items-center gap-2">
                    {isCollege ? (
                      <GraduationCap className="size-4 text-[var(--accent-soft)]" strokeWidth={1.5} />
                    ) : (
                      <HardDrive className="size-4 text-[var(--accent-soft)]" strokeWidth={1.5} />
                    )}
                    <span className="text-[13px] font-semibold text-[var(--text-primary)]">
                      {acct.label}
                    </span>
                  </div>
                  <span
                    className={cn(
                      "inline-flex items-center gap-1.5 text-xs font-medium",
                      acct.token_health === "reauthorization_required"
                        ? "text-rose-300"
                        : acct.token_health === "testing_expiring_soon"
                          ? "text-amber-300"
                          : acct.connected
                            ? "text-emerald-300"
                            : "text-[var(--text-muted)]",
                    )}
                  >
                    <span
                      className={cn(
                        "size-1.5 rounded-full",
                        acct.token_health === "reauthorization_required"
                          ? "bg-rose-400"
                          : acct.token_health === "testing_expiring_soon"
                            ? "bg-amber-400"
                            : acct.connected
                              ? "bg-emerald-400"
                              : "bg-[var(--text-muted)]",
                      )}
                    />
                    {acct.token_health === "reauthorization_required"
                      ? "Reauth required"
                      : acct.token_health === "testing_expiring_soon"
                        ? `${acct.email || "Connected"} (expiring soon)`
                        : acct.connected
                          ? acct.email || "Connected"
                          : "Disconnected"}
                  </span>
                </div>
                <p className="text-xs text-[var(--text-secondary)]">{acct.description}</p>
                <div className="flex flex-wrap items-center gap-x-4 gap-y-1 font-mono-tabular text-[11px] text-[var(--text-muted)]">
                  <span>Namespace: {acct.namespace}</span>
                  <span>Selected: {acct.selected_targets_count}</span>
                  <span>Indexed docs: {acct.indexed_docs_count}</span>
                  {acct.storage_limit_bytes && (
                    <span>
                      Storage: {fmtBytes(acct.storage_used_bytes)} / {fmtBytes(acct.storage_limit_bytes)}
                    </span>
                  )}
                </div>
              </button>
            );
          })}
        </div>
      </section>

      {banner && (
        <div
          role={banner.ok ? "status" : "alert"}
          className={cn(
            "flex items-center justify-between gap-2 rounded-xl border px-4 py-2.5 text-xs",
            banner.ok
              ? "border-emerald-500/35 bg-emerald-500/8 text-emerald-200"
              : "border-amber-500/35 bg-amber-500/8 text-amber-200",
          )}
        >
          <span className="flex items-center gap-2">
            {banner.ok ? <CheckCircle2 className="size-4" /> : <AlertCircle className="size-4" />}
            {banner.text}
          </span>
          <button type="button" onClick={() => setBanner(null)} className="text-[11px] opacity-80">
            Dismiss
          </button>
        </div>
      )}

      {/* OAuth Setup Required Guidance (Honest, Never Fabricated) */}
      {oauth && !oauth.configured && (
        <section className="surface-card space-y-2.5 border-amber-500/30 p-4 text-xs">
          <div className="flex items-center gap-2 font-semibold text-amber-200">
            <Shield className="size-4" strokeWidth={1.5} />
            <span>Google OAuth Client Setup Required on VPS</span>
          </div>
          <p className="text-[var(--text-secondary)]">
            No Google OAuth client credentials are configured yet. Both accounts remain safely disconnected until you configure OAuth and grant consent:
          </p>
          <ol className="list-decimal space-y-1 pl-5 text-[var(--text-secondary)]">
            {oauth.setup_steps.map((step, i) => (
              <li key={i}>{step}</li>
            ))}
          </ol>
        </section>
      )}

      {/* Active Account Control Strip */}
      {activeAccount && (
        <section className="surface-card flex flex-col gap-3 p-4 sm:flex-row sm:items-center sm:justify-between">
          <div className="space-y-1 text-xs">
            <div className="flex flex-wrap items-center gap-2">
              <span className="font-semibold text-[var(--text-primary)]">{activeAccount.label}</span>
              <span className="font-mono text-[11px] text-[var(--text-muted)]">
                {activeAccount.has_write_scope ? "Read + drive.file write" : "Read-only scope"}
              </span>
              {quotaPct != null && (
                <span className="font-mono-tabular text-[11px] text-[var(--text-secondary)]">
                  · {fmtBytes(activeAccount.storage_used_bytes)} / {fmtBytes(activeAccount.storage_limit_bytes)} ({quotaPct}%)
                </span>
              )}
            </div>
            {activeAccount.last_error && (
              <div className="text-amber-300">Last error: {activeAccount.last_error}</div>
            )}
          </div>

          <div className="flex flex-wrap items-center gap-2">
            {!activeAccount.connected ? (
              <Button
                variant="primary"
                size="sm"
                disabled={!oauth?.configured || busy === "oauth"}
                onClick={() => void handleConnect(false)}
              >
                <Link2 className="size-3.5" />
                <span>
                  {activeAccount.token_health === "reauthorization_required"
                    ? `Reconnect ${activeAccount.label}`
                    : `Connect ${activeAccount.label} (Read-Only)`}
                </span>
              </Button>
            ) : (
              <>
                {activeAccount.token_health === "testing_expiring_soon" && (
                  <Button
                    variant="primary"
                    size="sm"
                    disabled={busy === "oauth"}
                    onClick={() => void handleConnect(activeAccount.has_write_scope)}
                  >
                    <span>Reconnect (Testing 7d)</span>
                  </Button>
                )}
                {!activeAccount.has_write_scope && (
                  <Button
                    variant="secondary"
                    size="sm"
                    disabled={busy === "oauth"}
                    onClick={() => void handleConnect(true)}
                  >
                    <span>Grant Write (drive.file)</span>
                  </Button>
                )}
                {activeAccount.account_key === "personal_drive" && !activeAccount.calendar_access && (
                  <Button
                    variant="ghost"
                    size="sm"
                    disabled={busy === "oauth"}
                    onClick={() => void handleConnect(activeAccount.has_write_scope, { includeCalendarScope: true })}
                  >
                    <Calendar className="size-3.5" />
                    <span>Enable Calendar</span>
                  </Button>
                )}
                {activeAccount.calendar_access && !activeAccount.calendar_write_access && (
                  <Button
                    variant="ghost"
                    size="sm"
                    disabled={busy === "oauth"}
                    onClick={() =>
                      void handleConnect(activeAccount.has_write_scope, {
                        includeCalendarScope: true,
                        includeCalendarWriteScope: true,
                      })
                    }
                  >
                    <Calendar className="size-3.5" />
                    <span>Enable Calendar Write</span>
                  </Button>
                )}
                <Button
                  variant="ghost"
                  size="sm"
                  disabled={busy === "quota"}
                  onClick={async () => {
                    setBusy("quota");
                    try {
                      const res = await nexusApi.refreshGoogleQuota(activeAccount.account_key);
                      if (res.ok) await loadAccounts();
                    } finally {
                      setBusy(null);
                    }
                  }}
                >
                  <HardDrive className="size-3.5" />
                  <span>Quota</span>
                </Button>
                <Button
                  variant="secondary"
                  size="sm"
                  disabled={busy === "sync"}
                  onClick={() => void handleSyncIndex()}
                >
                  <RefreshCw className={cn("size-3.5", busy === "sync" && "animate-spin")} />
                  <span>Sync Selected ({activeAccount.selected_targets_count})</span>
                </Button>
                <Button
                  variant="ghost"
                  size="sm"
                  onClick={async () => {
                    await nexusApi.updateGoogleAccountSettings(activeAccount.account_key, {
                      indexing_paused: !activeAccount.indexing_paused,
                    });
                    await loadAccounts();
                  }}
                >
                  {activeAccount.indexing_paused ? <Play className="size-3.5" /> : <Pause className="size-3.5" />}
                  <span>{activeAccount.indexing_paused ? "Resume Indexing" : "Pause Indexing"}</span>
                </Button>
                <Button
                  variant="ghost"
                  size="sm"
                  disabled={busy === "disconnect"}
                  onClick={() => void handleDisconnect()}
                >
                  <Unlink className="size-3.5" />
                  <span>Disconnect &amp; Purge</span>
                </Button>
              </>
            )}
          </div>
        </section>
      )}

      {/* Sub-Tabs */}
      {activeAccount && (
        <div
          role="tablist"
          className="inline-flex w-fit flex-wrap items-center gap-1 rounded-lg border border-[var(--border-subtle)] bg-[var(--surface-1)] p-1"
        >
          <button
            type="button"
            role="tab"
            aria-selected={subTab === "explorer"}
            onClick={() => setSubTab("explorer")}
            className={cn(
              "rounded-md px-3 py-1.5 text-xs font-medium",
              subTab === "explorer"
                ? "bg-[var(--surface-3)] text-[var(--text-primary)]"
                : "text-[var(--text-secondary)] hover:text-[var(--text-primary)]",
            )}
          >
            Drive Explorer
          </button>
          <button
            type="button"
            role="tab"
            aria-selected={subTab === "indexed"}
            onClick={() => setSubTab("indexed")}
            className={cn(
              "rounded-md px-3 py-1.5 text-xs font-medium",
              subTab === "indexed"
                ? "bg-[var(--surface-3)] text-[var(--text-primary)]"
                : "text-[var(--text-secondary)] hover:text-[var(--text-primary)]",
            )}
          >
            Selective Knowledge ({indexedDocs.length})
          </button>
          {activeAccount.account_key === "college_workspace" && (
            <button
              type="button"
              role="tab"
              aria-selected={subTab === "college"}
              onClick={() => {
                setSubTab("college");
                if (activeAccount.connected && !collegeData) void loadCollegeOverview();
              }}
              className={cn(
                "rounded-md px-3 py-1.5 text-xs font-medium",
                subTab === "college"
                  ? "bg-[var(--surface-3)] text-[var(--text-primary)]"
                  : "text-[var(--text-secondary)] hover:text-[var(--text-primary)]",
              )}
            >
              College Workspace (Gmail / Calendar / Classroom)
            </button>
          )}
        </div>
      )}

      {/* Sub-Tab 1: Drive Explorer */}
      {activeAccount && subTab === "explorer" && (
        <section className="surface-card overflow-hidden">
          <div className="flex flex-wrap items-center justify-between gap-2 border-b border-[var(--border-subtle)] px-4 py-3">
            <nav aria-label="Folder breadcrumbs" className="flex flex-wrap items-center gap-1 text-xs">
              {breadcrumbs.map((bc, idx) => (
                <React.Fragment key={bc.id}>
                  {idx > 0 && <span className="text-[var(--text-muted)]">/</span>}
                  <button
                    type="button"
                    onClick={() => setBreadcrumbs((prev) => prev.slice(0, idx + 1))}
                    className={cn(
                      "rounded px-1.5 py-0.5 hover:bg-[var(--surface-2)]",
                      idx === breadcrumbs.length - 1
                        ? "font-medium text-[var(--text-primary)]"
                        : "text-[var(--text-secondary)]",
                    )}
                  >
                    {bc.name}
                  </button>
                </React.Fragment>
              ))}
            </nav>

            <div className="flex flex-wrap items-center gap-2">
              <div className="relative">
                <Search className="pointer-events-none absolute left-2.5 top-1/2 size-3.5 -translate-y-1/2 text-[var(--text-muted)]" />
                <input
                  type="search"
                  value={searchQuery}
                  onChange={(e) => setSearchQuery(e.target.value)}
                  placeholder="Search Drive files..."
                  disabled={!activeAccount.connected}
                  className="h-7 w-44 rounded-md border border-[var(--border-subtle)] bg-[var(--bg-base)] pl-8 pr-2 text-xs text-[var(--text-primary)] disabled:opacity-50"
                />
              </div>
              <label className="inline-flex items-center gap-1.5 text-xs text-[var(--text-secondary)]">
                <input
                  type="checkbox"
                  checked={recentOnly}
                  disabled={!activeAccount.connected}
                  onChange={(e) => {
                    setRecentOnly(e.target.checked);
                    if (e.target.checked) setSharedOnly(false);
                  }}
                />
                <span>Recent</span>
              </label>
              <label className="inline-flex items-center gap-1.5 text-xs text-[var(--text-secondary)]">
                <input
                  type="checkbox"
                  checked={sharedOnly}
                  disabled={!activeAccount.connected}
                  onChange={(e) => {
                    setSharedOnly(e.target.checked);
                    if (e.target.checked) setRecentOnly(false);
                  }}
                />
                <span>Shared</span>
              </label>
              <select
                aria-label="Filter file type"
                value={mimeFilter}
                disabled={!activeAccount.connected}
                onChange={(e) => setMimeFilter(e.target.value)}
                className="h-7 rounded-md border border-[var(--border-subtle)] bg-[var(--bg-base)] px-2 text-xs text-[var(--text-primary)] disabled:opacity-50"
              >
                <option value="">All types</option>
                <option value="folders">Folders</option>
                <option value="docs">Docs</option>
                <option value="pdf">PDF</option>
                <option value="sheets">Sheets</option>
                <option value="slides">Slides</option>
              </select>
              <select
                aria-label="Sort files"
                value={orderBy}
                disabled={!activeAccount.connected}
                onChange={(e) => setOrderBy(e.target.value)}
                className="h-7 rounded-md border border-[var(--border-subtle)] bg-[var(--bg-base)] px-2 text-xs text-[var(--text-primary)] disabled:opacity-50"
              >
                <option value="folder,modifiedTime desc">Modified (newest)</option>
                <option value="folder,name">Name (A–Z)</option>
                <option value="quotaBytesUsed desc">Size (largest)</option>
              </select>
              {activeAccount.connected && activeAccount.has_write_scope && (
                <>
                  <input
                    ref={uploadInputRef}
                    type="file"
                    className="hidden"
                    onChange={(e) => {
                      const f = e.target.files?.[0];
                      if (f) void handleUploadFile(f);
                      e.target.value = "";
                    }}
                  />
                  <Button
                    type="button"
                    variant="secondary"
                    size="sm"
                    disabled={busy === "upload"}
                    onClick={() => uploadInputRef.current?.click()}
                  >
                    <Upload className="size-3.5" />
                    <span>{busy === "upload" ? "Uploading..." : "Upload"}</span>
                  </Button>
                  <Button
                    type="button"
                    variant="secondary"
                    size="sm"
                    onClick={() => setShowNewDocForm((v) => !v)}
                  >
                    <FilePlus2 className="size-3.5" />
                    <span>New Doc</span>
                  </Button>
                  <form onSubmit={(e) => void handleCreateFolder(e)} className="flex items-center gap-1">
                    <input
                      type="text"
                      value={newFolderName}
                      onChange={(e) => setNewFolderName(e.target.value)}
                      placeholder="New folder..."
                      className="h-7 w-28 rounded-md border border-[var(--border-subtle)] bg-[var(--bg-base)] px-2 text-xs text-[var(--text-primary)]"
                    />
                    <Button type="submit" variant="secondary" size="sm" disabled={busy === "mkdir"} aria-label="Create folder">
                      <FolderPlus className="size-3.5" />
                    </Button>
                  </form>
                </>
              )}
            </div>
          </div>

          {showNewDocForm && activeAccount.connected && activeAccount.has_write_scope && (
            <form
              onSubmit={(e) => void handleCreateDoc(e)}
              className="space-y-2 border-b border-[var(--border-subtle)] bg-[var(--bg-base)]/70 px-4 py-3 text-xs"
            >
              <div className="flex items-center justify-between">
                <span className="font-medium text-[var(--text-primary)]">Create Native Google Doc in current folder</span>
                <button type="button" onClick={() => setShowNewDocForm(false)} className="text-[var(--text-muted)] hover:text-[var(--text-primary)]">
                  Cancel
                </button>
              </div>
              <input
                type="text"
                value={newDocTitle}
                onChange={(e) => setNewDocTitle(e.target.value)}
                placeholder="Document title..."
                required
                className="h-8 w-full rounded-md border border-[var(--border-subtle)] bg-[var(--surface-1)] px-2.5 text-xs text-[var(--text-primary)]"
              />
              <textarea
                value={newDocContent}
                onChange={(e) => setNewDocContent(e.target.value)}
                placeholder="Initial content (optional)..."
                rows={3}
                className="w-full rounded-md border border-[var(--border-subtle)] bg-[var(--surface-1)] p-2.5 text-xs text-[var(--text-primary)]"
              />
              <div className="flex justify-end">
                <Button type="submit" variant="primary" size="sm" disabled={busy === "newdoc"}>
                  <FilePlus2 className="size-3.5" />
                  <span>{busy === "newdoc" ? "Creating..." : "Create Google Doc"}</span>
                </Button>
              </div>
            </form>
          )}

          {!activeAccount.connected ? (
            <div className="px-4 py-10 text-center text-xs text-[var(--text-muted)]">
              Connect <strong className="text-[var(--text-primary)]">{activeAccount.label}</strong> to browse folders, preview documents, and select folders for knowledge indexing.
            </div>
          ) : filesLoading ? (
            <div className="space-y-2 p-4">
              <Skeleton className="h-8 w-full" />
              <Skeleton className="h-8 w-full" />
            </div>
          ) : files.length === 0 ? (
            <div className="px-4 py-8 text-center text-xs text-[var(--text-muted)]">
              No files found in this view.
            </div>
          ) : (
            <div className="divide-y divide-[var(--border-subtle)]">
              {files.slice((filesPage - 1) * 12, filesPage * 12).map((item) => (
                <div
                  key={item.id}
                  className="flex flex-col gap-2 px-4 py-2.5 sm:flex-row sm:items-center sm:justify-between"
                >
                  <div className="flex min-w-0 items-center gap-2.5">
                    {item.is_folder ? (
                      <Folder className="size-4 shrink-0 text-[var(--accent-soft)]" strokeWidth={1.5} />
                    ) : (
                      <FileText className="size-4 shrink-0 text-[var(--text-muted)]" strokeWidth={1.5} />
                    )}
                    <div className="min-w-0">
                      {item.is_folder ? (
                        <button
                          type="button"
                          onClick={() =>
                            setBreadcrumbs((prev) => [...prev, { id: item.id, name: item.name }])
                          }
                          className="truncate text-left text-xs font-medium text-[var(--text-primary)] hover:text-[var(--accent-soft)]"
                        >
                          {item.name}
                        </button>
                      ) : (
                        <div className="truncate text-xs font-medium text-[var(--text-primary)]">
                          {item.name}
                        </div>
                      )}
                      <div className="flex flex-wrap items-center gap-2 font-mono-tabular text-[11px] text-[var(--text-muted)]">
                        {item.size_bytes != null && <span>{fmtBytes(item.size_bytes)}</span>}
                        {item.modified_time && <span>{item.modified_time.slice(0, 10)}</span>}
                        {item.indexed && <span className="text-emerald-300">Indexed</span>}
                      </div>
                    </div>
                  </div>

                  <div className="flex shrink-0 flex-wrap items-center gap-1.5">
                    {item.indexable && (
                      <Button
                        variant={item.selected_for_index ? "primary" : "secondary"}
                        size="sm"
                        disabled={busy === `sel:${item.id}`}
                        onClick={() => void handleToggleSelection(item)}
                      >
                        <Database className="size-3" />
                        <span>{item.selected_for_index ? "Selected" : "Index"}</span>
                      </Button>
                    )}
                    {!item.is_folder && item.indexable && (
                      <Button
                        variant="ghost"
                        size="sm"
                        disabled={busy === `prev:${item.id}`}
                        onClick={() => void handlePreview(item)}
                      >
                        <Eye className="size-3.5" />
                        <span>Preview</span>
                      </Button>
                    )}
                    {!item.is_folder && (
                      <a
                        href={`/api/google/drive/${encodeURIComponent(activeAccount.account_key)}/files/${encodeURIComponent(item.id)}/download`}
                        className="inline-flex h-7 items-center gap-1 rounded-md px-2 text-xs text-[var(--text-secondary)] hover:bg-[var(--surface-2)] hover:text-[var(--text-primary)]"
                      >
                        <Download className="size-3" />
                        <span>Download</span>
                      </a>
                    )}
                    {activeAccount.has_write_scope && (
                      <Button
                        variant="ghost"
                        size="sm"
                        disabled={busy === `ren:${item.id}`}
                        onClick={() => void handleRenameItem(item)}
                      >
                        <Pencil className="size-3" />
                        <span>Rename</span>
                      </Button>
                    )}
                    {item.web_view_link && (
                      <a
                        href={item.web_view_link}
                        target="_blank"
                        rel="noreferrer"
                        className="inline-flex h-7 items-center gap-1 rounded-md px-2 text-xs text-[var(--text-secondary)] hover:bg-[var(--surface-2)] hover:text-[var(--text-primary)]"
                      >
                        <span>Open</span>
                        <ExternalLink className="size-3" />
                      </a>
                    )}
                  </div>
                </div>
              ))}
              <div className="flex flex-wrap items-center justify-between gap-2 px-4 py-3">
                <PaginationControls
                  page={filesPage}
                  pageSize={12}
                  totalItems={files.length}
                  onPageChange={setFilesPage}
                  itemLabel="files"
                  className="flex-1 border-t-0 pt-0"
                />
                {nextPageToken && (
                  <Button
                    variant="secondary"
                    size="sm"
                    disabled={filesLoading}
                    onClick={() =>
                      void loadFiles(
                        activeAccount.account_key,
                        currentFolderId,
                        searchQuery,
                        recentOnly,
                        sharedOnly,
                        mimeFilter,
                        nextPageToken,
                        orderBy,
                      )
                    }
                  >
                    <span>{filesLoading ? "Loading..." : "Load more from Drive"}</span>
                  </Button>
                )}
              </div>
            </div>
          )}

          {previewDoc && (
            <div className="border-t border-[var(--border-subtle)] bg-[var(--bg-base)]/80 p-4 text-xs">
              <div className="mb-2 flex items-center justify-between gap-2">
                <span className="font-semibold text-[var(--text-primary)]">
                  Preview: {previewDoc.name}{" "}
                  <span className="font-normal text-[var(--text-muted)]">(untrusted document excerpt)</span>
                </span>
                <button
                  type="button"
                  onClick={() => setPreviewDoc(null)}
                  className="text-[var(--text-muted)] hover:text-[var(--text-primary)]"
                >
                  Close
                </button>
              </div>
              <pre className="max-h-64 overflow-auto whitespace-pre-wrap rounded-lg border border-[var(--border-subtle)] bg-[var(--surface-1)] p-3 font-mono text-[11px] text-[var(--text-secondary)]">
                {previewDoc.preview}
              </pre>
            </div>
          )}
        </section>
      )}

      {/* Sub-Tab 2: Selective Indexed Knowledge & Local Search */}
      {activeAccount && subTab === "indexed" && (
        <div className="space-y-4">
          <section className="surface-card space-y-3 p-4">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <h2 className="text-sm font-semibold text-[var(--text-primary)]">
                Search Isolated Index ({activeAccount.namespace})
              </h2>
              <span className="text-xs text-[var(--text-muted)]">
                Private namespace · never mixed into public crawler intel
              </span>
            </div>
            <form onSubmit={(e) => void handleSearchKnowledge(e)} className="flex gap-2">
              <input
                type="search"
                value={knowledgeQuery}
                onChange={(e) => setKnowledgeQuery(e.target.value)}
                placeholder="Search indexed excerpts from this Google account..."
                className="h-8 flex-1 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-base)] px-3 text-xs text-[var(--text-primary)]"
              />
              <Button type="submit" variant="secondary" size="sm" disabled={busy === "ksearch"}>
                <Search className="size-3.5" />
                <span>Search</span>
              </Button>
            </form>
            {knowledgeHits.length > 0 && (
              <div className="divide-y divide-[var(--border-subtle)] rounded-lg border border-[var(--border-subtle)]">
                {knowledgeHits.map((hit, idx) => (
                  <div key={`${hit.doc_key}-${idx}`} className="space-y-1 p-3 text-xs">
                    <div className="flex items-center justify-between gap-2">
                      <span className="font-medium text-[var(--text-primary)]">
                        {hit.file_name} <span className="font-mono text-[11px] text-[var(--text-muted)]">({hit.section_ref})</span>
                      </span>
                      <a
                        href={hit.source_url}
                        target="_blank"
                        rel="noreferrer"
                        className="inline-flex items-center gap-1 text-[11px] text-[var(--accent-soft)] hover:underline"
                      >
                        <span>Original Doc</span>
                        <ExternalLink className="size-3" />
                      </a>
                    </div>
                    <p className="text-[var(--text-secondary)]">{hit.excerpt}</p>
                  </div>
                ))}
              </div>
            )}
          </section>

          <section className="surface-card overflow-hidden">
            <div className="flex items-center justify-between border-b border-[var(--border-subtle)] px-4 py-3">
              <h2 className="text-sm font-semibold text-[var(--text-primary)]">
                Selected Targets ({selections.length}) &amp; Indexed Documents ({indexedDocs.length})
              </h2>
              <span className="text-xs text-[var(--text-muted)]">
                Removing local index never deletes the cloud Drive file
              </span>
            </div>
            {indexedDocs.length === 0 ? (
              <div className="px-4 py-6 text-center text-xs text-[var(--text-muted)]">
                No documents indexed locally for this account yet. Select folders or files in Drive Explorer and run Sync Selected.
              </div>
            ) : (
              <>
                <div className="divide-y divide-[var(--border-subtle)]">
                  {indexedDocs.slice((indexedPage - 1) * 8, indexedPage * 8).map((doc) => (
                    <div key={doc.doc_key} className="flex items-center justify-between gap-3 px-4 py-2.5 text-xs">
                      <div className="min-w-0">
                        <div className="truncate font-medium text-[var(--text-primary)]">{doc.file_name}</div>
                        <div className="font-mono-tabular text-[11px] text-[var(--text-muted)]">
                          {doc.doc_path} · {doc.chunk_count} sections · indexed {doc.indexed_at.slice(0, 16).replace("T", " ")}
                        </div>
                      </div>
                      <div className="flex shrink-0 items-center gap-2">
                        <a
                          href={doc.source_url}
                          target="_blank"
                          rel="noreferrer"
                          className="text-[11px] text-[var(--accent-soft)] hover:underline"
                        >
                          Open
                        </a>
                        <Button
                          variant="ghost"
                          size="sm"
                          onClick={async () => {
                            await nexusApi.removeGoogleIndexedDoc(doc.account_key, doc.file_id);
                            await loadIndex(activeAccount.account_key);
                            await loadAccounts();
                          }}
                        >
                          <Trash2 className="size-3.5" />
                          <span>Remove Index</span>
                        </Button>
                      </div>
                    </div>
                  ))}
                </div>
                <div className="px-4 pb-3">
                  <PaginationControls
                    page={indexedPage}
                    pageSize={8}
                    totalItems={indexedDocs.length}
                    onPageChange={setIndexedPage}
                    itemLabel="indexed documents"
                  />
                </div>
              </>
            )}
          </section>
        </div>
      )}

      {/* Sub-Tab 3: College Workspace Intelligence */}
      {activeAccount && activeAccount.account_key === "college_workspace" && subTab === "college" && (
        <div className="space-y-4">
          <div className="flex items-center justify-between">
            <span className="text-xs text-[var(--text-secondary)]">
              Read-only academic overview — never sends emails, submits work, or modifies events automatically.
            </span>
            <div className="flex items-center gap-2">
              {onAskFriday && activeAccount.connected && (
                <Button
                  variant="secondary"
                  size="sm"
                  onClick={() =>
                    onAskFriday("Summarize my upcoming College Workspace deadlines, announcements, and Google Meet links.")
                  }
                >
                  <span>Summarize in Friday</span>
                </Button>
              )}
              <Button
                variant="secondary"
                size="sm"
                disabled={!activeAccount.connected || collegeLoading}
                onClick={() => void loadCollegeOverview()}
              >
                <RefreshCw className={cn("size-3.5", collegeLoading && "animate-spin")} />
                <span>Refresh College Feed</span>
              </Button>
            </div>
          </div>

          {!activeAccount.connected ? (
            <div className="surface-card px-4 py-8 text-center text-xs text-[var(--text-muted)]">
              Connect College Workspace above to view academic Gmail, Calendar Meet links, and Classroom deadlines.
            </div>
          ) : (
            <div className="grid grid-cols-1 gap-4 lg:grid-cols-3">
              <section className="surface-card space-y-2 p-4 text-xs">
                <div className="flex items-center gap-2 font-semibold text-[var(--text-primary)]">
                  <Calendar className="size-4 text-[var(--accent-soft)]" />
                  <span>Upcoming Calendar &amp; Meet</span>
                </div>
                {(collegeData?.events ?? []).length === 0 ? (
                  <p className="text-[var(--text-muted)]">No upcoming events retrieved.</p>
                ) : (
                  <>
                    {(collegeData?.events ?? []).slice((collegeEventsPage - 1) * 5, collegeEventsPage * 5).map((ev) => (
                      <div key={ev.id} className="border-b border-[var(--border-subtle)] pb-2">
                        <div className="font-medium text-[var(--text-primary)]">{ev.summary}</div>
                        <div className="font-mono-tabular text-[11px] text-[var(--text-muted)]">{ev.start}</div>
                        {ev.meet_link && (
                          <a
                            href={ev.meet_link}
                            target="_blank"
                            rel="noreferrer"
                            className="mt-1 inline-flex items-center gap-1 text-[11px] text-emerald-300 hover:underline"
                          >
                            <Video className="size-3" />
                            <span>Join Google Meet</span>
                          </a>
                        )}
                      </div>
                    ))}
                    <PaginationControls
                      page={collegeEventsPage}
                      pageSize={5}
                      totalItems={(collegeData?.events ?? []).length}
                      onPageChange={setCollegeEventsPage}
                      itemLabel="events"
                    />
                  </>
                )}
              </section>

              <section className="surface-card space-y-2 p-4 text-xs">
                <div className="flex items-center gap-2 font-semibold text-[var(--text-primary)]">
                  <BookOpen className="size-4 text-[var(--accent-soft)]" />
                  <span>Classroom Deadlines</span>
                </div>
                {(collegeData?.assignments ?? []).length === 0 ? (
                  <p className="text-[var(--text-muted)]">No active Classroom assignments retrieved.</p>
                ) : (
                  <>
                    {(collegeData?.assignments ?? []).slice((collegeAssignmentsPage - 1) * 5, collegeAssignmentsPage * 5).map((a) => (
                      <div key={a.id} className="border-b border-[var(--border-subtle)] pb-2">
                        <div className="font-medium text-[var(--text-primary)]">{a.title}</div>
                        <div className="text-[11px] text-[var(--text-muted)]">
                          {a.course} · Due: {a.due_date || "No due date"}
                        </div>
                      </div>
                    ))}
                    <PaginationControls
                      page={collegeAssignmentsPage}
                      pageSize={5}
                      totalItems={(collegeData?.assignments ?? []).length}
                      onPageChange={setCollegeAssignmentsPage}
                      itemLabel="deadlines"
                    />
                  </>
                )}
              </section>

              <section className="surface-card space-y-2.5 p-4 text-xs">
                <div className="flex items-center gap-2 font-semibold text-[var(--text-primary)]">
                  <Mail className="size-4 text-[var(--accent-soft)]" />
                  <span>Academic Emails (Gmail)</span>
                </div>
                <form onSubmit={(e) => void handleSearchGmail(e)} className="flex gap-1.5">
                  <input
                    type="search"
                    value={gmailQuery}
                    onChange={(e) => setGmailQuery(e.target.value)}
                    placeholder="Search Gmail (e.g. dosen, Capstone)..."
                    className="h-7 flex-1 rounded-md border border-[var(--border-subtle)] bg-[var(--bg-base)] px-2 text-xs text-[var(--text-primary)]"
                  />
                  <Button type="submit" variant="secondary" size="sm" disabled={busy === "gmail"}>
                    <Search className="size-3" />
                  </Button>
                </form>
                {(() => {
                  const list = gmailResults ?? collegeData?.emails ?? [];
                  if (list.length === 0) {
                    return <p className="text-[var(--text-muted)]">No recent emails retrieved.</p>;
                  }
                  return (
                    <>
                      {list.slice((collegeEmailsPage - 1) * 5, collegeEmailsPage * 5).map((em) => (
                        <div key={em.id} className="border-b border-[var(--border-subtle)] pb-2">
                          <div className="flex items-start justify-between gap-2">
                            <button
                              type="button"
                              disabled={busy === `mail:${em.id}`}
                              onClick={() => void handleReadEmail(em.id)}
                              className="text-left font-medium text-[var(--text-primary)] hover:text-[var(--accent-soft)]"
                            >
                              {em.subject}
                            </button>
                            <a
                              href={em.url}
                              target="_blank"
                              rel="noreferrer"
                              aria-label="Open in Gmail"
                              className="shrink-0 text-[var(--text-muted)] hover:text-[var(--text-primary)]"
                            >
                              <ExternalLink className="size-3" />
                            </a>
                          </div>
                          <div className="truncate text-[11px] text-[var(--text-muted)]">{em.from}</div>
                        </div>
                      ))}
                      <PaginationControls
                        page={collegeEmailsPage}
                        pageSize={5}
                        totalItems={list.length}
                        onPageChange={setCollegeEmailsPage}
                        itemLabel="emails"
                      />
                    </>
                  );
                })()}
              </section>
            </div>
          )}

          {activeEmail && (
            <section className="surface-card space-y-2.5 p-4 text-xs">
              <div className="flex flex-wrap items-start justify-between gap-2 border-b border-[var(--border-subtle)] pb-2">
                <div className="min-w-0">
                  <h3 className="font-semibold text-[var(--text-primary)]">{activeEmail.subject}</h3>
                  <div className="text-[11px] text-[var(--text-muted)]">
                    {activeEmail.from} · {activeEmail.date}
                  </div>
                </div>
                <div className="flex items-center gap-2">
                  <a
                    href={activeEmail.url}
                    target="_blank"
                    rel="noreferrer"
                    className="inline-flex items-center gap-1 text-[11px] text-[var(--accent-soft)] hover:underline"
                  >
                    <span>Open in Gmail</span>
                    <ExternalLink className="size-3" />
                  </a>
                  <button
                    type="button"
                    onClick={() => setActiveEmail(null)}
                    className="text-[11px] text-[var(--text-muted)] hover:text-[var(--text-primary)]"
                  >
                    Close
                  </button>
                </div>
              </div>
              {activeEmail.meet_links.length > 0 && (
                <div className="flex flex-wrap gap-2">
                  {activeEmail.meet_links.map((link) => (
                    <a
                      key={link}
                      href={link}
                      target="_blank"
                      rel="noreferrer"
                      className="inline-flex items-center gap-1 rounded-md border border-emerald-500/35 bg-emerald-500/10 px-2 py-1 text-[11px] text-emerald-300 hover:underline"
                    >
                      <Video className="size-3" />
                      <span>Join Google Meet</span>
                    </a>
                  ))}
                </div>
              )}
              {activeEmail.attachments.length > 0 && (
                <div className="text-[11px] text-[var(--text-muted)]">
                  Attachments: {activeEmail.attachments.join(", ")}
                </div>
              )}
              <pre className="max-h-72 overflow-auto whitespace-pre-wrap rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-base)] p-3 font-sans text-xs leading-relaxed text-[var(--text-secondary)]">
                {activeEmail.body || "(Empty message body)"}
              </pre>
            </section>
          )}
        </div>
      )}
    </div>
  );
}

export default GoogleDriveView;
