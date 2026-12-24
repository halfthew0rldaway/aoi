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
    /// Deterministic category: "text" | "url" | "code" | "files" | "image"
    #[serde(default = "default_text_kind")]
    pub category: String,
    pub text: String,
    #[serde(default)]
    pub file_paths: Vec<String>,
    pub preview: String,
    pub copied_at_sec: u64,
    #[serde(default)]
    pub pinned: bool,
    #[serde(default)]
    pub favorite: bool,
    #[serde(default)]
    pub source_app: String,
    #[serde(default)]
    pub byte_len: usize,
}

#[derive(Debug, Clone)]
pub struct ClipboardPolicy {
    pub private_mode: bool,
    pub max_items: usize,
    pub remember_restart: bool,
    pub retention_days: u32,
    pub skip_sensitive: bool,
    pub excluded_apps: String,
    pub foreground_exe: String,
}

const DEFAULT_EXCLUDED_PASSWORD_MANAGERS: &[&str] = &[
    "keepass",
    "1password",
    "bitwarden",
    "enpass",
    "dashlane",
    "lastpass",
    "protonpass",
    "roboform",
    "keeper",
];

pub fn is_excluded_app(exe_name: &str, user_exclusions: &str) -> bool {
    let exe = exe_name.trim().to_ascii_lowercase();
    if exe.is_empty() {
        return false;
    }
    if DEFAULT_EXCLUDED_PASSWORD_MANAGERS.iter().any(|pm| exe.contains(pm)) {
        return true;
    }
    user_exclusions
        .split(|c| c == ',' || c == '\n' || c == ';')
        .map(|s| s.trim().to_ascii_lowercase())
        .filter(|s| !s.is_empty())
        .any(|pat| exe == pat || exe.contains(&pat))
}

/// Conservative local-only secret detector (never logs matched content).
pub fn is_sensitive_text(text: &str) -> bool {
    let trimmed = text.trim();
    if trimmed.contains("-----BEGIN ") && trimmed.contains("PRIVATE KEY-----") {
        return true;
    }
    let prefixes = ["sk-", "ghp_", "gho_", "github_pat_", "AKIA", "AIza", "xoxb-", "xoxp-", "xoxa-"];
    if prefixes.iter().any(|p| {
        if let Some(pos) = trimmed.find(p) {
            let tail = &trimmed[pos + p.len()..];
            tail.chars().take_while(|c| c.is_ascii_alphanumeric() || *c == '_' || *c == '-').count() >= 16
        } else {
            false
        }
    }) {
        return true;
    }
    let lower = trimmed.to_ascii_lowercase();
    if let Some(pos) = lower.find("bearer ") {
        let tok = trimmed[pos + 7..].split_whitespace().next().unwrap_or("");
        if tok.len() >= 24 {
            return true;
        }
    }
    for key in ["password=", "passwd=", "api_key=", "apikey=", "secret_key=", "access_token="] {
        if let Some(pos) = lower.find(key) {
            let val = trimmed[pos + key.len()..]
                .split(|c: char| c.is_whitespace() || c == '&' || c == ';' || c == '"' || c == '\'')
                .find(|s| !s.is_empty())
                .unwrap_or("");
            if val.len() >= 10 {
                return true;
            }
        }
    }
    false
}

