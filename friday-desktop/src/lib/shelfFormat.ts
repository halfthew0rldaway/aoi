export interface ShelfTileMeta {
  badge: string;
  subLabel: string;
  bg: string;
  fg: string;
  isImage: boolean;
  isVideo?: boolean;
  isAudio?: boolean;
  isTextFile?: boolean;
  group: "images" | "docs" | "code" | "urls" | "other";
}

const IMAGE_EXTS = new Set(["png", "jpg", "jpeg", "webp", "gif", "bmp", "svg", "avif"]);
const VIDEO_EXTS = new Set(["mp4", "webm", "mov", "mkv", "avi", "m4v"]);
const AUDIO_EXTS = new Set(["mp3", "wav", "ogg", "m4a", "flac", "aac"]);
const DOC_EXTS = new Set(["pdf", "doc", "docx", "md", "txt", "rtf", "ppt", "pptx", "xls", "xlsx", "csv"]);
const ARCHIVE_EXTS = new Set(["zip", "rar", "7z", "tar", "gz"]);
const DESIGN_EXTS = new Set(["fig", "psd", "ai", "sketch", "xd"]);
const CODE_EXTS = new Set(["ts", "tsx", "js", "jsx", "py", "rs", "json", "yaml", "yml", "toml", "sql", "sh", "css", "html", "go"]);

export function getFileExtension(nameOrPath: string): string {
  const base = nameOrPath.split(/[/\\]/).pop() || "";
  const idx = base.lastIndexOf(".");
  if (idx <= 0 || idx === base.length - 1) return "";
  return base.slice(idx + 1).toLowerCase();
}

export function formatByteSize(bytes?: number): string {
  if (!bytes || !Number.isFinite(bytes) || bytes <= 0) return "";
  if (bytes < 1024) return `${Math.round(bytes)} B`;
  if (bytes < 1024 * 1024) return `${Math.round(bytes / 1024)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}

export function classifyShelfTile(opts: {
  kind: "text" | "files";
  category?: string;
  nameOrPreview: string;
  filePath?: string;
  isFolder?: boolean;
}): ShelfTileMeta {
  if (opts.kind === "files") {
    if (opts.isFolder) {
      return { badge: "DIR", subLabel: "Folder", bg: "#fde68a", fg: "#2d1f04", isImage: false, group: "docs" };
    }
    const ext = getFileExtension(opts.filePath || opts.nameOrPreview);
    if (IMAGE_EXTS.has(ext)) {
      return {
        badge: ext.toUpperCase() || "IMG",
        subLabel: "Image",
        bg: "#1f2937",
        fg: "#e5e7eb",
        isImage: true,
        group: "images",
      };
    }
    if (VIDEO_EXTS.has(ext)) {
      return {
        badge: ext.toUpperCase(),
        subLabel: "Video",
        bg: "#312e81",
        fg: "#e0e7ff",
        isImage: false,
        isVideo: true,
        group: "images",
      };
    }
    if (AUDIO_EXTS.has(ext)) {
      return {
        badge: ext.toUpperCase(),
        subLabel: "Audio",
        bg: "#134e4a",
        fg: "#ccfbf1",
        isImage: false,
        isAudio: true,
        group: "images",
      };
    }
    if (ext === "pdf") {
      return { badge: "PDF", subLabel: "PDF", bg: "#f7b2a3", fg: "#2a1210", isImage: false, group: "docs" };
    }
    if (ext === "md" || ext === "txt") {
      return {
        badge: ext.toUpperCase(),
        subLabel: "Text",
        bg: "#e2e6f0",
        fg: "#181d29",
        isImage: false,
        isTextFile: true,
        group: "docs",
      };
    }
    if (DESIGN_EXTS.has(ext)) {
      return { badge: ext.toUpperCase(), subLabel: "Design", bg: "#d3c6f7", fg: "#1e1635", isImage: false, group: "docs" };
    }
    if (ARCHIVE_EXTS.has(ext)) {
      return { badge: ext.toUpperCase(), subLabel: "Archive", bg: "#dde4ee", fg: "#1b2432", isImage: false, group: "docs" };
    }
    if (CODE_EXTS.has(ext)) {
      return {
        badge: ext.toUpperCase(),
        subLabel: "Code",
        bg: "#bae6fd",
        fg: "#0e2230",
        isImage: false,
        isTextFile: true,
        group: "code",
      };
    }
    if (DOC_EXTS.has(ext)) {
      return { badge: ext.toUpperCase(), subLabel: "Document", bg: "#e6e8ec", fg: "#1a1f29", isImage: false, group: "docs" };
    }
    return {
      badge: (ext || "FILE").slice(0, 4).toUpperCase(),
      subLabel: "File",
      bg: "#262b36",
      fg: "#e5e7eb",
      isImage: false,
      group: "other",
    };
  }
  if (opts.category === "url") {
    return { badge: "URL", subLabel: "Link", bg: "#bfdbfe", fg: "#10213d", isImage: false, group: "urls" };
  }
  if (opts.category === "code") {
    return { badge: "</>", subLabel: "Code", bg: "#cbd5e1", fg: "#121826", isImage: false, isTextFile: true, group: "code" };
  }
  return { badge: "TXT", subLabel: "Snippet", bg: "#252932", fg: "#d1d5db", isImage: false, isTextFile: true, group: "other" };
}
