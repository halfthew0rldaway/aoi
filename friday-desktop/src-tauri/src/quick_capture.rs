use serde::{Deserialize, Serialize};
use std::fs;
use std::path::PathBuf;
use std::sync::Mutex;
use std::time::{SystemTime, UNIX_EPOCH};

const MAX_CAPTURES: usize = 50;

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq)]
#[serde(rename_all = "camelCase")]
pub struct QuickCaptureItem {
    pub id: String,
    /// "note" | "task" | "reminder" | "idea" | "link" | "snippet"
    pub capture_type: String,
    pub text: String,
    #[serde(default)]
    pub project: String,
    #[serde(default)]
    pub scheduled_at: Option<String>,
    /// "pending" | "synced" | "failed"
    pub sync_status: String,
    #[serde(default)]
    pub remote_id: Option<String>,
    #[serde(default)]
    pub last_error: Option<String>,
    pub created_at_sec: u64,
    pub updated_at_sec: u64,
    #[serde(default)]
    pub attempts: u32,
}

pub struct QuickCaptureStore {
    items: Mutex<Vec<QuickCaptureItem>>,
    path: PathBuf,
}

fn default_queue_path() -> PathBuf {
    #[cfg(windows)]
    let base = std::env::var("APPDATA")
        .map(PathBuf::from)
        .unwrap_or_else(|_| PathBuf::from("."));
    #[cfg(not(windows))]
    let base = std::env::var("HOME")
        .map(|h| PathBuf::from(h).join(".config"))
        .unwrap_or_else(|_| PathBuf::from("."));
    base.join("friday-desktop").join("quick_capture_queue.json")
}

fn now_sec() -> u64 {
    SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map(|d| d.as_secs())
        .unwrap_or(0)
}

fn normalize_type(raw: &str) -> String {
    match raw.trim().to_ascii_lowercase().as_str() {
        "task" | "reminder" | "idea" | "link" | "snippet" => raw.trim().to_ascii_lowercase(),
        _ => "note".to_string(),
    }
}

fn atomic_write(path: &PathBuf, list: &[QuickCaptureItem]) {
    if let Some(parent) = path.parent() {
        let _ = fs::create_dir_all(parent);
    }
    let tmp = path.with_extension("json.tmp");
    if let Ok(json) = serde_json::to_string_pretty(list) {
        if fs::write(&tmp, json).is_ok() {
            let _ = fs::rename(&tmp, path);
        }
    }
}

impl QuickCaptureStore {
    pub fn new() -> Self {
        Self::with_path(default_queue_path())
    }

    pub fn with_path(path: PathBuf) -> Self {
        let items = fs::read_to_string(&path)
            .ok()
            .and_then(|raw| serde_json::from_str::<Vec<QuickCaptureItem>>(&raw).ok())
            .unwrap_or_default();
        Self {
            items: Mutex::new(items),
            path,
        }
    }

    pub fn list(&self) -> Vec<QuickCaptureItem> {
        self.items.lock().unwrap().clone()
    }

    pub fn pending_count(&self) -> usize {
        self.items
            .lock()
            .unwrap()
            .iter()
            .filter(|i| i.sync_status != "synced")
            .count()
    }

    /// Idempotent upsert keyed by client capture ID so offline retries never duplicate entries.
    pub fn upsert(
        &self,
        id: String,
        capture_type: String,
        text: String,
        project: String,
        scheduled_at: Option<String>,
    ) -> Result<QuickCaptureItem, String> {
        let clean_text = text.trim().to_string();
        if clean_text.is_empty() {
            return Err("Capture text cannot be empty".to_string());
        }
        if clean_text.chars().count() > 2000 {
            return Err("Capture text is too long (max 2000 chars)".to_string());
        }
        let clean_id = id.trim().to_string();
        if clean_id.is_empty() {
            return Err("Capture id is required".to_string());
        }
        let ts = now_sec();
        let norm_type = normalize_type(&capture_type);
        let clean_proj = project.trim().chars().take(64).collect::<String>();

        let mut list = self.items.lock().unwrap();
        let saved = if let Some(existing) = list.iter_mut().find(|i| i.id == clean_id) {
            existing.capture_type = norm_type;
            existing.text = clean_text;
            existing.project = clean_proj;
            existing.scheduled_at = scheduled_at;
            existing.updated_at_sec = ts;
            existing.clone()
        } else {
            let item = QuickCaptureItem {
                id: clean_id,
                capture_type: norm_type,
                text: clean_text,
                project: clean_proj,
                scheduled_at,
                sync_status: "pending".to_string(),
                remote_id: None,
                last_error: None,
                created_at_sec: ts,
                updated_at_sec: ts,
                attempts: 0,
            };
            list.insert(0, item.clone());
            // Cap synced items first so unsynced offline entries are never silently dropped
            while list.len() > MAX_CAPTURES {
                if let Some(pos) = list.iter().rposition(|i| i.sync_status == "synced") {
                    list.remove(pos);
                } else {
                    list.pop();
                }
            }
            item
        };
        let snapshot = list.clone();
        drop(list);
        atomic_write(&self.path, &snapshot);
        Ok(saved)
    }

