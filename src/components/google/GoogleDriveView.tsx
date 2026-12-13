import * as React from "react";
import { fridayCharacterController } from "@/character/controller";
import {
  Activity,
  AlertCircle,
  BookOpen,
  Calendar,
  CheckCircle2,
  Copy,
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
  Info,
  LayoutGrid,
  Link2,
  List as ListIcon,
  Mail,
  Pause,
  Pencil,
  Play,
  RefreshCw,
  Search,
  Shield,
  Star,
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
  GoogleFolderStatsResponse,
  GoogleIndexedDocItem,
} from "@/types/nexus";

const LazyGoogleDrivePreviewModal = React.lazy(
  () => import("@/components/google/GoogleDrivePreviewModal"),
);

export interface GoogleDriveViewProps {
  onAuthRequired: () => void;
  folderTarget?: import("@/types/nexus").DriveFolderTarget;
  onAskFriday?: import("@/types/nexus").AskFriday;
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

export function GoogleDriveView({ onAuthRequired, onAskFriday, folderTarget }: GoogleDriveViewProps) {
  const [accountsResp, setAccountsResp] = React.useState<GoogleAccountsResponse | null>(null);
  const [selectedKey, setSelectedKey] = React.useState<string>(folderTarget?.accountKey ?? "personal_drive");
  const [subTab, setSubTab] = React.useState<DriveSubTab>("explorer");
  const [loading, setLoading] = React.useState(true);
  const [busy, setBusy] = React.useState<string | null>(null);
  const [banner, setBanner] = React.useState<{ ok: boolean; text: string } | null>(null);

  // Explorer state
  const [breadcrumbs, setBreadcrumbs] = React.useState<Array<{ id: string; name: string }>>(() => {
    const extra = (folderTarget?.breadcrumbs ?? []).filter((crumb) => crumb.id !== "root");
    return [{ id: "root", name: "My Drive" }, ...extra];
  });

  React.useEffect(() => {
    if (!folderTarget) return;
    setSubTab("explorer");
    setDriveSection("my_drive");
    setSearchQuery("");
    setSelectedKey(folderTarget.accountKey);
    const extra = folderTarget.breadcrumbs.filter((crumb) => crumb.id !== "root");
    setBreadcrumbs([{ id: "root", name: "My Drive" }, ...extra]);
  }, [folderTarget]);
  const [searchQuery, setSearchQuery] = React.useState("");
  const [driveSection, setDriveSection] = React.useState<"my_drive" | "recent" | "shared" | "starred">("my_drive");
  const [viewMode, setViewMode] = React.useState<"list" | "grid">("list");
  const [mimeFilter, setMimeFilter] = React.useState<string>("");
  const [orderBy, setOrderBy] = React.useState<string>("folder,modifiedTime desc");
  const [filesPage, setFilesPage] = React.useState(1);
  const [filesPageSize, setFilesPageSize] = React.useState(12);
  const [nextPageToken, setNextPageToken] = React.useState<string | null>(null);
  const [files, setFiles] = React.useState<GoogleDriveFileItem[]>([]);
  const [filesLoading, setFilesLoading] = React.useState(false);
  const [previewFile, setPreviewFile] = React.useState<GoogleDriveFileItem | null>(null);
  const [detailItem, setDetailItem] = React.useState<GoogleDriveFileItem | null>(null);
  const [folderStats, setFolderStats] = React.useState<GoogleFolderStatsResponse | null>(null);
  const [statsLoading, setStatsLoading] = React.useState(false);
  const [selectedIds, setSelectedIds] = React.useState<Set<string>>(() => new Set());
  const [dragActive, setDragActive] = React.useState(false);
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
      section: "my_drive" | "recent" | "shared" | "starred",
      mime = "",
      pageToken?: string | null,
      order = "folder,modifiedTime desc",
    ) => {
      setFilesLoading(true);
      try {
        const res = await nexusApi.fetchGoogleDriveFiles(akey, {
          folder_id: folderId,
          q: q.trim() || undefined,
          recent: section === "recent",
          shared_with_me: section === "shared",
          starred: section === "starred",
          mime_filter: mime || undefined,
          page_token: pageToken || undefined,
          page_size: 50,
          order_by: order,
        });
        if (res.ok) {
          setFiles((prev) => (pageToken ? [...prev, ...res.files] : res.files));
          if (!pageToken) {
            setFilesPage(1);
            setSelectedIds(new Set());
          }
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

  const reloadCurrentFiles = React.useCallback(async () => {
    if (!activeAccount?.connected) return;
    await loadFiles(activeAccount.account_key, currentFolderId, searchQuery, driveSection, mimeFilter, null, orderBy);
  }, [activeAccount, currentFolderId, searchQuery, driveSection, mimeFilter, orderBy, loadFiles]);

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
    setFolderStats(null);
    void loadIndex(activeAccount.account_key);
    if (activeAccount.connected) {
      void loadFiles(activeAccount.account_key, currentFolderId, searchQuery, driveSection, mimeFilter, null, orderBy);
    } else {
      setFiles([]);
      setNextPageToken(null);
    }
  }, [activeAccount?.account_key, activeAccount?.connected, currentFolderId, searchQuery, driveSection, mimeFilter, orderBy, loadFiles, loadIndex]);

  const handleConnect = async (
    includeWrite = false,
    options?: { includeGmailScope?: boolean; includeCalendarScope?: boolean; includeCalendarWriteScope?: boolean; includeClassroomScope?: boolean },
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
        setPreviewFile(null);
        setDetailItem(null);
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
      await reloadCurrentFiles();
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

  const handlePreview = (item: GoogleDriveFileItem) => {
    if (item.is_folder) {
      setDriveSection("my_drive");
      setBreadcrumbs((prev) => [...prev, { id: item.id, name: item.name }]);
      return;
    }
    setPreviewFile(item);
    fridayCharacterController.dispatchEvent({
      type: "module.event",
      sourceModule: "drive",
      action: "document_opened",
      label: item.name,
    });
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
        await reloadCurrentFiles();
      } else {
        setBanner({ ok: false, text: res.detail || res.error || "Failed to create folder." });
      }
    } catch (err) {
      if (requiresCredentialPrompt(err)) onAuthRequired();
    } finally {
      setBusy(null);
    }
  };

