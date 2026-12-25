//! Persistent Personal Activity Session Manager & Local Structured Store.
//!
//! - Low-overhead: called from the existing 750ms polling loop (no duplicate worker)
//! - Batched writes to `%APPDATA%\friday-desktop\activity\` (atomic JSON + JSONL)
//! - Zero keystrokes, screenshots, clipboard contents, or raw window titles persisted
//! - Single active foreground session invariant (zero overlapping foreground durations)
//! - Idle & minimized windows never count as active usage
//! - Idempotent event/session IDs, crash/restart reconciliation, retention pruning

use crate::app_identity::{AppIdentityMapping, AppIdentityResolver, ResolvedAppIdentity};
use crate::settings::DesktopSettings;
use crate::win_native::{ForegroundActivitySnapshot, ForegroundKind};
use serde::{Deserialize, Serialize};
use std::collections::{HashMap, HashSet, VecDeque};
use std::fs::{self, OpenOptions};
use std::io::Write;
use std::path::{Path, PathBuf};
use std::sync::Mutex;
use std::time::{SystemTime, UNIX_EPOCH};

const MAX_DIRTY_FLUSH_MS: i64 = 15_000;
const DEBOUNCE_MIN_SESSION_MS: i64 = 2_000;
const NON_APP_GRACE_MS: i64 = 4_000;
const MAX_SEEN_EVENT_IDS: usize = 2048;

fn now_epoch_ms() -> i64 {
    SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map(|d| d.as_millis() as i64)
        .unwrap_or(0)
}