    pub fn update_item(
        &self,
        id: &str,
        capture_type: String,
        text: String,
        project: String,
        scheduled_at: Option<String>,
    ) -> Result<QuickCaptureItem, String> {
        let clean_text = text.trim().to_string();
        if clean_text.is_empty() {
            return Err("Capture text cannot be empty".to_string());
        }
        let mut list = self.items.lock().unwrap();
        let item = list
            .iter_mut()
            .find(|i| i.id == id)
            .ok_or_else(|| "Capture not found".to_string())?;
        item.capture_type = normalize_type(&capture_type);
        item.text = clean_text;
        item.project = project.trim().chars().take(64).collect();
        item.scheduled_at = scheduled_at;
        item.updated_at_sec = now_sec();
        if item.sync_status == "failed" {
            item.sync_status = "pending".to_string();
            item.last_error = None;
        }
        let saved = item.clone();
        let snapshot = list.clone();
        drop(list);
        atomic_write(&self.path, &snapshot);
        Ok(saved)
    }

    pub fn mark_sync(
        &self,
        id: &str,
        ok: bool,
        remote_id: Option<String>,
        error: Option<String>,
    ) -> Result<Vec<QuickCaptureItem>, String> {
        let mut list = self.items.lock().unwrap();
        let item = list
            .iter_mut()
            .find(|i| i.id == id)
            .ok_or_else(|| "Capture not found".to_string())?;
        item.updated_at_sec = now_sec();
        item.attempts = item.attempts.saturating_add(1);
        if ok {
            item.sync_status = "synced".to_string();
            item.remote_id = remote_id;
            item.last_error = None;
        } else {
            item.sync_status = "failed".to_string();
            item.last_error = error.map(|e| e.chars().take(160).collect());
        }
        let snapshot = list.clone();
        drop(list);
        atomic_write(&self.path, &snapshot);
        Ok(snapshot)
    }

    pub fn remove(&self, id: &str) -> Vec<QuickCaptureItem> {
        let mut list = self.items.lock().unwrap();
        list.retain(|i| i.id != id);
        let snapshot = list.clone();
        drop(list);
        atomic_write(&self.path, &snapshot);
        snapshot
    }
}

#[cfg(test)]
mod tests {
    use super::QuickCaptureStore;

    fn temp_store(name: &str) -> QuickCaptureStore {
        let p = std::env::temp_dir().join(format!("friday_qc_test_{}_{}.json", name, std::process::id()));
        let _ = std::fs::remove_file(&p);
        QuickCaptureStore::with_path(p)
    }

    #[test]
    fn upsert_is_idempotent_and_tracks_sync_status() {
        let store = temp_store("idem");
        let a = store
            .upsert("qc-1".into(), "task".into(), "Finish Notch UI".into(), "AOI".into(), None)
            .unwrap();
        let b = store
            .upsert("qc-1".into(), "task".into(), "Finish Notch UI v2".into(), "AOI".into(), None)
            .unwrap();
        assert_eq!(a.id, b.id);
        assert_eq!(store.list().len(), 1);
        assert_eq!(store.pending_count(), 1);

        store.mark_sync("qc-1", false, None, Some("offline".into())).unwrap();
        assert_eq!(store.list()[0].sync_status, "failed");
        assert_eq!(store.list()[0].attempts, 1);
        assert_eq!(store.pending_count(), 1);

        store.mark_sync("qc-1", true, Some("remote-42".into()), None).unwrap();
        assert_eq!(store.list()[0].sync_status, "synced");
        assert_eq!(store.list()[0].remote_id.as_deref(), Some("remote-42"));
        assert_eq!(store.pending_count(), 0);
        let _ = std::fs::remove_file(&store.path);
    }

    #[test]
    fn rejects_empty_text_and_edits_cleanly() {
        let store = temp_store("edit");
        assert!(store.upsert("qc-e".into(), "note".into(), "   ".into(), "".into(), None).is_err());
        store
            .upsert("qc-e".into(), "idea".into(), "Draft".into(), "".into(), None)
            .unwrap();
        store.mark_sync("qc-e", false, None, Some("timeout".into())).unwrap();
        let updated = store
            .update_item("qc-e", "note".into(), "Updated note".into(), "Friday".into(), None)
            .unwrap();
        assert_eq!(updated.capture_type, "note");
        assert_eq!(updated.project, "Friday");
        assert_eq!(updated.sync_status, "pending");
        let after_rm = store.remove("qc-e");
        assert!(after_rm.is_empty());
        let _ = std::fs::remove_file(&store.path);
    }

    #[test]
    fn cap_evicts_synced_before_pending_items() {
        let store = temp_store("cap");
        for i in 0..52 {
            let id = format!("qc-{}", i);
            store
                .upsert(id.clone(), "note".into(), format!("Item {}", i), "".into(), None)
                .unwrap();
            if i < 45 {
                let _ = store.mark_sync(&id, true, None, None);
            }
        }
        assert_eq!(store.list().len(), 50);
        assert_eq!(store.pending_count(), 7);
        let _ = std::fs::remove_file(&store.path);
    }
}