  const handleUploadFiles = async (fileList: FileList | File[]) => {
    if (!activeAccount) return;
    const items = Array.from(fileList);
    if (!items.length) return;
    setBusy("upload");
    setBanner(null);
    let uploaded = 0;
    const errs: string[] = [];
    try {
      for (const file of items) {
        if (file.size > 25 * 1024 * 1024) {
          errs.push(`${file.name}: exceeds 25 MB limit`);
          continue;
        }
        const res = await nexusApi.uploadGoogleDriveFile(activeAccount.account_key, file, currentFolderId, false);
        if (res.ok) uploaded += 1;
        else errs.push(`${file.name}: ${res.detail || res.error || "failed"}`);
      }
      if (uploaded > 0) await reloadCurrentFiles();
      if (errs.length === 0) {
        setBanner({ ok: true, text: `Uploaded ${uploaded} file${uploaded === 1 ? "" : "s"} to Google Drive.` });
      } else {
        setBanner({ ok: uploaded > 0, text: `Uploaded ${uploaded}/${items.length}. Issues: ${errs.slice(0, 2).join("; ")}` });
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
        await reloadCurrentFiles();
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
        await reloadCurrentFiles();
      } else {
        setBanner({ ok: false, text: res.detail || res.error || "Rename failed." });
      }
    } catch (err) {
      if (requiresCredentialPrompt(err)) onAuthRequired();
    } finally {
      setBusy(null);
    }
  };

  const handleStarItem = async (item: GoogleDriveFileItem) => {
    if (!activeAccount) return;
    setBusy(`star:${item.id}`);
    try {
      const res = await nexusApi.starGoogleDriveFile(activeAccount.account_key, item.id, !item.starred);
      if (res.ok) {
        await reloadCurrentFiles();
      } else {
        setBanner({ ok: false, text: res.detail || res.error || "Star update requires drive.file permission." });
      }
    } catch (err) {
      if (requiresCredentialPrompt(err)) onAuthRequired();
    } finally {
      setBusy(null);
    }
  };

  const handleCopyItem = async (item: GoogleDriveFileItem) => {
    if (!activeAccount || item.is_folder) return;
    setBusy(`copy:${item.id}`);
    try {
      const res = await nexusApi.copyGoogleDriveFile(activeAccount.account_key, item.id, {
        name: `Copy of ${item.name}`,
        parent_id: currentFolderId,
      });
      if (res.ok) {
        setBanner({ ok: true, text: `Created copy of "${item.name}".` });
        await reloadCurrentFiles();
      } else {
        setBanner({ ok: false, text: res.detail || res.error || "Copy failed." });
      }
    } catch (err) {
      if (requiresCredentialPrompt(err)) onAuthRequired();
    } finally {
      setBusy(null);
    }
  };