/// Converts UTC epoch ms to `YYYY-MM-DD` using a fixed offset in minutes (default WIB +420).
pub fn epoch_ms_to_local_date(epoch_ms: i64, tz_offset_min: i32) -> String {
    let local_sec = (epoch_ms / 1000) + (tz_offset_min as i64) * 60;
    let days = local_sec.div_euclid(86_400);
    // Howard Hinnant civil_from_days algorithm (exact, no chrono dependency!)
    let z = days + 719_468;
    let era = if z >= 0 { z } else { z - 146_096 } / 146_097;
    let doe = (z - era * 146_097) as u64;
    let yoe = (doe - doe / 1460 + doe / 36524 - doe / 146_096) / 365;
    let y = (yoe as i64) + era * 400;
    let doy = doe - (365 * yoe + yoe / 4 - yoe / 100);
    let mp = (5 * doy + 2) / 153;
    let d = doy - (153 * mp + 2) / 5 + 1;
    let m = if mp < 10 { mp + 3 } else { mp - 9 };
    let yr = if m <= 2 { y + 1 } else { y };
    format!("{yr:04}-{m:02}-{d:02}")
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct TrackedApplication {
    pub app_id: String,
    pub display_name: String,
    pub exe_name: String,
    pub exe_path: String,
    pub product_name: String,
    pub publisher: String,
    pub file_version: String,
    pub category: String,
    pub role: String,
    pub identity_source: String,
    pub confidence: String,
    pub first_seen_ms: i64,
    pub last_seen_ms: i64,
    pub launch_count: u64,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct ActivityEvent {
    pub event_id: String,
    pub app_id: String,
    pub display_name: String,
    pub category: String,
    pub event_type: String, // "app_launched" | "foreground_enter" | "foreground_exit" | "idle_start" | "idle_end" | "fullscreen_enter" | "fullscreen_exit" | "mode_transition" | "app_closed_inferred" | "session_reconciled"
    pub ts_ms: i64,
    pub source: String,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct ActivitySession {
    pub session_id: String,
    pub app_id: String,
    pub display_name: String,
    pub exe_name: String,
    pub category: String,
    pub role: String,
    pub confidence: String,
    pub identity_source: String,
    pub start_ts_ms: i64,
    pub end_ts_ms: i64,
    pub active_duration_ms: i64,
    pub idle_duration_ms: i64,
    pub fullscreen: bool,
    pub mode: String,
    pub event_refs: Vec<String>,
    #[serde(default)]
    pub reconciled: bool,
}

#[derive(Debug, Clone, Serialize, Deserialize, Default)]
#[serde(rename_all = "camelCase")]
pub struct AppUsageRow {
    pub app_id: String,
    pub display_name: String,
    pub exe_name: String,
    pub category: String,
    pub active_ms: i64,
    pub session_count: u64,
    pub launch_count: u64,
    pub longest_session_ms: i64,
    pub last_active_ms: i64,
}

#[derive(Debug, Clone, Serialize, Deserialize, Default)]
#[serde(rename_all = "camelCase")]
pub struct DailyActivitySummary {
    pub date: String,
    pub tz_offset_min: i32,
    pub total_active_ms: i64,
    pub total_idle_ms: i64,
    pub gaming_ms: i64,
    pub productivity_ms: i64,
    pub media_ms: i64,
    pub communication_ms: i64,
    pub other_ms: i64,
    pub session_count: u64,
    pub first_activity_ms: Option<i64>,
    pub last_activity_ms: Option<i64>,
    pub longest_session_app: Option<String>,
    pub longest_session_ms: i64,
    pub apps: Vec<AppUsageRow>,
    pub category_ms: HashMap<String, i64>,
    pub insights: Vec<String>,
    pub provenance_session_ids: Vec<String>,
}

#[derive(Debug, Clone, Serialize, Deserialize, Default)]
#[serde(rename_all = "camelCase")]
pub struct ActivitySyncState {
    pub last_synced_ts_ms: i64,
    pub last_sync_attempt_ms: i64,
    pub last_sync_ok: bool,
    pub last_sync_error: Option<String>,
    pub pending_events: usize,
    pub pending_sessions: usize,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct ActivityLiveStatus {
    pub tracking_enabled: bool,
    pub paused: bool,
    pub private_mode: bool,
    pub is_idle: bool,
    pub current_app_id: Option<String>,
    pub current_display_name: String,
    pub current_category: String,
    pub current_role: String,
    pub current_mode: String,
    pub current_session_sec: u64,
    pub today_active_ms: i64,
    pub top_apps: Vec<AppUsageRow>,
    pub sync_state: ActivitySyncState,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct DailyTrendPoint {
    pub date: String,
    pub active_ms: i64,
    pub gaming_ms: i64,
    pub productivity_ms: i64,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct RangeActivitySummary {
    pub anchor_date: String,
    pub range_kind: String, // "day" | "week" | "month"
    pub tz_offset_min: i32,
    pub total_active_ms: i64,
    pub total_idle_ms: i64,
    pub gaming_ms: i64,
    pub productivity_ms: i64,
    pub media_ms: i64,
    pub communication_ms: i64,
    pub other_ms: i64,
    pub session_count: u64,
    pub switch_count: u64,
    pub longest_session_app: Option<String>,
    pub longest_session_ms: i64,
    pub apps: Vec<AppUsageRow>,
    pub category_ms: HashMap<String, i64>,
    pub daily_trend: Vec<DailyTrendPoint>,
    pub facts: Vec<String>,
    pub inferences: Vec<String>,
    pub provenance_session_ids: Vec<String>,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct WorkflowRecord {
    pub workflow_id: String,
    pub name: String,
    #[serde(default)]
    pub project_name: String,
    pub app_ids: Vec<String>,
    pub app_names: Vec<String>,
    pub category_hint: String,
    pub status: String, // "suggested" | "confirmed" | "rejected"
    pub occurrences: u32,
    pub last_seen_ms: i64,
    pub source: String, // "inferred" | "user"
    #[serde(default)]
    pub updated_at_ms: i64,
}

#[derive(Debug, Clone, Serialize, Deserialize, Default)]
#[serde(rename_all = "camelCase")]
pub struct JournalAnnotation {
    pub date: String,
    #[serde(default)]
    pub note: String,
    #[serde(default)]
    pub project_tags: Vec<String>,
    #[serde(default)]
    pub updated_at_ms: i64,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct NotableTransition {
    pub at_ms: i64,
    pub from_app: String,
    pub to_app: String,
    pub to_category: String,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct DailyJournalEntry {
    pub date: String,
    pub summary: DailyActivitySummary,
    pub notable_transitions: Vec<NotableTransition>,
    pub confirmed_projects: Vec<String>,
    pub annotation: JournalAnnotation,
    pub factual_recap: Vec<String>,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct ProactiveSuggestion {
    pub id: String,
    pub kind: String, // "resume_focus" | "confirm_workflow" | "daily_recap"
    pub title: String,
    pub reason: String,
    pub action_label: String,
    #[serde(default)]
    pub target_id: String,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct LauncherAppSignal {
    pub app_id: String,
    pub display_name: String,
    pub exe_name: String,
    pub exe_path: String,
    pub category: String,
    pub active_ms: i64,
    pub recent_active_ms_7d: i64,
    pub session_blocks: u32,
    pub distinct_days: u32,
    pub last_active_ms: i64,
    pub last_seen_ms: i64,
    pub tracker_launch_count: u64,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct LauncherIntelligenceSnapshot {
    pub has_sufficient_history: bool,
    pub total_sessions: u64,
    pub total_active_ms: i64,
    pub current_app_id: Option<String>,
    pub current_category: String,
    pub active_mode: String,
    pub apps: Vec<LauncherAppSignal>,
    pub workflows: Vec<WorkflowRecord>,
    pub computed_at_ms: i64,
    pub compute_ms: f64,
    pub cache_hit: bool,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct ActivitySyncBatch {
    pub device_id: String,
    pub tz_offset_min: i32,
    pub applications: Vec<TrackedApplication>,
    pub mappings: Vec<AppIdentityMapping>,
    pub events: Vec<ActivityEvent>,
    pub sessions: Vec<ActivitySession>,
    #[serde(default)]
    pub workflows: Vec<WorkflowRecord>,
    #[serde(default)]
    pub journal: Vec<JournalAnnotation>,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
struct ActiveSessionState {
    session_id: String,
    app_id: String,
    display_name: String,
    exe_name: String,
    category: String,
    role: String,
    confidence: String,
    identity_source: String,
    start_ts_ms: i64,
    last_tick_ms: i64,
    active_ms: i64,
    idle_ms: i64,
    fullscreen: bool,
    mode: String,
    event_refs: Vec<String>,
}

fn default_activity_dir() -> PathBuf {
    #[cfg(windows)]
    let base = std::env::var("APPDATA")
        .map(PathBuf::from)
        .unwrap_or_else(|_| PathBuf::from("."));
    #[cfg(not(windows))]
    let base = std::env::var("HOME")
        .map(|h| PathBuf::from(h).join(".config"))
        .unwrap_or_else(|_| PathBuf::from("."));
    base.join("friday-desktop").join("activity")
}

fn atomic_write_json<T: Serialize>(path: &Path, value: &T) -> Result<(), String> {
    if let Some(parent) = path.parent() {
        fs::create_dir_all(parent).map_err(|e| e.to_string())?;
    }
    let tmp = path.with_extension("json.tmp");
    let data = serde_json::to_vec_pretty(value).map_err(|e| e.to_string())?;
    fs::write(&tmp, data).map_err(|e| e.to_string())?;
    if path.exists() {
        let _ = fs::remove_file(path);
    }
    fs::rename(&tmp, path).map_err(|e| e.to_string())
}

fn append_jsonl<T: Serialize>(path: &Path, items: &[T]) -> Result<(), String> {
    if items.is_empty() {
        return Ok(());
    }
    if let Some(parent) = path.parent() {
        fs::create_dir_all(parent).map_err(|e| e.to_string())?;
    }
    let mut file = OpenOptions::new()
        .create(true)
        .append(true)
        .open(path)
        .map_err(|e| e.to_string())?;
    for item in items {
        let line = serde_json::to_string(item).map_err(|e| e.to_string())?;
        writeln!(file, "{line}").map_err(|e| e.to_string())?;
    }
    Ok(())
}

fn load_json_or_default<T: for<'de> Deserialize<'de> + Default>(path: &Path) -> T {
    fs::read_to_string(path)
        .ok()
        .and_then(|s| serde_json::from_str(s.trim_start_matches('\u{feff}')).ok())
        .unwrap_or_default()
}

fn read_jsonl<T: for<'de> Deserialize<'de>>(path: &Path) -> Vec<T> {
    let Ok(raw) = fs::read_to_string(path) else {
        return Vec::new();
    };
    raw.lines()
        .filter_map(|line| {
            let trimmed = line.trim();
            if trimmed.is_empty() {
                None
            } else {
                serde_json::from_str::<T>(trimmed).ok()
            }
        })
        .collect()
}

fn is_excluded_app(exe_lower: &str, app_id: &str, excluded_csv: &str, mappings: &[AppIdentityMapping]) -> bool {
    if mappings.iter().any(|m| {
        m.excluded
            && (m.match_key.eq_ignore_ascii_case(exe_lower)
                || m.match_key.eq_ignore_ascii_case(app_id)
                || m.match_key.trim().trim_end_matches(".exe").eq_ignore_ascii_case(exe_lower.trim_end_matches(".exe")))
    }) {
        return true;
    }
    if excluded_csv.trim().is_empty() {
        return false;
    }
    let stem = exe_lower.trim_end_matches(".exe");
    excluded_csv
        .split(|c| c == ',' || c == ';' || c == '\n')
        .map(|s| s.trim().to_lowercase())
        .filter(|s| !s.is_empty())
        .any(|pat| pat == exe_lower || pat == app_id.to_lowercase() || pat.trim_end_matches(".exe") == stem)
}

fn is_productivity_cat(cat: &str) -> bool {
    matches!(cat, "development" | "writing" | "research" | "creative")
}

fn format_dur_human(ms: i64) -> String {
    let mins = ms / 60_000;
    if mins < 1 {
        return format!("{}s", (ms / 1000).max(0));
    }
    if mins >= 60 {
        let h = mins / 60;
        let m = mins % 60;
        if m > 0 {
            format!("{h}h {m}m")
        } else {
            format!("{h}h")
        }
    } else {
        format!("{mins}m")
    }
}

pub fn deoverlap_sessions(sessions: &[ActivitySession]) -> Vec<ActivitySession> {
    let mut ordered = sessions.to_vec();
    ordered.sort_by_key(|s| (s.start_ts_ms, s.end_ts_ms));
    let mut out: Vec<ActivitySession> = Vec::new();
    let mut last_end = 0i64;
    for mut s in ordered {
        if s.end_ts_ms <= s.start_ts_ms || s.active_duration_ms <= 0 {
            continue;
        }
        if s.start_ts_ms < last_end {
            let overlap = last_end - s.start_ts_ms;
            s.start_ts_ms = last_end;
            if s.start_ts_ms >= s.end_ts_ms {
                continue;
            }
            let max_span = s.end_ts_ms - s.start_ts_ms;
            s.active_duration_ms = (s.active_duration_ms - overlap).max(0).min(max_span);
            if s.active_duration_ms <= 0 {
                continue;
            }
        }
        last_end = last_end.max(s.end_ts_ms);
        out.push(s);
    }
    out
}

fn date_days_ago(anchor_date: &str, days_back: i64) -> String {
    let parts: Vec<i64> = anchor_date
        .split('-')
        .filter_map(|p| p.parse::<i64>().ok())
        .collect();
    if parts.len() != 3 {
        return anchor_date.to_string();
    }
    let (y, m, d) = (parts[0], parts[1], parts[2]);
    // Howard Hinnant days_from_civil
    let yr = if m <= 2 { y - 1 } else { y };
    let era = if yr >= 0 { yr } else { yr - 399 } / 400;
    let yoe = (yr - era * 400) as u64;
    let mp = if m > 2 { m - 3 } else { m + 9 } as u64;
    let doy = (153 * mp + 2) / 5 + (d as u64) - 1;
    let doe = yoe * 365 + yoe / 4 - yoe / 100 + doy;
    let days = era * 146_097 + (doe as i64) - 719_468 - days_back;
    epoch_ms_to_local_date(days * 86_400_000, 0)
}

fn infer_workflow_hint(cats: &HashSet<&str>) -> (&'static str, &'static str) {
    if cats.contains("gaming") {
        ("Gaming workflow", "gaming")
    } else if cats.contains("development") {
        ("Development workflow", "development")
    } else if cats.contains("creative") {
        ("Creative workflow", "creative")
    } else if cats.contains("writing") && cats.contains("research") {
        ("Research workflow", "research")
    } else {
        ("Recurring workflow", "general")
    }
}

/// Deterministic rolling-window workflow detector (20-min proximity, >= 2 occurrences).
/// Preserves existing user-confirmed or rejected workflows untouched.
pub fn detect_workflows(
    sessions: &[ActivitySession],
    existing: &[WorkflowRecord],
) -> Vec<WorkflowRecord> {
    const WINDOW_MS: i64 = 20 * 60_000;
    let ordered = deoverlap_sessions(sessions);
    let mut pair_counts: HashMap<(String, String), (u32, i64, String, String, String, String)> = HashMap::new();

    for i in 0..ordered.len() {
        for j in (i + 1)..ordered.len() {
            let a = &ordered[i];
            let b = &ordered[j];
            if b.start_ts_ms - a.end_ts_ms > WINDOW_MS {
                break;
            }
            if a.app_id == b.app_id || a.active_duration_ms < 10_000 || b.active_duration_ms < 10_000 {
                continue;
            }
            let (first, second) = if a.app_id < b.app_id { (a, b) } else { (b, a) };
            let key = (first.app_id.clone(), second.app_id.clone());
            let entry = pair_counts.entry(key).or_insert_with(|| {
                (
                    0,
                    0,
                    first.display_name.clone(),
                    second.display_name.clone(),
                    first.category.clone(),
                    second.category.clone(),
                )
            });
            entry.0 += 1;
            entry.1 = entry.1.max(b.end_ts_ms);
        }
    }

    let mut by_id: HashMap<String, WorkflowRecord> = existing
        .iter()
        .cloned()
        .map(|w| (w.workflow_id.clone(), w))
        .collect();

    for ((id_a, id_b), (count, last_seen, name_a, name_b, cat_a, cat_b)) in pair_counts {
        if count < 2 {
            continue;
        }
        let wid = format!("wf_{}_{}", &id_a[4..id_a.len().min(10)], &id_b[4..id_b.len().min(10)]);
        if let Some(prev) = by_id.get_mut(&wid) {
            // Preserve user decisions (confirmed/rejected/name/project), only refresh occurrences & timestamp
            prev.occurrences = prev.occurrences.max(count);
            prev.last_seen_ms = prev.last_seen_ms.max(last_seen);
            continue;
        }
        let mut cats = HashSet::new();
        cats.insert(cat_a.as_str());
        cats.insert(cat_b.as_str());
        let (label, cat_hint) = infer_workflow_hint(&cats);
        by_id.insert(
            wid.clone(),
            WorkflowRecord {
                workflow_id: wid,
                name: format!("{label} ({name_a} + {name_b})"),
                project_name: String::new(),
                app_ids: vec![id_a, id_b],
                app_names: vec![name_a, name_b],
                category_hint: cat_hint.to_string(),
                status: "suggested".to_string(),
                occurrences: count,
                last_seen_ms: last_seen,
                source: "inferred".to_string(),
                updated_at_ms: last_seen,
            },
        );
    }

    let mut out: Vec<WorkflowRecord> = by_id.into_values().collect();
    out.sort_by(|a, b| b.occurrences.cmp(&a.occurrences).then_with(|| b.last_seen_ms.cmp(&a.last_seen_ms)));
    out
}

pub fn build_range_summary(
    anchor_date: &str,
    range_kind: &str,
    tz_offset_min: i32,
    sessions: &[ActivitySession],
    apps_meta: &HashMap<String, TrackedApplication>,
) -> RangeActivitySummary {
    let days_back = match range_kind {
        "week" => 6,
        "month" => 29,
        _ => 0,
    };
    let start_date = date_days_ago(anchor_date, days_back);
    let mut seen = HashSet::new();
    let in_range: Vec<ActivitySession> = sessions
        .iter()
        .filter(|s| seen.insert(s.session_id.clone()))
        .filter(|s| {
            let d = epoch_ms_to_local_date(s.start_ts_ms, tz_offset_min);
            d.as_str() >= start_date.as_str() && d.as_str() <= anchor_date
        })
        .cloned()
        .collect();
    let clean = deoverlap_sessions(&in_range);
    let mut out = RangeActivitySummary {
        anchor_date: anchor_date.to_string(),
        range_kind: range_kind.to_string(),
        tz_offset_min,
        total_active_ms: 0,
        total_idle_ms: 0,
        gaming_ms: 0,
        productivity_ms: 0,
        media_ms: 0,
        communication_ms: 0,
        other_ms: 0,
        session_count: clean.len() as u64,
        switch_count: clean.len().saturating_sub(1) as u64,
        longest_session_app: None,
        longest_session_ms: 0,
        apps: Vec::new(),
        category_ms: HashMap::new(),
        daily_trend: Vec::new(),
        facts: Vec::new(),
        inferences: Vec::new(),
        provenance_session_ids: Vec::new(),
    };
    let mut by_app: HashMap<String, AppUsageRow> = HashMap::new();
    let mut by_day: HashMap<String, DailyTrendPoint> = HashMap::new();

    for s in &clean {
        let act = s.active_duration_ms.max(0);
        let idl = s.idle_duration_ms.max(0);
        out.total_active_ms += act;
        out.total_idle_ms += idl;
        *out.category_ms.entry(s.category.clone()).or_insert(0) += act;
        let d = epoch_ms_to_local_date(s.start_ts_ms, tz_offset_min);
        let dp = by_day.entry(d.clone()).or_insert_with(|| DailyTrendPoint {
            date: d,
            active_ms: 0,
            gaming_ms: 0,
            productivity_ms: 0,
        });
        dp.active_ms += act;
        match s.category.as_str() {
            "gaming" => {
                out.gaming_ms += act;
                dp.gaming_ms += act;
            }
            c if is_productivity_cat(c) => {
                out.productivity_ms += act;
                dp.productivity_ms += act;
            }
            "media" => out.media_ms += act,
            "communication" => out.communication_ms += act,
            _ => out.other_ms += act,
        }
        if act > out.longest_session_ms {
            out.longest_session_ms = act;
            out.longest_session_app = Some(s.display_name.clone());
        }
        out.provenance_session_ids.push(s.session_id.clone());
        let row = by_app.entry(s.app_id.clone()).or_insert_with(|| AppUsageRow {
            app_id: s.app_id.clone(),
            display_name: s.display_name.clone(),
            exe_name: s.exe_name.clone(),
            category: s.category.clone(),
            launch_count: apps_meta.get(&s.app_id).map(|a| a.launch_count).unwrap_or(0),
            ..Default::default()
        });
        row.active_ms += act;
        row.session_count += 1;
        row.longest_session_ms = row.longest_session_ms.max(act);
        row.last_active_ms = row.last_active_ms.max(s.end_ts_ms);
    }

    let mut apps: Vec<AppUsageRow> = by_app.into_values().collect();
    apps.sort_by(|a, b| b.active_ms.cmp(&a.active_ms));
    out.apps = apps;
    let mut trend: Vec<DailyTrendPoint> = by_day.into_values().collect();
    trend.sort_by(|a, b| a.date.cmp(&b.date));
    out.daily_trend = trend;

    if out.productivity_ms >= 60_000 {
        out.facts.push(format!("Productivity/focus apps: {}.", format_dur_human(out.productivity_ms)));
    }
    if let Some(g) = out.apps.iter().find(|a| a.category == "gaming" && a.active_ms >= 60_000) {
        out.facts.push(format!(
            "{}: {} across {} session{}.",
            g.display_name,
            format_dur_human(g.active_ms),
            g.session_count,
            if g.session_count == 1 { "" } else { "s" }
        ));
    }
    if let Some(ref l) = out.longest_session_app {
        if out.longest_session_ms >= 5 * 60_000 {
            out.facts.push(format!("Longest continuous session: {} ({}).", l, format_dur_human(out.longest_session_ms)));
        }
    }
    let dev_ms = *out.category_ms.get("development").unwrap_or(&0);
    let res_ms = *out.category_ms.get("research").unwrap_or(&0);
    if dev_ms >= 10 * 60_000 && res_ms >= 5 * 60_000 && out.switch_count >= 6 {
        out.inferences.push(format!(
            "Frequent switching observed ({} transitions) between development and research apps.",
            out.switch_count
        ));
    }
    out
}

pub fn build_daily_summary(
    date: &str,
    tz_offset_min: i32,
    sessions: &[ActivitySession],
    apps_meta: &HashMap<String, TrackedApplication>,
) -> DailyActivitySummary {
    let mut summary = DailyActivitySummary {
        date: date.to_string(),
        tz_offset_min,
        ..Default::default()
    };
    let mut by_app: HashMap<String, AppUsageRow> = HashMap::new();
    let mut seen_sessions: HashSet<String> = HashSet::new();

    for s in sessions {
        if !seen_sessions.insert(s.session_id.clone()) {
            continue;
        }
        if epoch_ms_to_local_date(s.start_ts_ms, tz_offset_min) != date {
            continue;
        }
        summary.session_count += 1;
        summary.total_active_ms += s.active_duration_ms.max(0);
        summary.total_idle_ms += s.idle_duration_ms.max(0);
        match s.category.as_str() {
            "gaming" => summary.gaming_ms += s.active_duration_ms.max(0),
            c if is_productivity_cat(c) => summary.productivity_ms += s.active_duration_ms.max(0),
            "media" => summary.media_ms += s.active_duration_ms.max(0),
            "communication" => summary.communication_ms += s.active_duration_ms.max(0),
            _ => summary.other_ms += s.active_duration_ms.max(0),
        }
        *summary.category_ms.entry(s.category.clone()).or_insert(0) += s.active_duration_ms.max(0);
        summary.first_activity_ms = Some(
            summary
                .first_activity_ms
                .map(|prev| prev.min(s.start_ts_ms))
                .unwrap_or(s.start_ts_ms),
        );
        summary.last_activity_ms = Some(
            summary
                .last_activity_ms
                .map(|prev| prev.max(s.end_ts_ms))
                .unwrap_or(s.end_ts_ms),
        );
        if s.active_duration_ms > summary.longest_session_ms {
            summary.longest_session_ms = s.active_duration_ms;
            summary.longest_session_app = Some(s.display_name.clone());
        }
        summary.provenance_session_ids.push(s.session_id.clone());

        let row = by_app.entry(s.app_id.clone()).or_insert_with(|| AppUsageRow {
            app_id: s.app_id.clone(),
            display_name: s.display_name.clone(),
            exe_name: s.exe_name.clone(),
            category: s.category.clone(),
            launch_count: apps_meta.get(&s.app_id).map(|a| a.launch_count).unwrap_or(0),
            ..Default::default()
        });
        row.active_ms += s.active_duration_ms.max(0);
        row.session_count += 1;
        row.longest_session_ms = row.longest_session_ms.max(s.active_duration_ms.max(0));
        row.last_active_ms = row.last_active_ms.max(s.end_ts_ms);
    }

    let mut rows: Vec<AppUsageRow> = by_app.into_values().collect();
    rows.sort_by(|a, b| b.active_ms.cmp(&a.active_ms));
    summary.apps = rows;

    // Measured deterministic facts (no speculative psychology!)
    if summary.gaming_ms >= 60_000 {
        if let Some(top_game) = summary.apps.iter().find(|a| a.category == "gaming") {
            summary.insights.push(format!(
                "You played {} for {} today across {} session{}.",
                top_game.display_name,
                format_dur_human(top_game.active_ms),
                top_game.session_count,
                if top_game.session_count == 1 { "" } else { "s" }
            ));
        }
    }
    if summary.productivity_ms >= 60_000 {
        summary.insights.push(format!(
            "You spent {} in focus/productivity applications.",
            format_dur_human(summary.productivity_ms)
        ));
    }
    if let Some(ref longest) = summary.longest_session_app {
        if summary.longest_session_ms >= 5 * 60_000 {
            summary.insights.push(format!(
                "Your longest continuous session was {} ({}).",
                longest,
                format_dur_human(summary.longest_session_ms)
            ));
        }
    }
    summary
}

struct TrackerInner {
    base_dir: PathBuf,
    tz_offset_min: i32,
    apps: HashMap<String, TrackedApplication>,
    mappings: Vec<AppIdentityMapping>,
    workflows: Vec<WorkflowRecord>,
    journal: HashMap<String, JournalAnnotation>,
    last_reconciled_focus: Option<(String, i64)>,
    active: Option<ActiveSessionState>,
    non_app_since_ms: Option<i64>,
    is_idle: bool,
    seen_event_ids: HashSet<String>,
    seen_event_order: VecDeque<String>,
    pending_events: Vec<ActivityEvent>,
    pending_sessions: Vec<ActivitySession>,
    last_flush_ms: i64,
    sync_state: ActivitySyncState,
    dirty_meta: bool,
    resolver: AppIdentityResolver,
    last_pid_by_app: HashMap<String, u32>,
    launcher_cache: Option<(i64, LauncherIntelligenceSnapshot)>,
}

impl TrackerInner {
    fn open(base_dir: PathBuf, tz_offset_min: i32) -> Self {
        let _ = fs::create_dir_all(&base_dir);
        let apps: HashMap<String, TrackedApplication> =
            load_json_or_default(&base_dir.join("applications.json"));
        let mappings: Vec<AppIdentityMapping> =
            load_json_or_default(&base_dir.join("mappings.json"));
        let workflows: Vec<WorkflowRecord> =
            load_json_or_default(&base_dir.join("workflows.json"));
        let journal: HashMap<String, JournalAnnotation> =
            load_json_or_default(&base_dir.join("journal.json"));
        let sync_state: ActivitySyncState =
            load_json_or_default(&base_dir.join("sync_state.json"));
        let mut inner = Self {
            base_dir,
            tz_offset_min,
            apps,
            mappings,
            workflows,
            journal,
            last_reconciled_focus: None,
            active: None,
            non_app_since_ms: None,
            is_idle: false,
            seen_event_ids: HashSet::new(),
            seen_event_order: VecDeque::new(),
            pending_events: Vec::new(),
            pending_sessions: Vec::new(),
            last_flush_ms: now_epoch_ms(),
            sync_state,
            dirty_meta: false,
            resolver: AppIdentityResolver::new(),
            last_pid_by_app: HashMap::new(),
            launcher_cache: None,
        };

        // Crash / restart reconciliation: close any interrupted active session safely at its last heartbeat.
        let active_path = inner.base_dir.join("active_session.json");
        if let Ok(raw) = fs::read_to_string(&active_path) {
            if let Ok(interrupted) = serde_json::from_str::<ActiveSessionState>(raw.trim_start_matches('\u{feff}')) {
                let end_ms = interrupted.last_tick_ms.max(interrupted.start_ts_ms);
                if interrupted.active_ms >= DEBOUNCE_MIN_SESSION_MS {
                    let ev_id = format!("{}:session_reconciled:{end_ms}", interrupted.app_id);
                    let mut refs = interrupted.event_refs.clone();
                    refs.push(ev_id.clone());
                    inner.push_event(ActivityEvent {
                        event_id: ev_id,
                        app_id: interrupted.app_id.clone(),
                        display_name: interrupted.display_name.clone(),
                        category: interrupted.category.clone(),
                        event_type: "session_reconciled".to_string(),
                        ts_ms: end_ms,
                        source: "restart_recovery".to_string(),
                    });
                    if is_productivity_cat(&interrupted.category) {
                        inner.last_reconciled_focus = Some((interrupted.display_name.clone(), end_ms));
                    }
                    inner.pending_sessions.push(ActivitySession {
                        session_id: interrupted.session_id,
                        app_id: interrupted.app_id,
                        display_name: interrupted.display_name,
                        exe_name: interrupted.exe_name,
                        category: interrupted.category,
                        role: interrupted.role,
                        confidence: interrupted.confidence,
                        identity_source: interrupted.identity_source,
                        start_ts_ms: interrupted.start_ts_ms,
                        end_ts_ms: end_ms,
                        active_duration_ms: interrupted.active_ms,
                        idle_duration_ms: interrupted.idle_ms,
                        fullscreen: interrupted.fullscreen,
                        mode: interrupted.mode,
                        event_refs: refs,
                        reconciled: true,
                    });
                }
                let _ = fs::remove_file(&active_path);
                let _ = inner.flush(end_ms, true);
            }
        }
        inner
    }

    fn push_event(&mut self, ev: ActivityEvent) -> bool {
        if !self.seen_event_ids.insert(ev.event_id.clone()) {
            return false;
        }
        self.seen_event_order.push_back(ev.event_id.clone());
        while self.seen_event_order.len() > MAX_SEEN_EVENT_IDS {
            if let Some(oldest) = self.seen_event_order.pop_front() {
                self.seen_event_ids.remove(&oldest);
            }
        }
        self.pending_events.push(ev);
        true
    }

    fn close_active(&mut self, now_ms: i64, reason: &str) {
        let Some(cur) = self.active.take() else {
            return;
        };
        let end_ms = now_ms.max(cur.last_tick_ms);
        let ev_id = format!("{}:{reason}:{end_ms}", cur.app_id);
        let mut refs = cur.event_refs;
        if self.push_event(ActivityEvent {
            event_id: ev_id.clone(),
            app_id: cur.app_id.clone(),
            display_name: cur.display_name.clone(),
            category: cur.category.clone(),
            event_type: reason.to_string(),
            ts_ms: end_ms,
            source: "desktop_monitor".to_string(),
        }) {
            refs.push(ev_id);
        }

        if cur.active_ms >= DEBOUNCE_MIN_SESSION_MS {
            self.pending_sessions.push(ActivitySession {
                session_id: cur.session_id,
                app_id: cur.app_id,
                display_name: cur.display_name,
                exe_name: cur.exe_name,
                category: cur.category,
                role: cur.role,
                confidence: cur.confidence,
                identity_source: cur.identity_source,
                start_ts_ms: cur.start_ts_ms,
                end_ts_ms: end_ms,
                active_duration_ms: cur.active_ms,
                idle_duration_ms: cur.idle_ms,
                fullscreen: cur.fullscreen,
                mode: cur.mode,
                event_refs: refs,
                reconciled: false,
            });
        }
        let _ = fs::remove_file(self.base_dir.join("active_session.json"));
    }

    fn ingest_tick(
        &mut self,
        snap: &ForegroundActivitySnapshot,
        settings: &DesktopSettings,
        active_mode: &str,
        now_ms: i64,
    ) {
        if !settings.activity_tracking_enabled
            || settings.activity_paused
            || settings.activity_private_mode
        {
            self.close_active(now_ms, "foreground_exit");
            let _ = self.flush(now_ms, false);
            return;
        }

        let idle_threshold = settings.activity_idle_timeout_sec.max(30);
        let currently_idle = snap.idle_sec >= idle_threshold
            || snap.env.kind == ForegroundKind::LockScreen;

        if currently_idle != self.is_idle {
            self.is_idle = currently_idle;
            if let Some(ref cur) = self.active {
                let app_id = cur.app_id.clone();
                let disp = cur.display_name.clone();
                let cat = cur.category.clone();
                let ev_type = if currently_idle { "idle_start" } else { "idle_end" };
                self.push_event(ActivityEvent {
                    event_id: format!("{app_id}:{ev_type}:{now_ms}"),
                    app_id,
                    display_name: disp,
                    category: cat,
                    event_type: ev_type.to_string(),
                    ts_ms: now_ms,
                    source: "os_idle".to_string(),
                });
            }
        }

        // Ignore desktop shell, lock screen, minimized windows, Friday self, and empty exe
        let exe_lower = snap.env.exe_name.trim().to_lowercase();
        let is_non_app = snap.env.is_friday_self
            || snap.minimized
            || exe_lower.is_empty()
            || snap.env.kind == ForegroundKind::Desktop
            || snap.env.kind == ForegroundKind::LockScreen;

        if is_non_app {
            // Only brief Friday-self / Desktop clicks get the 4s grace window.
            // Lock screen, minimized windows, and empty exe transitions close immediately.
            let immediate_exit = snap.env.kind == ForegroundKind::LockScreen || snap.minimized;
            if let Some(ref mut cur) = self.active {
                if !immediate_exit {
                    let since = *self.non_app_since_ms.get_or_insert(now_ms);
                    // Grace window: brief clicks on Friday itself or Desktop keep the active session intact!
                    if now_ms.saturating_sub(since) < NON_APP_GRACE_MS && !currently_idle {
                        cur.last_tick_ms = now_ms;
                        return;
                    }
                }
                let dt = (now_ms - cur.last_tick_ms).clamp(0, 10_000);
                cur.last_tick_ms = now_ms;
                if currently_idle {
                    cur.idle_ms += dt;
                }
            }
            self.non_app_since_ms = None;
            self.close_active(now_ms, "foreground_exit");
            let _ = self.flush(now_ms, false);
            return;
        }
        self.non_app_since_ms = None;

        let identity = self.resolver.resolve(
            &exe_lower,
            &snap.exe_path,
            &snap.env.window_title,
            &self.mappings,
            &settings.activity_custom_rules,
        );

        // Skip excluded apps & background/system helper processes
        if identity.is_helper_process
            || is_excluded_app(&exe_lower, &identity.app_id, &settings.activity_excluded_apps, &self.mappings)
        {
            self.close_active(now_ms, "foreground_exit");
            let _ = self.flush(now_ms, false);
            return;
        }

        let is_fs = matches!(
            snap.env.kind,
            ForegroundKind::BorderlessFullscreen | ForegroundKind::ExclusiveFullscreen
        );

        // Same foreground app continues -> accumulate ONLY active (non-idle) time!
        if let Some(ref mut cur) = self.active {
            if cur.app_id == identity.app_id {
                let dt = (now_ms - cur.last_tick_ms).clamp(0, 10_000);
                cur.last_tick_ms = now_ms;
                if currently_idle {
                    cur.idle_ms += dt;
                } else {
                    cur.active_ms += dt;
                }
                let fs_changed = cur.fullscreen != is_fs;
                let mode_changed = cur.mode != active_mode;
                cur.fullscreen = is_fs;
                cur.mode = active_mode.to_string();
                let app_id = cur.app_id.clone();
                let disp = cur.display_name.clone();
                let cat = cur.category.clone();
                if fs_changed {
                    let et = if is_fs { "fullscreen_enter" } else { "fullscreen_exit" };
                    let eid = format!("{app_id}:{et}:{now_ms}");
                    if self.push_event(ActivityEvent {
                        event_id: eid.clone(),
                        app_id: app_id.clone(),
                        display_name: disp.clone(),
                        category: cat.clone(),
                        event_type: et.to_string(),
                        ts_ms: now_ms,
                        source: "desktop_monitor".to_string(),
                    }) {
                        if let Some(ref mut c2) = self.active {
                            c2.event_refs.push(eid);
                        }
                    }
                }
                if mode_changed {
                    let eid = format!("{app_id}:mode_transition:{now_ms}");
                    self.push_event(ActivityEvent {
                        event_id: eid,
                        app_id,
                        display_name: disp,
                        category: cat,
                        event_type: "mode_transition".to_string(),
                        ts_ms: now_ms,
                        source: active_mode.to_string(),
                    });
                }
                if let Some(app_row) = self.apps.get_mut(&identity.app_id) {
                    app_row.last_seen_ms = now_ms;
                }
                let _ = self.flush(now_ms, false);
                return;
            }
        }

        // Foreground app switched -> close previous session first (single-active-session invariant!)
        self.close_active(now_ms, "foreground_exit");
        self.register_app_identity(&identity, snap.pid, now_ms);
        self.launcher_cache = None;

        let enter_id = format!("{}:foreground_enter:{now_ms}", identity.app_id);
        self.push_event(ActivityEvent {
            event_id: enter_id.clone(),
            app_id: identity.app_id.clone(),
            display_name: identity.display_name.clone(),
            category: identity.category.as_str().to_string(),
            event_type: "foreground_enter".to_string(),
            ts_ms: now_ms,
            source: "desktop_monitor".to_string(),
        });

        let id_slug: String = identity
            .app_id
            .strip_prefix("app_")
            .unwrap_or(&identity.app_id)
            .chars()
            .take(8)
            .collect();
        self.active = Some(ActiveSessionState {
            session_id: format!("sess_{id_slug}_{now_ms}"),
            app_id: identity.app_id,
            display_name: identity.display_name,
            exe_name: identity.exe_name,
            category: identity.category.as_str().to_string(),
            role: identity.role.as_str().to_string(),
            confidence: identity.confidence.as_str().to_string(),
            identity_source: identity.identity_source,
            start_ts_ms: now_ms,
            last_tick_ms: now_ms,
            active_ms: 0,
            idle_ms: 0,
            fullscreen: is_fs,
            mode: active_mode.to_string(),
            event_refs: vec![enter_id],
        });
        let _ = self.flush(now_ms, false);
    }

    fn register_app_identity(&mut self, id: &ResolvedAppIdentity, pid: u32, now_ms: i64) {
        let is_new_entry = !self.apps.contains_key(&id.app_id);
        let prev_pid = self.last_pid_by_app.get(&id.app_id).copied();
        let entry = self
            .apps
            .entry(id.app_id.clone())
            .or_insert_with(|| TrackedApplication {
                app_id: id.app_id.clone(),
                display_name: id.display_name.clone(),
                exe_name: id.exe_name.clone(),
                exe_path: id.exe_path.clone(),
                product_name: id.product_name.clone(),
                publisher: id.publisher.clone(),
                file_version: id.file_version.clone(),
                category: id.category.as_str().to_string(),
                role: id.role.as_str().to_string(),
                identity_source: id.identity_source.clone(),
                confidence: id.confidence.as_str().to_string(),
                first_seen_ms: now_ms,
                last_seen_ms: now_ms,
                launch_count: 0,
            });
        // Do NOT count Alt+Tab window focus switches to an already-running process as a new app launch.
        // Only increment when first seen, when a new process PID starts, or after a >= 20 min absence if PID is 0.
        let is_genuine_launch = is_new_entry
            || (pid != 0 && prev_pid.map(|p| p != pid).unwrap_or(true))
            || (pid == 0 && now_ms.saturating_sub(entry.last_seen_ms) >= 20 * 60_000);
        if pid != 0 {
            self.last_pid_by_app.insert(id.app_id.clone(), pid);
        }
        entry.display_name = id.display_name.clone();
        entry.category = id.category.as_str().to_string();
        entry.role = id.role.as_str().to_string();
        entry.identity_source = id.identity_source.clone();
        entry.confidence = id.confidence.as_str().to_string();
        entry.last_seen_ms = now_ms;
        if is_genuine_launch {
            entry.launch_count += 1;
        }
        self.dirty_meta = true;
    }

    fn flush(&mut self, now_ms: i64, force: bool) -> Result<(), String> {
        let should_flush = force
            || now_ms - self.last_flush_ms >= MAX_DIRTY_FLUSH_MS
            || self.pending_sessions.len() >= 10
            || self.pending_events.len() >= 25;
        if !should_flush {
            return Ok(());
        }
        self.last_flush_ms = now_ms;

        if self.dirty_meta {
            atomic_write_json(&self.base_dir.join("applications.json"), &self.apps)?;
            self.dirty_meta = false;
        }
        if !self.pending_events.is_empty() {
            let mut by_date: HashMap<String, Vec<ActivityEvent>> = HashMap::new();
            for ev in self.pending_events.drain(..) {
                let date = epoch_ms_to_local_date(ev.ts_ms, 0); // UTC file partition!
                by_date.entry(date).or_default().push(ev);
            }
            for (date, items) in by_date {
                append_jsonl(&self.base_dir.join(format!("events-{date}.jsonl")), &items)?;
            }
        }
        if !self.pending_sessions.is_empty() {
            let mut by_date: HashMap<String, Vec<ActivitySession>> = HashMap::new();
            for s in self.pending_sessions.drain(..) {
                let date = epoch_ms_to_local_date(s.start_ts_ms, 0);
                by_date.entry(date).or_default().push(s);
            }
            for (date, items) in by_date {
                append_jsonl(&self.base_dir.join(format!("sessions-{date}.jsonl")), &items)?;
            }
        }
        if let Some(ref cur) = self.active {
            let _ = atomic_write_json(&self.base_dir.join("active_session.json"), cur);
        }
        self.sync_state.pending_events = self.pending_events.len();
        self.sync_state.pending_sessions = self.pending_sessions.len();
        atomic_write_json(&self.base_dir.join("sync_state.json"), &self.sync_state)?;
        Ok(())
    }

    fn load_all_sessions(&self) -> Vec<ActivitySession> {
        let mut out: Vec<ActivitySession> = Vec::new();
        if let Ok(entries) = fs::read_dir(&self.base_dir) {
            for entry in entries.flatten() {
                let name = entry.file_name().to_string_lossy().to_string();
                if name.starts_with("sessions-") && name.ends_with(".jsonl") {
                    out.extend(read_jsonl::<ActivitySession>(&entry.path()));
                }
            }
        }
        out.extend(self.pending_sessions.iter().cloned());
        if let Some(ref cur) = self.active {
            if cur.active_ms >= 1000 {
                out.push(ActivitySession {
                    session_id: cur.session_id.clone(),
                    app_id: cur.app_id.clone(),
                    display_name: cur.display_name.clone(),
                    exe_name: cur.exe_name.clone(),
                    category: cur.category.clone(),
                    role: cur.role.clone(),
                    confidence: cur.confidence.clone(),
                    identity_source: cur.identity_source.clone(),
                    start_ts_ms: cur.start_ts_ms,
                    end_ts_ms: cur.last_tick_ms,
                    active_duration_ms: cur.active_ms,
                    idle_duration_ms: cur.idle_ms,
                    fullscreen: cur.fullscreen,
                    mode: cur.mode.clone(),
                    event_refs: cur.event_refs.clone(),
                    reconciled: false,
                });
            }
        }
        out.sort_by(|a, b| a.start_ts_ms.cmp(&b.start_ts_ms));
        out
    }

    fn load_sessions_for_local_date(&self, local_date: &str) -> Vec<ActivitySession> {
        let mut out: Vec<ActivitySession> = Vec::new();
        let Ok(entries) = fs::read_dir(&self.base_dir) else {
            return out;
        };
        for entry in entries.flatten() {
            let name = entry.file_name().to_string_lossy().to_string();
            if name.starts_with("sessions-") && name.ends_with(".jsonl") {
                for s in read_jsonl::<ActivitySession>(&entry.path()) {
                    if epoch_ms_to_local_date(s.start_ts_ms, self.tz_offset_min) == local_date {
                        out.push(s);
                    }
                }
            }
        }
        for s in &self.pending_sessions {
            if epoch_ms_to_local_date(s.start_ts_ms, self.tz_offset_min) == local_date {
                out.push(s.clone());
            }
        }
        // Include live in-flight active session as a snapshot (read-only!)
        if let Some(ref cur) = self.active {
            if cur.active_ms >= 1000
                && epoch_ms_to_local_date(cur.start_ts_ms, self.tz_offset_min) == local_date
            {
                out.push(ActivitySession {
                    session_id: cur.session_id.clone(),
                    app_id: cur.app_id.clone(),
                    display_name: cur.display_name.clone(),
                    exe_name: cur.exe_name.clone(),
                    category: cur.category.clone(),
                    role: cur.role.clone(),
                    confidence: cur.confidence.clone(),
                    identity_source: cur.identity_source.clone(),
                    start_ts_ms: cur.start_ts_ms,
                    end_ts_ms: cur.last_tick_ms,
                    active_duration_ms: cur.active_ms,
                    idle_duration_ms: cur.idle_ms,
                    fullscreen: cur.fullscreen,
                    mode: cur.mode.clone(),
                    event_refs: cur.event_refs.clone(),
                    reconciled: false,
                });
            }
        }
        out.sort_by(|a, b| a.start_ts_ms.cmp(&b.start_ts_ms));
        out
    }

    fn prune_older_than_days(&self, retention_days: u32, now_ms: i64) {
        if retention_days == 0 {
            return;
        }
        let cutoff_date = epoch_ms_to_local_date(now_ms - (retention_days as i64) * 86_400_000, 0);
        let Ok(entries) = fs::read_dir(&self.base_dir) else {
            return;
        };
        for entry in entries.flatten() {
            let name = entry.file_name().to_string_lossy().to_string();
            let date_part = name
                .strip_prefix("events-")
                .or_else(|| name.strip_prefix("sessions-"))
                .and_then(|s| s.strip_suffix(".jsonl"));
            if let Some(d) = date_part {
                if d < cutoff_date.as_str() {
                    let _ = fs::remove_file(entry.path());
                }
            }
        }
    }
}

pub struct ActivityTracker {
    inner: Mutex<TrackerInner>,
}

impl ActivityTracker {
    pub fn new() -> Self {
        Self::with_dir(default_activity_dir(), 420) // Default Asia/Jakarta (+07:00)
    }

    pub fn with_dir(dir: PathBuf, tz_offset_min: i32) -> Self {
        Self {
            inner: Mutex::new(TrackerInner::open(dir, tz_offset_min)),
        }
    }

    pub fn tick(&self, snap: &ForegroundActivitySnapshot, settings: &DesktopSettings, active_mode: &str) {
        let mut guard = self.inner.lock().unwrap();
        guard.ingest_tick(snap, settings, active_mode, now_epoch_ms());
    }

    pub fn get_live_status(&self, settings: &DesktopSettings) -> ActivityLiveStatus {
        let guard = self.inner.lock().unwrap();
        let today = epoch_ms_to_local_date(now_epoch_ms(), guard.tz_offset_min);
        let sessions = guard.load_sessions_for_local_date(&today);
        let summary = build_daily_summary(&today, guard.tz_offset_min, &sessions, &guard.apps);
        let (cur_id, cur_name, cur_cat, cur_role, cur_mode, cur_sec) = match &guard.active {
            Some(c) => (
                Some(c.app_id.clone()),
                c.display_name.clone(),
                c.category.clone(),
                c.role.clone(),
                c.mode.clone(),
                (c.active_ms.max(0) / 1000) as u64,
            ),
            None => (None, String::new(), "unknown".to_string(), "application".to_string(), "idle".to_string(), 0),
        };
        ActivityLiveStatus {
            tracking_enabled: settings.activity_tracking_enabled,
            paused: settings.activity_paused,
            private_mode: settings.activity_private_mode,
            is_idle: guard.is_idle,
            current_app_id: cur_id,
            current_display_name: cur_name,
            current_category: cur_cat,
            current_role: cur_role,
            current_mode: cur_mode,
            current_session_sec: cur_sec,
            today_active_ms: summary.total_active_ms,
            top_apps: summary.apps.into_iter().take(5).collect(),
            sync_state: guard.sync_state.clone(),
        }
    }

    pub fn get_daily_summary(&self, date: Option<String>) -> DailyActivitySummary {
        let guard = self.inner.lock().unwrap();
        let target_date = date
            .filter(|d| !d.trim().is_empty())
            .unwrap_or_else(|| epoch_ms_to_local_date(now_epoch_ms(), guard.tz_offset_min));
        let sessions = deoverlap_sessions(&guard.load_sessions_for_local_date(&target_date));
        build_daily_summary(&target_date, guard.tz_offset_min, &sessions, &guard.apps)
    }

    pub fn get_range_summary(&self, anchor_date: Option<String>, range_kind: &str) -> RangeActivitySummary {
        let guard = self.inner.lock().unwrap();
        let anchor = anchor_date
            .filter(|d| !d.trim().is_empty())
            .unwrap_or_else(|| epoch_ms_to_local_date(now_epoch_ms(), guard.tz_offset_min));
        let sessions = guard.load_all_sessions();
        build_range_summary(&anchor, range_kind, guard.tz_offset_min, &sessions, &guard.apps)
    }

    pub fn get_app_exe_path(&self, app_id: &str) -> Option<String> {
        let guard = self.inner.lock().unwrap();
        guard.apps.get(app_id).map(|a| a.exe_path.clone()).filter(|p| !p.trim().is_empty())
    }

    pub fn list_workflows(&self) -> Vec<WorkflowRecord> {
        let mut guard = self.inner.lock().unwrap();
        let sessions = guard.load_all_sessions();
        let updated = detect_workflows(&sessions, &guard.workflows);
        if updated.len() != guard.workflows.len() {
            guard.workflows = updated.clone();
            let _ = atomic_write_json(&guard.base_dir.join("workflows.json"), &guard.workflows);
        } else {
            guard.workflows = updated.clone();
        }
        updated
    }

    pub fn update_workflow(
        &self,
        workflow_id: &str,
        status: &str,
        name: Option<String>,
        project_name: Option<String>,
    ) -> Result<Vec<WorkflowRecord>, String> {
        let mut guard = self.inner.lock().unwrap();
        let norm_status = match status.trim().to_lowercase().as_str() {
            "confirmed" => "confirmed",
            "rejected" => "rejected",
            _ => "suggested",
        };
        let mut found = false;
        for w in &mut guard.workflows {
            if w.workflow_id == workflow_id {
                w.status = norm_status.to_string();
                if let Some(ref n) = name {
                    if !n.trim().is_empty() {
                        w.name = n.trim().to_string();
                    }
                }
                if let Some(ref p) = project_name {
                    w.project_name = p.trim().to_string();
                }
                w.source = "user".to_string();
                w.updated_at_ms = now_epoch_ms();
                found = true;
                break;
            }
        }
        if !found {
            return Err(format!("Workflow '{workflow_id}' not found"));
        }
        atomic_write_json(&guard.base_dir.join("workflows.json"), &guard.workflows)?;
        guard.launcher_cache = None;
        Ok(guard.workflows.clone())
    }

    /// Cached, privacy-preserving launcher intelligence derived strictly from recorded activity sessions
    /// and evidence-backed workflow co-occurrences (15s TTL; invalidated immediately on updates).
    pub fn get_launcher_intelligence(&self) -> LauncherIntelligenceSnapshot {
        self.get_launcher_intelligence_at(now_epoch_ms())
    }

    pub fn get_launcher_intelligence_at(&self, now_ms: i64) -> LauncherIntelligenceSnapshot {
        const CACHE_TTL_MS: i64 = 15_000;
        const SEVEN_DAYS_MS: i64 = 7 * 86_400_000;
        const BLOCK_MERGE_GAP_MS: i64 = 5 * 60_000;
        const MIN_MEANINGFUL_MS: i64 = 15_000;

        let mut guard = self.inner.lock().unwrap();
        if let Some((cached_at, ref snap)) = guard.launcher_cache {
            if now_ms >= cached_at && now_ms.saturating_sub(cached_at) < CACHE_TTL_MS {
                let mut hit = snap.clone();
                hit.cache_hit = true;
                return hit;
            }
        }

        let t0 = std::time::Instant::now();
        let all_sessions = deoverlap_sessions(&guard.load_all_sessions());
        let cutoff_7d = now_ms.saturating_sub(SEVEN_DAYS_MS);

        struct AppAcc {
            display_name: String,
            exe_name: String,
            exe_path: String,
            category: String,
            active_ms: i64,
            recent_active_ms_7d: i64,
            session_blocks: u32,
            last_block_end_ms: i64,
            days: HashSet<String>,
            last_active_ms: i64,
            last_seen_ms: i64,
            tracker_launch_count: u64,
        }

        let mut by_app: HashMap<String, AppAcc> = HashMap::new();
        for (aid, meta) in &guard.apps {
            by_app.insert(
                aid.clone(),
                AppAcc {
                    display_name: meta.display_name.clone(),
                    exe_name: meta.exe_name.clone(),
                    exe_path: meta.exe_path.clone(),
                    category: meta.category.clone(),
                    active_ms: 0,
                    recent_active_ms_7d: 0,
                    session_blocks: 0,
                    last_block_end_ms: 0,
                    days: HashSet::new(),
                    last_active_ms: 0,
                    last_seen_ms: meta.last_seen_ms,
                    tracker_launch_count: meta.launch_count,
                },
            );
        }

        let mut total_sessions: u64 = 0;
        let mut total_active_ms: i64 = 0;
        for s in &all_sessions {
            let act = s.active_duration_ms.max(0);
            if act == 0 {
                continue;
            }
            total_sessions += 1;
            total_active_ms += act;

            let acc = by_app.entry(s.app_id.clone()).or_insert_with(|| AppAcc {
                display_name: s.display_name.clone(),
                exe_name: s.exe_name.clone(),
                exe_path: String::new(),
                category: s.category.clone(),
                active_ms: 0,
                recent_active_ms_7d: 0,
                session_blocks: 0,
                last_block_end_ms: 0,
                days: HashSet::new(),
                last_active_ms: 0,
                last_seen_ms: s.end_ts_ms,
                tracker_launch_count: 0,
            });
            acc.active_ms += act;
            if s.end_ts_ms >= cutoff_7d {
                acc.recent_active_ms_7d += act;
            }
            acc.last_active_ms = acc.last_active_ms.max(s.end_ts_ms);
            acc.last_seen_ms = acc.last_seen_ms.max(s.end_ts_ms);
            if act >= MIN_MEANINGFUL_MS {
                let day = epoch_ms_to_local_date(s.start_ts_ms, guard.tz_offset_min);
                acc.days.insert(day);
                // Collapse rapid Alt+Tab switches within 5 min into one logical usage block
                if acc.last_block_end_ms == 0 || s.start_ts_ms.saturating_sub(acc.last_block_end_ms) >= BLOCK_MERGE_GAP_MS {
                    acc.session_blocks += 1;
                }
                acc.last_block_end_ms = acc.last_block_end_ms.max(s.end_ts_ms);
            }
        }

        let mut apps: Vec<LauncherAppSignal> = by_app
            .into_iter()
            .filter(|(_, a)| a.active_ms > 0 || a.tracker_launch_count > 0)
            .map(|(app_id, a)| LauncherAppSignal {
                app_id,
                display_name: a.display_name,
                exe_name: a.exe_name,
                exe_path: a.exe_path,
                category: a.category,
                active_ms: a.active_ms,
                recent_active_ms_7d: a.recent_active_ms_7d,
                session_blocks: a.session_blocks,
                distinct_days: a.days.len() as u32,
                last_active_ms: a.last_active_ms,
                last_seen_ms: a.last_seen_ms,
                tracker_launch_count: a.tracker_launch_count,
            })
            .collect();
        apps.sort_by(|a, b| {
            b.recent_active_ms_7d
                .cmp(&a.recent_active_ms_7d)
                .then_with(|| b.active_ms.cmp(&a.active_ms))
                .then_with(|| b.last_active_ms.cmp(&a.last_active_ms))
        });

        // Refresh workflows from recorded sessions without overriding user dismissals/confirmations
        let detected = detect_workflows(&all_sessions, &guard.workflows);
        if detected.len() != guard.workflows.len() {
            guard.workflows = detected.clone();
            let _ = atomic_write_json(&guard.base_dir.join("workflows.json"), &guard.workflows);
        } else {
            guard.workflows = detected;
        }

        // Only expose evidence-backed, non-dismissed workflows (confirmed or >= 4 real occurrences)
        let mut workflows: Vec<WorkflowRecord> = guard
            .workflows
            .iter()
            .filter(|w| {
                w.status != "rejected"
                    && w.app_names.len() == 2
                    && (w.status == "confirmed" || w.occurrences >= 4)
            })
            .cloned()
            .collect();
        workflows.sort_by(|a, b| {
            let a_conf = u8::from(a.status == "confirmed");
            let b_conf = u8::from(b.status == "confirmed");
            b_conf
                .cmp(&a_conf)
                .then_with(|| b.occurrences.cmp(&a.occurrences))
                .then_with(|| b.last_seen_ms.cmp(&a.last_seen_ms))
        });
        workflows.truncate(6);

        let (current_app_id, current_category, active_mode) = match &guard.active {
            Some(c) => (
                Some(c.app_id.clone()),
                c.category.clone(),
                c.mode.clone(),
            ),
            None => (None, "unknown".to_string(), "idle".to_string()),
        };

        let snap = LauncherIntelligenceSnapshot {
            has_sufficient_history: total_sessions >= 5 && total_active_ms >= 5 * 60_000,
            total_sessions,
            total_active_ms,
            current_app_id,
            current_category,
            active_mode,
            apps,
            workflows,
            computed_at_ms: now_ms,
            compute_ms: (t0.elapsed().as_secs_f64() * 1000.0 * 100.0).round() / 100.0,
            cache_hit: false,
        };
        guard.launcher_cache = Some((now_ms, snap.clone()));
        snap
    }

    pub fn get_journal_entry(&self, date: Option<String>) -> DailyJournalEntry {
        let guard = self.inner.lock().unwrap();
        let target_date = date
            .filter(|d| !d.trim().is_empty())
            .unwrap_or_else(|| epoch_ms_to_local_date(now_epoch_ms(), guard.tz_offset_min));
        let sessions = deoverlap_sessions(&guard.load_sessions_for_local_date(&target_date));
        let summary = build_daily_summary(&target_date, guard.tz_offset_min, &sessions, &guard.apps);
        let mut notable_transitions = Vec::new();
        for win in sessions.windows(2) {
            if win[0].app_id != win[1].app_id && win[1].active_duration_ms >= 60_000 {
                notable_transitions.push(NotableTransition {
                    at_ms: win[1].start_ts_ms,
                    from_app: win[0].display_name.clone(),
                    to_app: win[1].display_name.clone(),
                    to_category: win[1].category.clone(),
                });
            }
        }
        notable_transitions.truncate(20);
        let annotation = guard.journal.get(&target_date).cloned().unwrap_or_else(|| JournalAnnotation {
            date: target_date.clone(),
            ..Default::default()
        });
        let day_app_ids: HashSet<&str> = summary.apps.iter().map(|a| a.app_id.as_str()).collect();
        let mut projects: Vec<String> = guard
            .workflows
            .iter()
            .filter(|w| w.status == "confirmed" && !w.project_name.trim().is_empty())
            .filter(|w| w.app_ids.iter().any(|id| day_app_ids.contains(id.as_str())))
            .map(|w| w.project_name.clone())
            .collect();
        for tag in &annotation.project_tags {
            if !tag.trim().is_empty() && !projects.iter().any(|p| p.eq_ignore_ascii_case(tag)) {
                projects.push(tag.trim().to_string());
            }
        }
        let mut factual_recap = summary.insights.clone();
        if summary.session_count > 0 {
            factual_recap.insert(
                0,
                format!(
                    "Tracked {} active ({} idle) across {} sessions.",
                    format_dur_human(summary.total_active_ms),
                    format_dur_human(summary.total_idle_ms),
                    summary.session_count
                ),
            );
        }
        DailyJournalEntry {
            date: target_date,
            summary,
            notable_transitions,
            confirmed_projects: projects,
            annotation,
            factual_recap,
        }
    }

    pub fn save_journal_note(
        &self,
        date: &str,
        note: &str,
        project_tags: Vec<String>,
    ) -> Result<JournalAnnotation, String> {
        let mut guard = self.inner.lock().unwrap();
        let clean_date = date.trim().to_string();
        if clean_date.len() != 10 {
            return Err("Date must be YYYY-MM-DD".to_string());
        }
        let ann = JournalAnnotation {
            date: clean_date.clone(),
            note: note.trim().chars().take(2000).collect(),
            project_tags: project_tags
                .into_iter()
                .map(|t| t.trim().to_string())
                .filter(|t| !t.is_empty())
                .take(12)
                .collect(),
            updated_at_ms: now_epoch_ms(),
        };
        guard.journal.insert(clean_date, ann.clone());
        atomic_write_json(&guard.base_dir.join("journal.json"), &guard.journal)?;
        Ok(ann)
    }

    pub fn get_proactive_suggestion(&self, now_ms_opt: Option<i64>) -> Option<ProactiveSuggestion> {
        let guard = self.inner.lock().unwrap();
        let now_ms = now_ms_opt.unwrap_or_else(now_epoch_ms);
        if let Some((ref app_name, end_ms)) = guard.last_reconciled_focus {
            if now_ms >= end_ms && now_ms - end_ms <= 30 * 60_000 {
                return Some(ProactiveSuggestion {
                    id: format!("resume_focus:{app_name}"),
                    kind: "resume_focus".to_string(),
                    title: format!("Resume focus in {app_name}?"),
                    reason: "A previous focus session ended abruptly when Friday closed.".to_string(),
                    action_label: "Open Activity".to_string(),
                    target_id: app_name.clone(),
                });
            }
        }
        if let Some(wf) = guard
            .workflows
            .iter()
            .find(|w| w.status == "suggested" && w.occurrences >= 3)
        {
            return Some(ProactiveSuggestion {
                id: format!("confirm_workflow:{}", wf.workflow_id),
                kind: "confirm_workflow".to_string(),
                title: format!("Link {} to a project?", wf.name),
                reason: format!("Detected {} times across recent sessions.", wf.occurrences),
                action_label: "Review".to_string(),
                target_id: wf.workflow_id.clone(),
            });
        }
        let local_hour = ((now_ms / 1000) + (guard.tz_offset_min as i64) * 60).rem_euclid(86_400) / 3600;
        if local_hour >= 18 {
            let today = epoch_ms_to_local_date(now_ms, guard.tz_offset_min);
            let sessions = deoverlap_sessions(&guard.load_sessions_for_local_date(&today));
            let active_ms: i64 = sessions.iter().map(|s| s.active_duration_ms.max(0)).sum();
            if active_ms >= 30 * 60_000 {
                return Some(ProactiveSuggestion {
                    id: format!("daily_recap:{today}"),
                    kind: "daily_recap".to_string(),
                    title: "Daily recap ready".to_string(),
                    reason: format!("{} active tracked today across {} sessions.", format_dur_human(active_ms), sessions.len()),
                    action_label: "View Journal".to_string(),
                    target_id: today,
                });
            }
        }
        None
    }

    pub fn get_timeline(&self, date: Option<String>) -> Vec<ActivitySession> {
        let guard = self.inner.lock().unwrap();
        let target_date = date
            .filter(|d| !d.trim().is_empty())
            .unwrap_or_else(|| epoch_ms_to_local_date(now_epoch_ms(), guard.tz_offset_min));
        guard.load_sessions_for_local_date(&target_date)
    }

    pub fn list_mappings(&self) -> Vec<AppIdentityMapping> {
        self.inner.lock().unwrap().mappings.clone()
    }

    pub fn resolve_display_name(
        &self,
        exe_name: &str,
        exe_path: &str,
        window_title: &str,
        custom_rules_csv: &str,
    ) -> Option<String> {
        let exe_lower = exe_name.trim().to_lowercase();
        if exe_lower.is_empty() {
            return None;
        }
        let guard = self.inner.lock().unwrap();
        let id = guard
            .resolver
            .resolve(&exe_lower, exe_path, window_title, &guard.mappings, custom_rules_csv);
        let clean = crate::workspace_monitor::sanitize_user_facing_name(&id.display_name);
        if clean.is_empty() {
            None
        } else {
            Some(clean)
        }
    }

    pub fn upsert_mapping(&self, mut mapping: AppIdentityMapping) -> Result<Vec<AppIdentityMapping>, String> {
        let mut guard = self.inner.lock().unwrap();
        mapping.match_key = mapping.match_key.trim().to_string();
        mapping.display_name = mapping.display_name.trim().to_string();
        mapping.updated_at_ms = now_epoch_ms();
        if mapping.match_key.is_empty() || mapping.display_name.is_empty() {
            return Err("Both matchKey and displayName are required".to_string());
        }
        guard
            .mappings
            .retain(|m| !m.match_key.eq_ignore_ascii_case(&mapping.match_key));
        guard.mappings.push(mapping);
        atomic_write_json(&guard.base_dir.join("mappings.json"), &guard.mappings)?;
        Ok(guard.mappings.clone())
    }

    pub fn clear_history(&self) -> Result<(), String> {
        let mut guard = self.inner.lock().unwrap();
        guard.active = None;
        guard.pending_events.clear();
        guard.pending_sessions.clear();
        guard.apps.clear();
        guard.last_pid_by_app.clear();
        guard.launcher_cache = None;
        guard.seen_event_ids.clear();
        guard.seen_event_order.clear();
        if let Ok(entries) = fs::read_dir(&guard.base_dir) {
            for entry in entries.flatten() {
                let name = entry.file_name().to_string_lossy().to_string();
                if name.starts_with("events-")
                    || name.starts_with("sessions-")
                    || name == "applications.json"
                    || name == "active_session.json"
                {
                    let _ = fs::remove_file(entry.path());
                }
            }
        }
        guard.sync_state.last_synced_ts_ms = 0;
        guard.sync_state.pending_events = 0;
        guard.sync_state.pending_sessions = 0;
        atomic_write_json(&guard.base_dir.join("sync_state.json"), &guard.sync_state)?;
        Ok(())
    }

    pub fn export_json(&self) -> Result<String, String> {
        let mut guard = self.inner.lock().unwrap();
        let _ = guard.flush(now_epoch_ms(), true);
        let today = epoch_ms_to_local_date(now_epoch_ms(), guard.tz_offset_min);
        let mut all_sessions: Vec<ActivitySession> = Vec::new();
        if let Ok(entries) = fs::read_dir(&guard.base_dir) {
            for entry in entries.flatten() {
                let name = entry.file_name().to_string_lossy().to_string();
                if name.starts_with("sessions-") && name.ends_with(".jsonl") {
                    all_sessions.extend(read_jsonl::<ActivitySession>(&entry.path()));
                }
            }
        }
        let payload = serde_json::json!({
            "exportedAtMs": now_epoch_ms(),
            "tzOffsetMin": guard.tz_offset_min,
            "todaySummary": build_daily_summary(&today, guard.tz_offset_min, &all_sessions, &guard.apps),
            "applications": guard.apps.values().collect::<Vec<_>>(),
            "mappings": guard.mappings,
            "sessions": all_sessions,
        });
        serde_json::to_string_pretty(&payload).map_err(|e| e.to_string())
    }

    pub fn build_sync_batch(&self, device_id: &str) -> ActivitySyncBatch {
        let mut guard = self.inner.lock().unwrap();
        let now = now_epoch_ms();
        let _ = guard.flush(now, true);
        let since = guard.sync_state.last_synced_ts_ms;
        let mut events = Vec::new();
        let mut sessions = Vec::new();
        if let Ok(entries) = fs::read_dir(&guard.base_dir) {
            for entry in entries.flatten() {
                let name = entry.file_name().to_string_lossy().to_string();
                if name.starts_with("events-") && name.ends_with(".jsonl") {
                    for ev in read_jsonl::<ActivityEvent>(&entry.path()) {
                        if ev.ts_ms > since {
                            events.push(ev);
                        }
                    }
                } else if name.starts_with("sessions-") && name.ends_with(".jsonl") {
                    for s in read_jsonl::<ActivitySession>(&entry.path()) {
                        if s.end_ts_ms > since {
                            sessions.push(s);
                        }
                    }
                }
            }
        }
        events.truncate(500);
        sessions.truncate(200);
        ActivitySyncBatch {
            device_id: device_id.to_string(),
            tz_offset_min: guard.tz_offset_min,
            applications: guard.apps.values().cloned().collect(),
            mappings: guard.mappings.clone(),
            events,
            sessions,
            workflows: guard.workflows.clone(),
            journal: guard.journal.values().cloned().collect(),
        }
    }

    pub fn mark_sync_result(&self, ok: bool, new_cursor_ms: i64, error: Option<String>) {
        let mut guard = self.inner.lock().unwrap();
        let now = now_epoch_ms();
        guard.sync_state.last_sync_attempt_ms = now;
        guard.sync_state.last_sync_ok = ok;
        guard.sync_state.last_sync_error = error;
        if ok && new_cursor_ms > guard.sync_state.last_synced_ts_ms {
            guard.sync_state.last_synced_ts_ms = new_cursor_ms;
        }
        let _ = atomic_write_json(&guard.base_dir.join("sync_state.json"), &guard.sync_state);
    }

    pub fn prune_retention(&self, retention_days: u32) {
        let guard = self.inner.lock().unwrap();
        guard.prune_older_than_days(retention_days, now_epoch_ms());
    }

    pub fn flush_now(&self) {
        let mut guard = self.inner.lock().unwrap();
        let _ = guard.flush(now_epoch_ms(), true);
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::win_native::ForegroundEnvironment;

    fn mk_snap(exe: &str, path: &str, kind: ForegroundKind, idle_sec: u64, minimized: bool) -> ForegroundActivitySnapshot {
        ForegroundActivitySnapshot {
            env: ForegroundEnvironment {
                kind,
                exe_name: exe.to_string(),
                window_title: String::new(),
                is_friday_self: false,
            },
            exe_path: path.to_string(),
            pid: 4242,
            minimized,
            idle_sec,
        }
    }

    fn temp_dir(name: &str) -> PathBuf {
        let d = std::env::temp_dir().join(format!("friday_act_{name}_{}", now_epoch_ms()));
        let _ = fs::remove_dir_all(&d);
        fs::create_dir_all(&d).unwrap();
        d
    }

    #[test]
    fn tracks_active_time_excludes_idle_minimized_private_and_prevents_overlap() {
        let dir = temp_dir("core");
        let cfg = DesktopSettings::default();
        let tracker = ActivityTracker::with_dir(dir.clone(), 420);

        let code = mk_snap("Code.exe", r"C:\VSCode\Code.exe", ForegroundKind::MaximizedApp, 0, false);
        let val = mk_snap("playValorant.exe", r"C:\Riot\playValorant.exe", ForegroundKind::BorderlessFullscreen, 0, false);
        let idle = mk_snap("Code.exe", r"C:\VSCode\Code.exe", ForegroundKind::MaximizedApp, 300, false);
        let min_win = mk_snap("Code.exe", r"C:\VSCode\Code.exe", ForegroundKind::NormalApp, 0, true);

        let mut g = tracker.inner.lock().unwrap();
        g.ingest_tick(&code, &cfg, "focus", 1_766_460_000_000);
        g.ingest_tick(&code, &cfg, "focus", 1_766_460_005_000);
        // Idle tick must NOT add to active_ms
        g.ingest_tick(&idle, &cfg, "focus", 1_766_460_010_000);
        assert_eq!(g.active.as_ref().unwrap().active_ms, 5_000);
        assert_eq!(g.active.as_ref().unwrap().idle_ms, 5_000);

        // Minimized window closes active session cleanly
        g.ingest_tick(&min_win, &cfg, "focus", 1_766_460_012_000);
        assert!(g.active.is_none());
        assert_eq!(g.pending_sessions.len(), 1);
        assert_eq!(g.pending_sessions[0].display_name, "Visual Studio Code");
        assert_eq!(g.pending_sessions[0].active_duration_ms, 5_000);

        // Switching to VALORANT creates a distinct non-overlapping session
        g.ingest_tick(&val, &cfg, "gaming", 1_766_460_020_000);
        g.ingest_tick(&val, &cfg, "gaming", 1_766_460_026_000);
        g.close_active(1_766_460_026_000, "foreground_exit");
        assert_eq!(g.pending_sessions.len(), 2);
        assert!(g.pending_sessions[0].end_ts_ms <= g.pending_sessions[1].start_ts_ms);

        // Private mode records nothing
        let mut priv_cfg = cfg.clone();
        priv_cfg.activity_private_mode = true;
        g.ingest_tick(&code, &priv_cfg, "focus", 1_766_460_030_000);
        assert!(g.active.is_none());
        assert_eq!(g.pending_sessions.len(), 2);
        drop(g);
        let _ = fs::remove_dir_all(&dir);
    }

    #[test]
    fn reconciles_interrupted_session_on_restart_and_deduplicates_events() {
        let dir = temp_dir("reconcile");
        let active = ActiveSessionState {
            session_id: "sess_crash_1".to_string(),
            app_id: "app_1234567890ab".to_string(),
            display_name: "Blender".to_string(),
            exe_name: "blender.exe".to_string(),
            category: "creative".to_string(),
            role: "application".to_string(),
            confidence: "high".to_string(),
            identity_source: "verified_signature".to_string(),
            start_ts_ms: 1_766_460_000_000,
            last_tick_ms: 1_766_460_060_000,
            active_ms: 58_000,
            idle_ms: 2_000,
            fullscreen: false,
            mode: "focus".to_string(),
            event_refs: vec![],
        };
        atomic_write_json(&dir.join("active_session.json"), &active).unwrap();

        let tracker = ActivityTracker::with_dir(dir.clone(), 420);
        let date = epoch_ms_to_local_date(1_766_460_000_000, 420);
        let summary = tracker.get_daily_summary(Some(date));
        assert_eq!(summary.session_count, 1);
        assert_eq!(summary.total_active_ms, 58_000);
        assert_eq!(summary.apps[0].display_name, "Blender");

        // Duplicate event check
        let mut g = tracker.inner.lock().unwrap();
        let ev = ActivityEvent {
            event_id: "dup_evt_1".to_string(),
            app_id: "app_1234567890ab".to_string(),
            display_name: "Blender".to_string(),
            category: "creative".to_string(),
            event_type: "foreground_enter".to_string(),
            ts_ms: 1_766_460_070_000,
            source: "test".to_string(),
        };
        assert!(g.push_event(ev.clone()));
        assert!(!g.push_event(ev));
        drop(g);
        let _ = fs::remove_dir_all(&dir);
    }

    #[test]
    fn detects_workflows_persists_journal_and_computes_local_range_rollup() {
        let dir = temp_dir("notch2");
        let tracker = ActivityTracker::with_dir(dir.clone(), 420);
        let base = 1_766_460_000_000_i64;
        let mk_sess = |sid: &str, aid: &str, name: &str, cat: &str, st: i64, dur: i64| ActivitySession {
            session_id: sid.to_string(),
            app_id: aid.to_string(),
            display_name: name.to_string(),
            exe_name: format!("{aid}.exe"),
            category: cat.to_string(),
            role: "application".to_string(),
            confidence: "high".to_string(),
            identity_source: "verified_signature".to_string(),
            start_ts_ms: st,
            end_ts_ms: st + dur,
            active_duration_ms: dur,
            idle_duration_ms: 0,
            fullscreen: false,
            mode: "focus".to_string(),
            event_refs: vec![],
            reconciled: false,
        };
        {
            let mut g = tracker.inner.lock().unwrap();
            g.pending_sessions.push(mk_sess("s1", "app_code0001", "Visual Studio Code", "development", base, 30 * 60_000));
            g.pending_sessions.push(mk_sess("s2", "app_chrm0002", "Google Chrome", "research", base + 30 * 60_000, 15 * 60_000));
            g.pending_sessions.push(mk_sess("s3", "app_code0001", "Visual Studio Code", "development", base + 46 * 60_000, 20 * 60_000));
            g.pending_sessions.push(mk_sess("s4", "app_chrm0002", "Google Chrome", "research", base + 66 * 60_000, 10 * 60_000));
            // Deliberate overlap test on next session
            g.pending_sessions.push(mk_sess("s5", "app_code0001", "Visual Studio Code", "development", base + 70 * 60_000, 10 * 60_000));
        }

        let anchor = epoch_ms_to_local_date(base, 420);
        let wk = tracker.get_range_summary(Some(anchor.clone()), "week");
        // s1(30)+s2(15)+s3(20)+s4(10)+s5 clipped(4) = 79m
        assert_eq!(wk.total_active_ms, 79 * 60_000);
        assert_eq!(wk.daily_trend.len(), 1);

        let wfs = tracker.list_workflows();
        assert!(!wfs.is_empty());
        assert_eq!(wfs[0].status, "suggested");
        let confirmed = tracker.update_workflow(&wfs[0].workflow_id, "confirmed", Some("AOI Dev".to_string()), Some("AOI".to_string())).unwrap();
        assert_eq!(confirmed[0].project_name, "AOI");
        assert_eq!(confirmed[0].status, "confirmed");

        let ann = tracker.save_journal_note(&anchor, "Finished Notch 2.0 core", vec!["Friday".to_string()]).unwrap();
        assert_eq!(ann.note, "Finished Notch 2.0 core");
        let journal = tracker.get_journal_entry(Some(anchor));
        assert!(journal.confirmed_projects.contains(&"AOI".to_string()));
        assert!(journal.confirmed_projects.contains(&"Friday".to_string()));
        assert!(!journal.notable_transitions.is_empty());
        assert!(!journal.factual_recap.is_empty());

        let _ = fs::remove_dir_all(&dir);
    }

    #[test]
    fn utc_storage_maps_cleanly_across_timezones() {
        // 2026-12-23T18:00:00Z -> Dec 23 in UTC, Dec 24 in WIB (+07:00)
        let ts_ms = 1_798_048_800_000_i64;
        assert_eq!(epoch_ms_to_local_date(ts_ms, 0), "2026-12-23");
        assert_eq!(epoch_ms_to_local_date(ts_ms, 420), "2026-12-24");
    }

    #[test]
    fn seen_event_ids_ring_evicts_oldest_without_wiping_recent() {
        let dir = temp_dir("ring_dedup");
        let tracker = ActivityTracker::with_dir(dir.clone(), 420);
        let mut g = tracker.inner.lock().unwrap();
        for i in 0..=MAX_SEEN_EVENT_IDS {
            let ev = ActivityEvent {
                event_id: format!("ev_{i}"),
                app_id: "app_test0001".to_string(),
                display_name: "Test App".to_string(),
                category: "general".to_string(),
                event_type: "foreground_enter".to_string(),
                ts_ms: 1_766_460_000_000 + i as i64,
                source: "test".to_string(),
            };
            assert!(g.push_event(ev), "Expected fresh event ev_{i} to insert");
        }
        // Recent event MUST still be deduplicated (no wholesale clear!)
        let recent = ActivityEvent {
            event_id: format!("ev_{MAX_SEEN_EVENT_IDS}"),
            app_id: "app_test0001".to_string(),
            display_name: "Test App".to_string(),
            category: "general".to_string(),
            event_type: "foreground_enter".to_string(),
            ts_ms: 1_766_460_100_000,
            source: "test".to_string(),
        };
        assert!(!g.push_event(recent));
        // Oldest event (ev_0) was evicted from the bounded FIFO ring, so it can be accepted again
        let oldest = ActivityEvent {
            event_id: "ev_0".to_string(),
            app_id: "app_test0001".to_string(),
            display_name: "Test App".to_string(),
            category: "general".to_string(),
            event_type: "foreground_enter".to_string(),
            ts_ms: 1_766_460_100_001,
            source: "test".to_string(),
        };
        assert!(g.push_event(oldest));
        assert_eq!(g.seen_event_order.len(), MAX_SEEN_EVENT_IDS);
        assert_eq!(g.seen_event_ids.len(), MAX_SEEN_EVENT_IDS);
        drop(g);
        let _ = fs::remove_dir_all(&dir);
    }

    #[test]
    fn brief_friday_self_click_preserves_active_session_until_grace_expires() {
        let dir = temp_dir("grace");
        let tracker = ActivityTracker::with_dir(dir.clone(), 420);
        let cfg = DesktopSettings::default();
        let t0 = 1_766_460_000_000_i64;
        let chrome_snap = mk_snap("chrome.exe", r"C:\Chrome\chrome.exe", ForegroundKind::NormalApp, 0, false);
        let friday_snap = ForegroundActivitySnapshot {
            env: crate::win_native::ForegroundEnvironment {
                kind: ForegroundKind::NormalApp,
                exe_name: "friday-desktop.exe".to_string(),
                window_title: "Friday".to_string(),
                is_friday_self: true,
            },
            pid: 42,
            exe_path: String::new(),
            idle_sec: 0,
            minimized: false,
        };
        {
            let mut g = tracker.inner.lock().unwrap();
            g.ingest_tick(&chrome_snap, &cfg, "focus", t0);
            assert!(g.active.is_some());
            // Brief clicks on Friday (< 4s) must NOT close the Chrome session!
            g.ingest_tick(&friday_snap, &cfg, "idle", t0 + 1_000);
            assert!(g.active.is_some(), "Session must survive 1s Friday-self click");
            g.ingest_tick(&friday_snap, &cfg, "idle", t0 + 3_500);
            assert!(g.active.is_some(), "Session must survive 3.5s Friday-self click");
            // Returning to Chrome clears the grace timer
            g.ingest_tick(&chrome_snap, &cfg, "focus", t0 + 3_900);
            assert!(g.active.is_some());
            assert!(g.non_app_since_ms.is_none());
            // Staying on Friday >= 4s cleanly closes the active session
            g.ingest_tick(&friday_snap, &cfg, "idle", t0 + 5_000);
            assert!(g.active.is_some());
            g.ingest_tick(&friday_snap, &cfg, "idle", t0 + 9_100);
            assert!(g.active.is_none(), "Session should close after grace window expires");
        }
        let _ = fs::remove_dir_all(&dir);
    }

    #[test]
    fn focus_switches_same_pid_do_not_inflate_launch_count_and_launcher_intelligence_caches() {
        let dir = temp_dir("launcher_intel");
        let tracker = ActivityTracker::with_dir(dir.clone(), 420);
        let cfg = DesktopSettings::default();
        let day1 = 1_766_460_000_000_i64;
        let day2 = day1 + 86_400_000;

        let chrome = mk_snap("chrome.exe", r"C:\Chrome\chrome.exe", ForegroundKind::NormalApp, 0, false);
        let mut vscode = mk_snap("Code.exe", r"C:\VSCode\Code.exe", ForegroundKind::NormalApp, 0, false);
        vscode.pid = 7777;

        {
            let mut g = tracker.inner.lock().unwrap();
            // Switch back and forth between the SAME Chrome PID and VS Code PID 3 times within 3 min
            for i in 0..3_i64 {
                let base = day1 + i * 45_000;
                g.ingest_tick(&chrome, &cfg, "focus", base);
                g.ingest_tick(&chrome, &cfg, "focus", base + 9_000);
                g.ingest_tick(&chrome, &cfg, "focus", base + 18_000);
                g.ingest_tick(&vscode, &cfg, "focus", base + 20_000);
                g.ingest_tick(&vscode, &cfg, "focus", base + 29_000);
                g.ingest_tick(&vscode, &cfg, "focus", base + 38_000);
            }
            // Day 2: new Chrome PID + long session so history crosses cold-start threshold
            let mut chrome_new_pid = chrome.clone();
            chrome_new_pid.pid = 9999;
            g.ingest_tick(&chrome_new_pid, &cfg, "focus", day2);
            for step in 1..=35_i64 {
                g.ingest_tick(&chrome_new_pid, &cfg, "focus", day2 + step * 9_000);
            }
            g.close_active(day2 + 320_000, "foreground_exit");
            let _ = g.flush(day2 + 320_000, true);
        }

        let snap1 = tracker.get_launcher_intelligence_at(day2 + 330_000);
        assert!(!snap1.cache_hit);
        assert!(snap1.has_sufficient_history);
        let chrome_sig = snap1.apps.iter().find(|a| a.exe_name == "chrome.exe").expect("chrome signal");
        // Must count 2 genuine process launches (PID 4242 on day 1 + PID 9999 on day 2), NOT 4 focus switches!
        assert_eq!(chrome_sig.tracker_launch_count, 2);
        assert_eq!(chrome_sig.distinct_days, 2);
        // Rapid <5min Alt+Tab bounces on day 1 collapse into 1 block + 1 block on day 2 = 2 blocks
        assert_eq!(chrome_sig.session_blocks, 2);

        // Immediate second call within 15s TTL must be a warm cache hit
        let snap2 = tracker.get_launcher_intelligence_at(day2 + 332_000);
        assert!(snap2.cache_hit);

        // Rejecting a workflow must persist & exclude it from launcher intelligence
        if let Some(wf) = snap1.workflows.first() {
            tracker
                .update_workflow(&wf.workflow_id, "rejected", None, None)
                .unwrap();
            let snap3 = tracker.get_launcher_intelligence_at(day2 + 333_000);
            assert!(!snap3.cache_hit);
            assert!(snap3.workflows.iter().all(|w| w.workflow_id != wf.workflow_id));
        }

        let _ = fs::remove_dir_all(&dir);
    }
}