/// Deterministic clipboard category classification (zero LLM calls).
pub fn classify_text_category(text: &str) -> &'static str {
    let trimmed = text.trim();
    if !trimmed.contains('\n')
        && !trimmed.contains(' ')
        && (trimmed.starts_with("http://") || trimmed.starts_with("https://"))
    {
        return "url";
    }
    let line_count = trimmed.lines().count();
    let code_markers = [
        "fn ", "pub fn ", "const ", "let ", "var ", "function ", "import ", "export ",
        "def ", "class ", "return ", "=>", "SELECT ", "FROM ", "WHERE ", "<?php", "#include",
        "use std::", "async fn", "interface ", "struct ",
    ];
    let marker_hits = code_markers.iter().filter(|m| trimmed.contains(*m)).count();
    let has_braces = trimmed.contains('{') && trimmed.contains('}');
    let looks_json = (trimmed.starts_with('{') && trimmed.ends_with('}'))
        || (trimmed.starts_with('[') && trimmed.ends_with(']'));
    if looks_json || marker_hits >= 2 || (has_braces && (line_count >= 2 || trimmed.contains(';'))) {
        return "code";
    }
    "text"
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

    /// Poll Windows clipboard for ANY file type (CF_HDROP) or text (CF_UNICODETEXT),
    /// applying privacy guards, password-manager exclusions, deterministic classification,
    /// and retention pruning. Returns `Some(updated_list)` only when new content is captured.
    pub fn poll_once(&self, policy: &ClipboardPolicy) -> Option<Vec<ClipboardEntry>> {
        if policy.private_mode || is_excluded_app(&policy.foreground_exe, &policy.excluded_apps) {
            return None;
        }
        let candidate = if let Some(paths) = read_clipboard_files() {
            if paths.is_empty() {
                return None;
            }
            let sig = format!("files::{}", paths.join("|"));
            let joined = paths.join("\n");
            let byte_len = joined.len();
            (
                sig,
                ClipboardEntry {
                    id: String::new(),
                    kind: "files".to_string(),
                    category: "files".to_string(),
                    preview: make_files_preview(&paths),
                    text: joined,
                    file_paths: paths,
                    copied_at_sec: now_sec(),
                    pinned: false,
                    favorite: false,
                    source_app: policy.foreground_exe.clone(),
                    byte_len,
                },
            )
        } else if let Some(text) = read_clipboard_text() {
            let trimmed = text.trim();
            if trimmed.is_empty() || text.len() > 64_000 {
                return None;
            }
            if policy.skip_sensitive && is_sensitive_text(&text) {
                return None;
            }
            let sig = format!("text::{}", text);
            let category = classify_text_category(&text).to_string();
            let byte_len = text.len();
            (
                sig,
                ClipboardEntry {
                    id: String::new(),
                    kind: "text".to_string(),
                    category,
                    preview: make_text_preview(&text),
                    text,
                    file_paths: Vec::new(),
                    copied_at_sec: now_sec(),
                    pinned: false,
                    favorite: false,
                    source_app: policy.foreground_exe.clone(),
                    byte_len,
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

        let now = now_sec();
        let mut list = self.entries.lock().unwrap();
        // Preserve pinned/favorite flags if an identical item is re-copied
        let mut was_pinned = false;
        let mut was_fav = false;
        list.retain(|e| {
            if entry_signature(e) == sig {
                was_pinned = e.pinned;
                was_fav = e.favorite;
                false
            } else {
                true
            }
        });
        entry.pinned = was_pinned;
        entry.favorite = was_fav;
        entry.id = format!("cb-{}-{}", entry.copied_at_sec, list.len());
        list.insert(0, entry);

        // Retention pruning (never prune pinned items)
        if policy.retention_days > 0 {
            let cutoff = now.saturating_sub((policy.retention_days as u64) * 86_400);
            list.retain(|e| e.pinned || e.copied_at_sec >= cutoff);
        }

        // Cap enforcement: evict oldest UNPINNED entries first
        let cap = policy.max_items.clamp(5, 100);
        while list.len() > cap {
            if let Some(pos) = list.iter().rposition(|e| !e.pinned) {
                list.remove(pos);
            } else {
                break;
            }
        }
        let snapshot = list.clone();
        drop(list);
        self.persist_if_enabled(policy.remember_restart, &snapshot);
        Some(snapshot)
    }

    pub fn toggle_pin(&self, id: &str, remember_restart: bool) -> Result<Vec<ClipboardEntry>, String> {
        let mut list = self.entries.lock().unwrap();
        let item = list
            .iter_mut()
            .find(|e| e.id == id)
            .ok_or_else(|| "Clipboard entry not found".to_string())?;
        item.pinned = !item.pinned;
        let snapshot = list.clone();
        drop(list);
        self.persist_if_enabled(remember_restart, &snapshot);
        Ok(snapshot)
    }

    pub fn toggle_favorite(&self, id: &str, remember_restart: bool) -> Result<Vec<ClipboardEntry>, String> {
        let mut list = self.entries.lock().unwrap();
        let item = list
            .iter_mut()
            .find(|e| e.id == id)
            .ok_or_else(|| "Clipboard entry not found".to_string())?;
        item.favorite = !item.favorite;
        let snapshot = list.clone();
        drop(list);
        self.persist_if_enabled(remember_restart, &snapshot);
        Ok(snapshot)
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

    pub fn clear(&self, remember_restart: bool, keep_pinned: bool) -> Vec<ClipboardEntry> {
        let mut list = self.entries.lock().unwrap();
        if keep_pinned {
            list.retain(|e| e.pinned);
        } else {
            list.clear();
        }
        let snapshot = list.clone();
        drop(list);
        if snapshot.is_empty() {
            if remember_restart {
                let _ = fs::remove_file(clipboard_cache_path());
            }
        } else {
            self.persist_if_enabled(remember_restart, &snapshot);
        }
        snapshot
    }
}

#[cfg(test)]
mod tests {
    use super::{classify_text_category, is_excluded_app, is_sensitive_text};

    #[test]
    fn classifies_urls_code_and_plain_text_deterministically() {
        assert_eq!(classify_text_category("https://github.com/openai/codex"), "url");
        assert_eq!(classify_text_category("Visit https://example.com today"), "text");
        assert_eq!(classify_text_category("pub fn hello() {\n  println!(\"hi\");\n}"), "code");
        assert_eq!(classify_text_category("{\"ok\": true, \"count\": 3}"), "code");
        assert_eq!(classify_text_category("Remember to buy coffee tomorrow"), "text");
    }

    #[test]
    fn blocks_password_managers_and_obvious_secrets() {
        assert!(is_excluded_app("KeePass.exe", ""));
        assert!(is_excluded_app("Bitwarden.exe", ""));
        assert!(is_excluded_app("customvault.exe", "slack.exe, customvault.exe"));
        assert!(!is_excluded_app("Code.exe", "slack.exe"));

        assert!(is_sensitive_text("sk-1234567890abcdefghijklmnop"));
        assert!(is_sensitive_text("ghp_1234567890abcdefghijklmnop"));
        assert!(is_sensitive_text("Bearer eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.payload"));
        assert!(is_sensitive_text("-----BEGIN RSA PRIVATE KEY-----\nabc"));
        assert!(is_sensitive_text("password=SuperSecretValue123"));
        assert!(!is_sensitive_text("Just a normal sentence about keys and tokens."));
    }
}