  const handleTrashItem = async (item: GoogleDriveFileItem) => {
    if (!activeAccount) return;
    if (!window.confirm(`Move "${item.name}" to Google Drive Trash? (Reversible from Google Drive Trash.)`)) return;
    setBusy(`trash:${item.id}`);
    try {
      const res = await nexusApi.trashGoogleDriveFile(activeAccount.account_key, item.id, true);
      if (res.ok) {
        setBanner({ ok: true, text: `Moved "${item.name}" to Google Drive Trash.` });
        if (detailItem?.id === item.id) setDetailItem(null);
        await reloadCurrentFiles();
      } else {
        setBanner({ ok: false, text: res.detail || res.error || "Trash failed." });
      }
    } catch (err) {
      if (requiresCredentialPrompt(err)) onAuthRequired();
    } finally {
      setBusy(null);
    }
  };

  const handleFetchFolderStats = async (folderId: string, recursive = false) => {
    if (!activeAccount) return;
    setStatsLoading(true);
    try {
      const res = await nexusApi.fetchGoogleFolderStats(activeAccount.account_key, folderId, recursive);
      if (res.ok) setFolderStats(res);
    } finally {
      setStatsLoading(false);
    }
  };

  const handleBulkIndex = async () => {
    if (!activeAccount || selectedIds.size === 0) return;
    setBusy("bulk-index");
    try {
      const targets = files.filter((f) => selectedIds.has(f.id) && f.indexable);
      for (const item of targets) {
        await nexusApi.setGoogleIndexSelection({
          account_key: activeAccount.account_key,
          target_id: item.id,
          target_kind: item.is_folder ? "folder" : "file",
          name: item.name,
          include_subfolders: true,
          enabled: true,
        });
      }
      setBanner({ ok: true, text: `Selected ${targets.length} item(s) for Friday knowledge indexing.` });
      setSelectedIds(new Set());
      await loadIndex(activeAccount.account_key);
      await reloadCurrentFiles();
    } finally {
      setBusy(null);
    }
  };

