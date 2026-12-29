//! Strictly allowlisted local Shelf file/media preview and open helpers.
//!
//! Only operates on paths explicitly present in the user's `ClipboardHistory` Shelf,
//! never acting as an arbitrary filesystem reader.

use crate::clipboard::ClipboardHistory;
use serde::Serialize;

#[derive(Debug, Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct LocalFilePreview {
    pub size_bytes: u64,
    pub data_url: Option<String>,
}

#[derive(Debug, Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct ShelfMediaPreview {
    pub ok: bool,
    pub kind: String, // "image" | "video" | "audio" | "text" | "other"
    pub mime_type: String,
    pub size_bytes: u64,
    pub data_url: Option<String>,
    pub text_snippet: Option<String>,
    pub too_large: bool,
    pub error: Option<String>,
}

fn is_path_on_shelf(clipboard: &ClipboardHistory, trimmed: &str) -> bool {
    !trimmed.is_empty()
        && clipboard
            .list()
            .iter()
            .any(|e| e.file_paths.iter().any(|p| p == trimmed))
}

/// Strictly scoped metadata/thumbnail helper: only reads files currently present
/// in the user's local clipboard history (never an arbitrary path reader).
pub fn get_local_file_preview(
    clipboard: &ClipboardHistory,
    path: &str,
) -> Result<Option<LocalFilePreview>, String> {
    let trimmed = path.trim();
    if !is_path_on_shelf(clipboard, trimmed) {
        return Ok(None);
    }
    let p = std::path::Path::new(trimmed);
    let meta = match std::fs::metadata(p) {
        Ok(m) if m.is_file() => m,
        _ => return Ok(None),
    };
    let size_bytes = meta.len();
    let ext = p
        .extension()
        .and_then(|e| e.to_str())
        .unwrap_or("")
        .to_ascii_lowercase();
    let mime = match ext.as_str() {
        "png" => Some("image/png"),
        "jpg" | "jpeg" => Some("image/jpeg"),
        "webp" => Some("image/webp"),
        "gif" => Some("image/gif"),
        "bmp" => Some("image/bmp"),
        "svg" => Some("image/svg+xml"),
        "avif" => Some("image/avif"),
        _ => None,
    };
    let data_url = if let Some(m) = mime {
        if size_bytes <= 6 * 1024 * 1024 {
            use base64::Engine as _;
            std::fs::read(p).ok().map(|bytes| {
                format!(
                    "data:{m};base64,{}",
                    base64::engine::general_purpose::STANDARD.encode(bytes)
                )
            })
        } else {
            None
        }
    } else {
        None
    };
    Ok(Some(LocalFilePreview {
        size_bytes,
        data_url,
    }))
}

