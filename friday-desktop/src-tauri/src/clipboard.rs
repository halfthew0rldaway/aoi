use serde::{Deserialize, Serialize};
use std::fs;
use std::path::{Path, PathBuf};
use std::sync::Mutex;
use std::time::{SystemTime, UNIX_EPOCH};

use crate::win_native::{
    read_clipboard_files, read_clipboard_text, write_clipboard_files, write_clipboard_text,
};

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct ClipboardEntry {
    pub id: String,
    /// "text" | "files"
    #[serde(default = "default_text_kind")]
    pub kind: String,
    pub text: String,
    #[serde(default)]
    pub file_paths: Vec<String>,
    pub preview: String,
    pub copied_at_sec: u64,
}

fn default_text_kind() -> String {
    "text".to_string()
}

pub struct ClipboardHistory {
    entries: Mutex<Vec<ClipboardEntry>>,
    last_sig: Mutex<String>,
}

fn clipboard_cache_path() -> PathBuf {
    #[cfg(windows)]
    let base = std::env::var("APPDATA")
        .map(PathBuf::from)
        .unwrap_or_else(|_| PathBuf::from("."));
    #[cfg(not(windows))]
    let base = std::env::var("HOME")
        .map(|h| PathBuf::from(h).join(".config"))
        .unwrap_or_else(|_| PathBuf::from("."));

    base.join("friday-desktop").join("clipboard_history.json")
}

fn now_sec() -> u64 {
    SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map(|d| d.as_secs())
        .unwrap_or(0)
}

fn make_text_preview(text: &str) -> String {
    let single: String = text
        .lines()
        .map(|l| l.trim())
        .filter(|l| !l.is_empty())
        .collect::<Vec<_>>()
        .join(" ");
    if single.chars().count() > 120 {
        let mut s: String = single.chars().take(117).collect();
        s.push_str("...");
        s
    } else {
        single
    }
}

fn make_files_preview(paths: &[String]) -> String {
    let first_name = paths
        .first()
        .and_then(|p| Path::new(p).file_name())
        .map(|n| n.to_string_lossy().to_string())
        .unwrap_or_else(|| "File".to_string());
    if paths.len() > 1 {
        format!("{} (+{} more)", first_name, paths.len() - 1)
    } else {
        first_name
    }
}

fn entry_signature(entry: &ClipboardEntry) -> String {
    if entry.kind == "files" {
        format!("files::{}", entry.file_paths.join("|"))
    } else {
        format!("text::{}", entry.text)
    }
}

impl ClipboardHistory {
    pub fn new(remember_restart: bool) -> Self {
        let entries = if remember_restart {
            fs::read_to_string(clipboard_cache_path())
                .ok()
                .and_then(|raw| serde_json::from_str::<Vec<ClipboardEntry>>(&raw).ok())
                .unwrap_or_default()
        } else {
            Vec::new()
        };
        let last = entries.first().map(entry_signature).unwrap_or_default();
        Self {
            entries: Mutex::new(entries),
            last_sig: Mutex::new(last),
        }
    }

    fn persist_if_enabled(&self, remember_restart: bool, list: &[ClipboardEntry]) {
        if !remember_restart {
            return;
        }
        let path = clipboard_cache_path();
        if let Some(parent) = path.parent() {
            let _ = fs::create_dir_all(parent);
        }
        if let Ok(json) = serde_json::to_string_pretty(list) {
            let _ = fs::write(&path, json);
        }
    }

    /// Poll Windows clipboard for ANY file type (CF_HDROP) or text (CF_UNICODETEXT).
    /// Returns `Some(updated_list)` only when new content is captured.
    pub fn poll_once(&self, max_items: usize, remember_restart: bool) -> Option<Vec<ClipboardEntry>> {
        let candidate = if let Some(paths) = read_clipboard_files() {
            if paths.is_empty() {
                return None;
            }
            let sig = format!("files::{}", paths.join("|"));
            (
                sig,
                ClipboardEntry {
                    id: String::new(),
                    kind: "files".to_string(),
                    preview: make_files_preview(&paths),
                    text: paths.join("\n"),
                    file_paths: paths,
                    copied_at_sec: now_sec(),
                },
            )
        } else if let Some(text) = read_clipboard_text() {
            let trimmed = text.trim();
            if trimmed.is_empty() || text.len() > 64_000 {
                return None;
            }
            let sig = format!("text::{}", text);
            (
                sig,
                ClipboardEntry {
                    id: String::new(),
                    kind: "text".to_string(),
                    preview: make_text_preview(&text),
                    text,
                    file_paths: Vec::new(),
                    copied_at_sec: now_sec(),
                },
            )
        } else {
            return None;
        };

        let (sig, mut entry) = candidate;
        {
            let mut last = self.last_sig.lock().unwrap();
            if *last == sig {
                return None;
            }
            *last = sig.clone();
        }

        let mut list = self.entries.lock().unwrap();
        list.retain(|e| entry_signature(e) != sig);
        let next_len = list.len();
        entry.id = format!("cb-{}-{}", entry.copied_at_sec, next_len);
        list.insert(0, entry);

        let cap = max_items.clamp(5, 100);
        if list.len() > cap {
            list.truncate(cap);
        }
        let snapshot = list.clone();
        drop(list);
        self.persist_if_enabled(remember_restart, &snapshot);
        Some(snapshot)
    }

    pub fn list(&self) -> Vec<ClipboardEntry> {
        self.entries.lock().unwrap().clone()
    }

    pub fn copy_item(&self, id: &str, remember_restart: bool) -> Result<Vec<ClipboardEntry>, String> {
        let mut list = self.entries.lock().unwrap();
        let pos = list
            .iter()
            .position(|e| e.id == id)
            .ok_or_else(|| "Clipboard entry not found".to_string())?;
        let mut entry = list.remove(pos);

        if entry.kind == "files" && !entry.file_paths.is_empty() {
            write_clipboard_files(&entry.file_paths)?;
        } else {
            write_clipboard_text(&entry.text)?;
        }

        entry.copied_at_sec = now_sec();
        *self.last_sig.lock().unwrap() = entry_signature(&entry);
        list.insert(0, entry);
        let snapshot = list.clone();
        drop(list);
        self.persist_if_enabled(remember_restart, &snapshot);
        Ok(snapshot)
    }

    pub fn remove_item(&self, id: &str, remember_restart: bool) -> Vec<ClipboardEntry> {
        let mut list = self.entries.lock().unwrap();
        list.retain(|e| e.id != id);
        let snapshot = list.clone();
        drop(list);
        self.persist_if_enabled(remember_restart, &snapshot);
        snapshot
    }

    pub fn clear(&self, remember_restart: bool) -> Vec<ClipboardEntry> {
        let mut list = self.entries.lock().unwrap();
        list.clear();
        drop(list);
        if remember_restart {
            let _ = fs::remove_file(clipboard_cache_path());
        }
        Vec::new()
    }
}