  const handleBulkTrash = async () => {
    if (!activeAccount || selectedIds.size === 0) return;
    const targets = files.filter((f) => selectedIds.has(f.id));
    if (!window.confirm(`Move ${targets.length} selected item(s) to Google Drive Trash?`)) return;
    setBusy("bulk-trash");
    let moved = 0;
    try {
      for (const item of targets) {
        const res = await nexusApi.trashGoogleDriveFile(activeAccount.account_key, item.id, true);
        if (res.ok) moved += 1;
      }
      setBanner({ ok: moved > 0, text: `Moved ${moved}/${targets.length} item(s) to Google Drive Trash.` });
      setSelectedIds(new Set());
      await reloadCurrentFiles();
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
      <div className="mx-auto flex w-full max-w-[1760px] lg:px-8 flex-col gap-4 p-4 sm:p-6">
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
    <div className="mx-auto flex w-full max-w-[1760px] lg:px-8 flex-col gap-5 bg-[var(--bg-base)] p-4 sm:p-6">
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
                  setDriveSection("my_drive");
                  setPreviewFile(null);
                  setDetailItem(null);
                  setSelectedIds(new Set());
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
                {activeAccount.account_key === "personal_drive" && !activeAccount.gmail_access && (
                  <Button variant="ghost" size="sm" disabled={busy === "oauth"}
                    onClick={() => void handleConnect(activeAccount.has_write_scope, { includeGmailScope: true })}>
                    <Mail className="size-3.5" /> Enable Gmail Read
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
                <Button variant="ghost" size="sm" disabled={busy === "monitoring"}
                  aria-pressed={activeAccount.auto_sync_enabled}
                  onClick={async () => {
                    setBusy("monitoring");
                    try {
                      await nexusApi.updateGoogleAccountSettings(activeAccount.account_key, {
                        auto_sync_enabled: !activeAccount.auto_sync_enabled,
                      });
                      await loadAccounts();
                    } catch (err) {
                      if (requiresCredentialPrompt(err)) onAuthRequired();
                      else setBanner({ ok: false, text: err instanceof Error ? err.message : "Could not change monitoring." });
                    } finally {
                      setBusy(null);
                    }
                  }}>
                  <Activity className="size-3.5" />
                  <span>{activeAccount.auto_sync_enabled ? "Pause Workspace Monitoring" : "Enable Workspace Monitoring"}</span>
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

      {/* Sub-Tab 1: Premium Drive Explorer */}
      {activeAccount && subTab === "explorer" && (
        <section
          className={cn(
            "surface-card overflow-hidden transition-colors",
            dragActive && "ring-2 ring-emerald-400/70",
          )}
          onDragOver={(e) => {
            if (!activeAccount.connected || !activeAccount.has_write_scope) return;
            e.preventDefault();
            setDragActive(true);
          }}
          onDragLeave={() => setDragActive(false)}
          onDrop={(e) => {
            e.preventDefault();
            setDragActive(false);
            if (!activeAccount.connected || !activeAccount.has_write_scope) return;
            if (e.dataTransfer?.files?.length) void handleUploadFiles(e.dataTransfer.files);
          }}
        >
          {/* Row 1: Navigation Sections + Primary Actions (Upload / New Doc / New Folder) */}
          <div className="flex flex-wrap items-center justify-between gap-3 border-b border-[var(--border-subtle)] bg-[var(--bg-base)]/40 px-4 py-3">
            <div className="inline-flex flex-wrap items-center gap-1 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-base)] p-0.5" role="group" aria-label="Drive section">
              {(
                [
                  ["my_drive", "My Drive"],
                  ["recent", "Recent"],
                  ["shared", "Shared with me"],
                  ["starred", "Starred"],
                ] as const
              ).map(([secId, label]) => (
                <button
                  key={secId}
                  type="button"
                  disabled={!activeAccount.connected}
                  onClick={() => {
                    setDriveSection(secId);
                    if (secId === "my_drive") setBreadcrumbs([{ id: "root", name: "My Drive" }]);
                  }}
                  className={cn(
                    "min-h-7 rounded-md px-2.5 text-xs font-medium transition-colors disabled:opacity-45",
                    driveSection === secId
                      ? "bg-[var(--surface-3)] text-[var(--text-primary)]"
                      : "text-[var(--text-secondary)] hover:text-[var(--text-primary)]",
                  )}
                >
                  {label}
                </button>
              ))}
            </div>

            <div className="flex flex-wrap items-center gap-2">
              {activeAccount.connected && activeAccount.has_write_scope && (
                <>
                  <input
                    ref={uploadInputRef}
                    type="file"
                    multiple
                    className="hidden"
                    onChange={(e) => {
                      if (e.target.files?.length) void handleUploadFiles(e.target.files);
                      e.target.value = "";
                    }}
                  />
                  <Button
                    type="button"
                    variant="primary"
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
                      className="h-8 w-32 rounded-md border border-[var(--border-subtle)] bg-[var(--bg-base)] px-2 text-xs text-[var(--text-primary)]"
                    />
                    <Button type="submit" variant="secondary" size="sm" disabled={busy === "mkdir"} aria-label="Create folder">
                      <FolderPlus className="size-3.5" />
                    </Button>
                  </form>
                </>
              )}
            </div>
          </div>

          {/* Row 2: Breadcrumbs + Folder Stats + Search / Filter / Sort / Grid-List */}
          <div className="flex flex-wrap items-center justify-between gap-2 border-b border-[var(--border-subtle)] px-4 py-2.5">
            <div className="flex flex-wrap items-center gap-2">
              <nav aria-label="Folder breadcrumbs" className="flex flex-wrap items-center gap-1 text-xs">
                {breadcrumbs.map((bc, idx) => (
                  <React.Fragment key={bc.id}>
                    {idx > 0 && <span className="text-[var(--text-muted)]">/</span>}
                    <button
                      type="button"
                      onClick={() => {
                        setDriveSection("my_drive");
                        setBreadcrumbs((prev) => prev.slice(0, idx + 1));
                      }}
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
              {activeAccount.connected && driveSection === "my_drive" && (
                <button
                  type="button"
                  disabled={statsLoading}
                  onClick={() => void handleFetchFolderStats(currentFolderId, Boolean(folderStats && !folderStats.recursive))}
                  className="inline-flex h-6 items-center gap-1 rounded border border-[var(--border-subtle)] bg-[var(--bg-base)] px-2 font-mono-tabular text-[11px] text-[var(--text-muted)] hover:text-[var(--text-primary)]"
                >
                  {statsLoading
                    ? "Calculating..."
                    : folderStats
                      ? `${folderStats.recursive ? "Total" : "Direct"}: ${folderStats.total_files} files, ${folderStats.total_folders} folders (${fmtBytes(folderStats.total_size_bytes)})`
                      : "Folder stats"}
                </button>
              )}
            </div>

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
                <option value="images">Images</option>
                <option value="media">Video &amp; Audio</option>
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
              <select
                aria-label="Items per page"
                value={filesPageSize}
                disabled={!activeAccount.connected}
                onChange={(e) => {
                  setFilesPageSize(Number(e.target.value));
                  setFilesPage(1);
                }}
                className="h-7 rounded-md border border-[var(--border-subtle)] bg-[var(--bg-base)] px-2 text-xs text-[var(--text-primary)] disabled:opacity-50"
              >
                <option value={12}>12 / page</option>
                <option value={24}>24 / page</option>
                <option value={50}>50 / page</option>
              </select>
              <div className="inline-flex rounded-md border border-[var(--border-subtle)] bg-[var(--bg-base)] p-0.5" role="group" aria-label="View layout">
                <button
                  type="button"
                  aria-label="List view"
                  aria-pressed={viewMode === "list"}
                  onClick={() => setViewMode("list")}
                  className={cn("inline-flex h-6 w-6 items-center justify-center rounded", viewMode === "list" ? "bg-[var(--surface-3)] text-[var(--text-primary)]" : "text-[var(--text-muted)]")}
                >
                  <ListIcon className="size-3.5" />
                </button>
                <button
                  type="button"
                  aria-label="Grid view"
                  aria-pressed={viewMode === "grid"}
                  onClick={() => setViewMode("grid")}
                  className={cn("inline-flex h-6 w-6 items-center justify-center rounded", viewMode === "grid" ? "bg-[var(--surface-3)] text-[var(--text-primary)]" : "text-[var(--text-muted)]")}
                >
                  <LayoutGrid className="size-3.5" />
                </button>
              </div>
            </div>
          </div>

          {/* Contextual Bulk Selection Toolbar */}
          {selectedIds.size > 0 && (
            <div className="flex flex-wrap items-center justify-between gap-2 border-b border-[var(--border-subtle)] bg-emerald-500/10 px-4 py-2 text-xs">
              <span className="font-medium text-emerald-200">{selectedIds.size} item(s) selected</span>
              <div className="flex flex-wrap items-center gap-2">
                <Button variant="secondary" size="sm" disabled={busy === "bulk-index"} onClick={() => void handleBulkIndex()}>
                  <Database className="size-3.5" />
                  <span>Add Selected to Knowledge</span>
                </Button>
                {activeAccount.has_write_scope && (
                  <Button variant="ghost" size="sm" disabled={busy === "bulk-trash"} onClick={() => void handleBulkTrash()}>
                    <Trash2 className="size-3.5 text-rose-300" />
                    <span className="text-rose-200">Move to Trash</span>
                  </Button>
                )}
                <button type="button" onClick={() => setSelectedIds(new Set())} className="text-[11px] text-[var(--text-muted)] hover:text-[var(--text-primary)]">
                  Clear
                </button>
              </div>
            </div>
          )}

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
            <div className="flex flex-col lg:flex-row">
              <div className="min-w-0 flex-1">
                {viewMode === "grid" ? (
                  <div className="grid grid-cols-1 gap-3 p-4 sm:grid-cols-2 md:grid-cols-3 xl:grid-cols-4">
                    {files.slice((filesPage - 1) * filesPageSize, filesPage * filesPageSize).map((item) => {
                      const checked = selectedIds.has(item.id);
                      return (
                        <div
                          key={item.id}
                          className={cn(
                            "flex flex-col justify-between rounded-lg border bg-[var(--bg-base)]/75 p-3 transition-colors hover:border-[var(--border-default)]",
                            checked ? "border-emerald-400/60" : "border-[var(--border-subtle)]",
                          )}
                        >
                          <div>
                            <div className="mb-2 flex items-center justify-between gap-1">
                              <input
                                type="checkbox"
                                checked={checked}
                                aria-label={`Select ${item.name}`}
                                onChange={(e) => {
                                  setSelectedIds((prev) => {
                                    const next = new Set(prev);
                                    if (e.target.checked) next.add(item.id);
                                    else next.delete(item.id);
                                    return next;
                                  });
                                }}
                              />
                              <div className="flex items-center gap-1">
                                {activeAccount.has_write_scope && (
                                  <button
                                    type="button"
                                    onClick={() => void handleStarItem(item)}
                                    aria-label={item.starred ? "Unstar" : "Star"}
                                    className="rounded p-1 text-[var(--text-muted)] hover:text-amber-300"
                                  >
                                    <Star className={cn("size-3.5", item.starred && "fill-amber-300 text-amber-300")} />
                                  </button>
                                )}
                                <button
                                  type="button"
                                  onClick={() => setDetailItem(item)}
                                  aria-label={`Details for ${item.name}`}
                                  className="rounded p-1 text-[var(--text-muted)] hover:text-[var(--text-primary)]"
                                >
                                  <Info className="size-3.5" />
                                </button>
                              </div>
                            </div>

                            <button
                              type="button"
                              onClick={() => handlePreview(item)}
                              className="flex h-24 w-full items-center justify-center overflow-hidden rounded-md border border-[var(--border-subtle)] bg-[var(--surface-1)] transition-colors hover:border-[var(--accent-soft)]/50"
                            >
                              {item.is_folder ? (
                                <Folder className="size-9 text-[var(--accent-soft)]" strokeWidth={1.4} />
                              ) : item.mime_type.startsWith("image/") ? (
                                <img
                                  src={`/api/google/drive/${encodeURIComponent(activeAccount.account_key)}/files/${encodeURIComponent(item.id)}/stream`}
                                  alt={item.name}
                                  loading="lazy"
                                  className="h-full w-full object-cover"
                                />
                              ) : (
                                <FileText className="size-8 text-[var(--text-muted)]" strokeWidth={1.4} />
                              )}
                            </button>

                            <button
                              type="button"
                              onClick={() => handlePreview(item)}
                              title={item.name}
                              className="mt-2.5 block w-full truncate text-left text-xs font-medium text-[var(--text-primary)] hover:text-[var(--accent-soft)]"
                            >
                              {item.name}
                            </button>
                            <div className="mt-0.5 flex flex-wrap items-center gap-1.5 font-mono-tabular text-[11px] text-[var(--text-muted)]">
                              <span>{item.is_folder ? "Folder" : fmtBytes(item.size_bytes)}</span>
                              {item.modified_time && <span>· {item.modified_time.slice(0, 10)}</span>}
                              {item.indexed && <span className="text-emerald-300">· Indexed</span>}
                            </div>
                          </div>

                          <div className="mt-3 flex items-center justify-between gap-1 border-t border-[var(--border-subtle)] pt-2">
                            {!item.is_folder ? (
                              <Button variant="ghost" size="sm" onClick={() => handlePreview(item)}>
                                <Eye className="size-3.5" />
                                <span>Preview</span>
                              </Button>
                            ) : (
                              <Button variant="ghost" size="sm" onClick={() => handlePreview(item)}>
                                <Folder className="size-3.5" />
                                <span>Open</span>
                              </Button>
                            )}
                            <div className="flex items-center gap-1">
                              {!item.is_folder && (
                                <a
                                  href={`/api/google/drive/${encodeURIComponent(activeAccount.account_key)}/files/${encodeURIComponent(item.id)}/download`}
                                  aria-label={`Download ${item.name}`}
                                  className="inline-flex h-7 w-7 items-center justify-center rounded text-[var(--text-secondary)] hover:bg-[var(--surface-2)] hover:text-[var(--text-primary)]"
                                >
                                  <Download className="size-3.5" />
                                </a>
                              )}
                              {item.web_view_link && (
                                <a
                                  href={item.web_view_link}
                                  target="_blank"
                                  rel="noreferrer"
                                  aria-label={`Open ${item.name} in Google Drive`}
                                  className="inline-flex h-7 w-7 items-center justify-center rounded text-[var(--text-secondary)] hover:bg-[var(--surface-2)] hover:text-[var(--text-primary)]"
                                >
                                  <ExternalLink className="size-3.5" />
                                </a>
                              )}
                            </div>
                          </div>
                        </div>
                      );
                    })}
                  </div>
                ) : (
                  <div className="divide-y divide-[var(--border-subtle)]">
                    {files.slice((filesPage - 1) * filesPageSize, filesPage * filesPageSize).map((item) => {
                      const checked = selectedIds.has(item.id);
                      return (
                        <div
                          key={item.id}
                          className={cn(
                            "flex flex-col gap-2 px-4 py-2.5 transition-colors hover:bg-[var(--surface-2)]/35 sm:flex-row sm:items-center sm:justify-between",
                            checked && "bg-emerald-500/8",
                          )}
                        >
                          <div className="flex min-w-0 items-center gap-2.5">
                            <input
                              type="checkbox"
                              checked={checked}
                              aria-label={`Select ${item.name}`}
                              onChange={(e) => {
                                setSelectedIds((prev) => {
                                  const next = new Set(prev);
                                  if (e.target.checked) next.add(item.id);
                                  else next.delete(item.id);
                                  return next;
                                });
                              }}
                            />
                            {item.is_folder ? (
                              <Folder className="size-4 shrink-0 text-[var(--accent-soft)]" strokeWidth={1.5} />
                            ) : (
                              <FileText className="size-4 shrink-0 text-[var(--text-muted)]" strokeWidth={1.5} />
                            )}
                            <div className="min-w-0">
                              <button
                                type="button"
                                onClick={() => handlePreview(item)}
                                title={item.name}
                                className="block max-w-full truncate text-left text-xs font-medium text-[var(--text-primary)] hover:text-[var(--accent-soft)]"
                              >
                                {item.name}
                              </button>
                              <div className="flex flex-wrap items-center gap-x-2 gap-y-0.5 font-mono-tabular text-[11px] text-[var(--text-muted)]">
                                <span>{item.is_folder ? "Folder" : fmtBytes(item.size_bytes)}</span>
                                {item.modified_time && <span>· {item.modified_time.slice(0, 10)}</span>}
                                {item.owner_name && <span className="hidden sm:inline">· {item.owner_name}</span>}
                                {item.shared && <span>· Shared</span>}
                                {item.indexed && <span className="text-emerald-300">· Indexed</span>}
                              </div>
                            </div>
                          </div>

                          <div className="flex shrink-0 flex-wrap items-center gap-1">
                            {activeAccount.has_write_scope && (
                              <button
                                type="button"
                                disabled={busy === `star:${item.id}`}
                                onClick={() => void handleStarItem(item)}
                                aria-label={item.starred ? "Unstar" : "Star"}
                                className="inline-flex h-7 w-7 items-center justify-center rounded text-[var(--text-muted)] hover:bg-[var(--surface-2)] hover:text-amber-300"
                              >
                                <Star className={cn("size-3.5", item.starred && "fill-amber-300 text-amber-300")} />
                              </button>
                            )}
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
                            {!item.is_folder && (
                              <Button variant="ghost" size="sm" onClick={() => handlePreview(item)}>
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
                              <>
                                <Button
                                  variant="ghost"
                                  size="sm"
                                  disabled={busy === `ren:${item.id}`}
                                  onClick={() => void handleRenameItem(item)}
                                >
                                  <Pencil className="size-3" />
                                  <span className="hidden xl:inline">Rename</span>
                                </Button>
                                {!item.is_folder && (
                                  <button
                                    type="button"
                                    disabled={busy === `copy:${item.id}`}
                                    onClick={() => void handleCopyItem(item)}
                                    aria-label={`Copy ${item.name}`}
                                    className="inline-flex h-7 w-7 items-center justify-center rounded text-[var(--text-muted)] hover:bg-[var(--surface-2)] hover:text-[var(--text-primary)]"
                                  >
                                    <Copy className="size-3.5" />
                                  </button>
                                )}
                                <button
                                  type="button"
                                  disabled={busy === `trash:${item.id}`}
                                  onClick={() => void handleTrashItem(item)}
                                  aria-label={`Move ${item.name} to Trash`}
                                  className="inline-flex h-7 w-7 items-center justify-center rounded text-[var(--text-muted)] hover:bg-rose-500/15 hover:text-rose-300"
                                >
                                  <Trash2 className="size-3.5" />
                                </button>
                              </>
                            )}
                            <button
                              type="button"
                              onClick={() => setDetailItem(item)}
                              aria-label={`Details for ${item.name}`}
                              className="inline-flex h-7 w-7 items-center justify-center rounded text-[var(--text-muted)] hover:bg-[var(--surface-2)] hover:text-[var(--text-primary)]"
                            >
                              <Info className="size-3.5" />
                            </button>
                            {item.web_view_link && (
                              <a
                                href={item.web_view_link}
                                target="_blank"
                                rel="noreferrer"
                                className="inline-flex h-7 items-center gap-1 rounded-md px-2 text-xs text-[var(--text-secondary)] hover:bg-[var(--surface-2)] hover:text-[var(--text-primary)]"
                              >
                                <ExternalLink className="size-3" />
                              </a>
                            )}
                          </div>
                        </div>
                      );
                    })}
                  </div>
                )}

                <div className="flex flex-wrap items-center justify-between gap-2 border-t border-[var(--border-subtle)] px-4 py-3">
                  <PaginationControls
                    page={filesPage}
                    pageSize={filesPageSize}
                    totalItems={files.length}
                    onPageChange={setFilesPage}
                    itemLabel="loaded items"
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
                          driveSection,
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

              {/* Optional Selected File / Folder Details Panel */}
              {detailItem && (
                <aside className="w-full shrink-0 border-t border-[var(--border-subtle)] bg-[var(--bg-base)]/60 p-4 text-xs lg:w-72 lg:border-l lg:border-t-0">
                  <div className="flex items-center justify-between gap-2 border-b border-[var(--border-subtle)] pb-2">
                    <span className="truncate font-semibold text-[var(--text-primary)]" title={detailItem.name}>
                      {detailItem.name}
                    </span>
                    <button type="button" onClick={() => setDetailItem(null)} className="text-[11px] text-[var(--text-muted)] hover:text-[var(--text-primary)]">
                      Close
                    </button>
                  </div>
                  <dl className="mt-3 space-y-2 text-[11px]">
                    <div>
                      <dt className="text-[var(--text-muted)]">Type</dt>
                      <dd className="mt-0.5 break-all text-[var(--text-secondary)]">{detailItem.mime_type}</dd>
                    </div>
                    <div>
                      <dt className="text-[var(--text-muted)]">Size</dt>
                      <dd className="mt-0.5 font-mono-tabular text-[var(--text-secondary)]">
                        {detailItem.is_folder ? "Folder (calculate on demand)" : detailItem.size_bytes != null ? fmtBytes(detailItem.size_bytes) : "Native Google Workspace doc"}
                      </dd>
                    </div>
                    <div>
                      <dt className="text-[var(--text-muted)]">Owner</dt>
                      <dd className="mt-0.5 text-[var(--text-secondary)]">{detailItem.owner_name || "—"}</dd>
                    </div>
                    <div>
                      <dt className="text-[var(--text-muted)]">Created / Modified</dt>
                      <dd className="mt-0.5 font-mono-tabular text-[var(--text-secondary)]">
                        {detailItem.created_time?.slice(0, 10) || "—"} / {detailItem.modified_time?.slice(0, 10) || "—"}
                      </dd>
                    </div>
                    <div>
                      <dt className="text-[var(--text-muted)]">Knowledge Index</dt>
                      <dd className="mt-0.5 text-[var(--text-secondary)]">
                        {detailItem.indexed ? "Indexed in Friday RAG" : detailItem.selected_for_index ? "Selected for next sync" : "Not indexed"}
                      </dd>
                    </div>
                  </dl>
                  <div className="mt-4 flex flex-col gap-1.5">
                    {detailItem.is_folder && (
                      <Button variant="secondary" size="sm" disabled={statsLoading} onClick={() => void handleFetchFolderStats(detailItem.id, true)}>
                        <span>{statsLoading ? "Calculating..." : "Calculate Recursive Size"}</span>
                      </Button>
                    )}
                    {onAskFriday && !detailItem.is_folder && (
                      <Button
                        variant="secondary"
                        size="sm"
                        onClick={() =>
                          onAskFriday("Summarize this Drive file and extract its key points.", {
                            kind: "drive_file", source_id: detailItem.id, account_key: activeAccount.account_key, label: detailItem.name,
                          })
                        }
                      >
                        <span>Ask Friday about this file</span>
                      </Button>
                    )}
                    {detailItem.web_view_link && (
                      <a
                        href={detailItem.web_view_link}
                        target="_blank"
                        rel="noreferrer"
                        className="inline-flex h-8 items-center justify-center gap-1.5 rounded-md border border-[var(--border-subtle)] bg-[var(--surface-1)] text-xs text-[var(--text-secondary)] hover:text-[var(--text-primary)]"
                      >
                        <ExternalLink className="size-3.5" />
                        <span>Open in Google Drive</span>
                      </a>
                    )}
                  </div>
                </aside>
              )}
            </div>
          )}

          {/* Floating Universal File Preview Workspace */}
          {previewFile && (
            <React.Suspense fallback={null}>
              <LazyGoogleDrivePreviewModal
                accountKey={activeAccount.account_key}
                accountLabel={activeAccount.label}
                file={previewFile}
                files={files}
                onSelectFile={(next) => setPreviewFile(next)}
                onClose={() => setPreviewFile(null)}
                onToggleIndex={(item) => void handleToggleSelection(item)}
                onAskFriday={onAskFriday}
                onAuthRequired={onAuthRequired}
              />
            </React.Suspense>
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