/// Strictly scoped on-demand media preview loader for items currently on Shelf.
/// Never reads arbitrary paths outside `clipboard.list()`.
pub fn get_shelf_media_preview(clipboard: &ClipboardHistory, path: &str) -> ShelfMediaPreview {
    let trimmed = path.trim();
    if !is_path_on_shelf(clipboard, trimmed) {
        return ShelfMediaPreview {
            ok: false,
            kind: "other".to_string(),
            mime_type: String::new(),
            size_bytes: 0,
            data_url: None,
            text_snippet: None,
            too_large: false,
            error: Some("Item is not on the Shelf".to_string()),
        };
    }
    let p = std::path::Path::new(trimmed);
    let meta = match std::fs::metadata(p) {
        Ok(m) => m,
        Err(_) => {
            return ShelfMediaPreview {
                ok: false,
                kind: "other".to_string(),
                mime_type: String::new(),
                size_bytes: 0,
                data_url: None,
                text_snippet: None,
                too_large: false,
                error: Some("Original file is missing".to_string()),
            };
        }
    };
    if !meta.is_file() {
        return ShelfMediaPreview {
            ok: true,
            kind: "other".to_string(),
            mime_type: "inode/directory".to_string(),
            size_bytes: 0,
            data_url: None,
            text_snippet: None,
            too_large: false,
            error: None,
        };
    }
    let size_bytes = meta.len();
    let ext = p
        .extension()
        .and_then(|e| e.to_str())
        .unwrap_or("")
        .to_ascii_lowercase();
    let (kind, mime, cap_bytes): (&str, &str, u64) = match ext.as_str() {
        "png" => ("image", "image/png", 12 * 1024 * 1024),
        "jpg" | "jpeg" => ("image", "image/jpeg", 12 * 1024 * 1024),
        "webp" => ("image", "image/webp", 12 * 1024 * 1024),
        "gif" => ("image", "image/gif", 12 * 1024 * 1024),
        "bmp" => ("image", "image/bmp", 12 * 1024 * 1024),
        "svg" => ("image", "image/svg+xml", 4 * 1024 * 1024),
        "avif" => ("image", "image/avif", 12 * 1024 * 1024),
        "mp4" | "m4v" => ("video", "video/mp4", 20 * 1024 * 1024),
        "webm" => ("video", "video/webm", 20 * 1024 * 1024),
        "mov" => ("video", "video/quicktime", 20 * 1024 * 1024),
        "mp3" => ("audio", "audio/mpeg", 20 * 1024 * 1024),
        "wav" => ("audio", "audio/wav", 20 * 1024 * 1024),
        "ogg" => ("audio", "audio/ogg", 20 * 1024 * 1024),
        "m4a" => ("audio", "audio/mp4", 20 * 1024 * 1024),
        "flac" => ("audio", "audio/flac", 20 * 1024 * 1024),
        "aac" => ("audio", "audio/aac", 20 * 1024 * 1024),
        "md" | "txt" | "log" | "json" | "yaml" | "yml" | "toml" | "csv" | "xml"
        | "ts" | "tsx" | "js" | "jsx" | "py" | "rs" | "css" | "html" | "sh" | "sql" | "go" => {
            ("text", "text/plain", 4096)
        }
        _ => ("other", "application/octet-stream", 0),
    };
    if kind == "text" {
        use std::io::Read as _;
        let mut buf = Vec::with_capacity(4096);
        let snippet = std::fs::File::open(p)
            .ok()
            .and_then(|f| f.take(4096).read_to_end(&mut buf).ok())
            .map(|_| String::from_utf8_lossy(&buf).into_owned());
        return ShelfMediaPreview {
            ok: true,
            kind: kind.to_string(),
            mime_type: mime.to_string(),
            size_bytes,
            data_url: None,
            text_snippet: snippet,
            too_large: size_bytes > 4096,
            error: None,
        };
    }
    if matches!(kind, "image" | "video" | "audio") {
        if size_bytes > cap_bytes {
            return ShelfMediaPreview {
                ok: true,
                kind: kind.to_string(),
                mime_type: mime.to_string(),
                size_bytes,
                data_url: None,
                text_snippet: None,
                too_large: true,
                error: None,
            };
        }
        use base64::Engine as _;
        let data_url = std::fs::read(p).ok().map(|bytes| {
            format!(
                "data:{mime};base64,{}",
                base64::engine::general_purpose::STANDARD.encode(bytes)
            )
        });
        return ShelfMediaPreview {
            ok: data_url.is_some(),
            kind: kind.to_string(),
            mime_type: mime.to_string(),
            size_bytes,
            data_url,
            text_snippet: None,
            too_large: false,
            error: None,
        };
    }
    ShelfMediaPreview {
        ok: true,
        kind: "other".to_string(),
        mime_type: mime.to_string(),
        size_bytes,
        data_url: None,
        text_snippet: None,
        too_large: false,
        error: None,
    }
}

/// Strictly allowlisted open-with-default-app helper for Shelf files/folders.
pub fn open_shelf_path(clipboard: &ClipboardHistory, path: &str) -> Result<bool, String> {
    let trimmed = path.trim();
    if !is_path_on_shelf(clipboard, trimmed) {
        return Err("Item is not on the Shelf".to_string());
    }
    if !std::path::Path::new(trimmed).exists() {
        return Err("Original file or folder is missing".to_string());
    }
    #[cfg(target_os = "windows")]
    {
        use std::os::windows::process::CommandExt;
        const CREATE_NO_WINDOW: u32 = 0x0800_0000;
        std::process::Command::new("explorer")
            .arg(trimmed)
            .creation_flags(CREATE_NO_WINDOW)
            .spawn()
            .map_err(|e| format!("Failed to open path: {e}"))?;
        Ok(true)
    }
    #[cfg(not(target_os = "windows"))]
    {
        let _ = trimmed;
        Err("Unsupported platform".to_string())
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn rejects_paths_not_present_on_shelf() {
        let history = ClipboardHistory::new(false);
        assert!(get_local_file_preview(&history, "C:\\Windows\\win.ini")
            .unwrap()
            .is_none());
        let media = get_shelf_media_preview(&history, "C:\\Windows\\win.ini");
        assert!(!media.ok);
        assert!(open_shelf_path(&history, "C:\\Windows\\win.ini").is_err());
    }
}
