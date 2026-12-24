//! Event-Driven Multi-Monitor Workspace & Application Detection Engine.
//!
//! Uses native Windows APIs (`EnumDisplayMonitors`, `GetMonitorInfoW`, `EnumDisplaySettingsW`,
//! `GetDpiForMonitor`, `EnumWindows`, `DWMWA_CLOAKED`, `SetWinEventHook`, `WM_DISPLAYCHANGE`)
//! to distinguish foreground focus from applications still visible on secondary monitors,
//! minimized windows, fullscreen apps, and system overlays — with bounded queues, debouncing,
//! privacy-safe DTOs (never leaks raw paths, command lines, or window titles), and zero
//! busy-polling.

use crate::app_identity::{AppIdentityMapping, AppIdentityResolver};
use crate::win_native::ForegroundKind;
use serde::{Deserialize, Serialize};
use std::collections::{HashMap, HashSet};
use std::sync::mpsc::{self, Receiver, SyncSender, TrySendError};
use std::sync::Mutex;
use std::time::{SystemTime, UNIX_EPOCH};

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq)]
#[serde(rename_all = "camelCase")]
pub struct MonitorDescriptor {
    pub monitor_id: String,
    pub label: String,
    pub device_name: String,
    pub primary: bool,
    pub x: i32,
    pub y: i32,
    pub width: i32,
    pub height: i32,
    pub work_x: i32,
    pub work_y: i32,
    pub work_w: i32,
    pub work_h: i32,
    pub scale_factor: f64,
    pub refresh_hz: u32,
    pub rotation_deg: u32,
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq)]
#[serde(rename_all = "snake_case")]
pub enum WindowVisibility {
    Foreground,
    VisibleOtherMonitor,
    VisibleBackground,
    Minimized,
    Fullscreen,
    SystemOverlay,
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq)]
#[serde(rename_all = "camelCase")]
pub struct TrackedWindow {
    pub hwnd: u64,
    pub pid: u32,
    #[serde(default)]
    pub process_instance_id: String,
    #[serde(default)]
    pub process_start_ms: i64,
    pub app_id: String,
    pub display_name: String,
    pub category: String,
    pub role: String,
    pub window_class: String,
    pub monitor_id: String,
    pub monitor_label: String,
    pub bounds: [i32; 4], // [left, top, right, bottom]
    pub visibility: WindowVisibility,
    pub is_foreground: bool,
    pub last_activated_ms: i64,
    pub session_id: String,
}

/// Continuous per-application duration breakdown (never reset on focus switch!).
/// Explicitly separates process uptime from foreground interaction and visibility.
#[derive(Debug, Clone, Serialize, Deserialize, Default, PartialEq, Eq)]
#[serde(rename_all = "camelCase")]
pub struct PublicAppDuration {
    pub app_id: String,
    pub display_name: String,
    pub category: String,
    pub app_session_id: String,
    pub process_start_ms: i64,
    pub process_lifetime_ms: i64,
    pub session_start_ms: i64,
    pub session_duration_ms: i64,
    pub previous_session_ms: i64,
    pub foreground_duration_ms: i64,
    pub visible_duration_ms: i64,
    pub last_activated_ms: i64,
    pub last_deactivated_ms: i64,
    pub last_interaction_ms: i64,
    pub window_count: usize,
    pub is_running: bool,
}

/// Privacy-safe summary exposed to the Notch UI and AOI context (no raw exe paths,
/// command lines, or window titles!).
#[derive(Debug, Clone, Serialize, Deserialize, Default)]
#[serde(rename_all = "camelCase")]
pub struct PublicWorkspaceSnapshot {
    pub monitors: Vec<MonitorDescriptor>,
    pub focused_window: Option<TrackedWindow>,
    pub visible_other_monitors: Vec<TrackedWindow>,
    pub minimized_apps: Vec<String>,
    pub window_counts_by_app: HashMap<String, usize>,
    pub app_durations: Vec<PublicAppDuration>,
    pub running_app_count: usize,
    pub capture_latency_ms: u32,
    pub captured_at_ms: i64,
    pub trigger: String,
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq)]
#[serde(rename_all = "camelCase")]
pub struct WorkspaceLifecycleEvent {
    pub event_id: String,
    pub event_type: String,
    pub app_id: String,
    pub display_name: String,
    #[serde(default)]
    pub category: String,
    #[serde(default)]
    pub process_instance_id: String,
    #[serde(default)]
    pub app_session_id: String,
    #[serde(default)]
    pub is_initial_snapshot: bool,
    pub hwnd: u64,
    pub monitor_id: String,
    pub prev_monitor_id: Option<String>,
    #[serde(default)]
    pub process_lifetime_ms: i64,
    #[serde(default)]
    pub foreground_duration_ms: i64,
    pub ts_ms: i64,
}

#[derive(Debug, Clone)]
pub enum WorkspaceTrigger {
    Foreground,
    Minimize,
    WindowChange,
    LocationChange,
    DisplayChange,
    PollRecovery,
}

impl WorkspaceTrigger {
    pub fn as_str(&self) -> &'static str {
        match self {
            Self::Foreground => "win_event_foreground",
            Self::Minimize => "win_event_minimize",
            Self::WindowChange => "win_event_window",
            Self::LocationChange => "win_event_location",
            Self::DisplayChange => "wm_displaychange",
            Self::PollRecovery => "poll_recovery",
        }
    }
}

fn now_ms() -> i64 {
    SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map(|d| d.as_millis() as i64)
        .unwrap_or(0)
}

pub fn normalize_monitor_id(device_name: &str, x: i32, y: i32, w: i32, h: i32) -> String {
    let trimmed = device_name
        .trim()
        .trim_start_matches(r"\\.\")
        .to_ascii_lowercase();
    if !trimmed.is_empty() {
        trimmed
    } else {
        format!("mon_{x}_{y}_{w}x{h}")
    }
}

/// Strip raw `.exe` extension if a fallback name ever slips through.
pub fn sanitize_user_facing_name(raw: &str) -> String {
    let trimmed = raw.trim();
    let base = trimmed
        .rsplit(['\\', '/'])
        .next()
        .unwrap_or(trimmed);
    let no_ext = if base.to_ascii_lowercase().ends_with(".exe") {
        &base[..base.len() - 4]
    } else {
        base
    };
    let clean = no_ext.trim();
    if clean.is_empty() {
        "Application".to_string()
    } else {
        clean.to_string()
    }
}

/// Pure, unit-testable state diff engine emitting ONLY meaningful lifecycle events.
/// Guarantees secondary-monitor apps remain alive and visible when focus shifts away.
pub fn diff_workspace_events(
    prev_monitors: &[MonitorDescriptor],
    next_monitors: &[MonitorDescriptor],
    prev_windows: &[TrackedWindow],
    next_windows: &[TrackedWindow],
    ts_ms: i64,
) -> Vec<WorkspaceLifecycleEvent> {
    let mut events = Vec::new();

    // 1. Display topology change (connect, disconnect, move, DPI change)
    fn mon_sig(list: &[MonitorDescriptor]) -> Vec<(&str, i32, i32, i32, i32, i32)> {
        let mut v: Vec<_> = list
            .iter()
            .map(|m| {
                (
                    m.monitor_id.as_str(),
                    m.x,
                    m.y,
                    m.width,
                    m.height,
                    (m.scale_factor * 100.0).round() as i32,
                )
            })
            .collect();
        v.sort();
        v
    }
    if !prev_monitors.is_empty() && mon_sig(prev_monitors) != mon_sig(next_monitors) {
        events.push(WorkspaceLifecycleEvent {
            event_id: format!("display_topology:{ts_ms}:{}", next_monitors.len()),
            event_type: "display_topology_changed".to_string(),
            app_id: "system".to_string(),
            display_name: format!("{} display(s)", next_monitors.len()),
            category: "system".to_string(),
            process_instance_id: String::new(),
            app_session_id: String::new(),
            is_initial_snapshot: false,
            hwnd: 0,
            monitor_id: String::new(),
            prev_monitor_id: None,
            process_lifetime_ms: 0,
            foreground_duration_ms: 0,
            ts_ms,
        });
    }

    let is_initial = prev_windows.is_empty();
    let prev_by_hwnd: HashMap<u64, &TrackedWindow> = prev_windows.iter().map(|w| (w.hwnd, w)).collect();
    let next_by_hwnd: HashMap<u64, &TrackedWindow> = next_windows.iter().map(|w| (w.hwnd, w)).collect();

    let mut prev_procs: HashSet<String> = HashSet::new();
    for w in prev_windows {
        let key = if !w.process_instance_id.is_empty() {
            w.process_instance_id.clone()
        } else {
            format!("{}:{}", w.app_id, w.pid)
        };
        prev_procs.insert(key);
    }
    let mut next_procs: HashSet<String> = HashSet::new();
    for w in next_windows {
        let key = if !w.process_instance_id.is_empty() {
            w.process_instance_id.clone()
        } else {
            format!("{}:{}", w.app_id, w.pid)
        };
        next_procs.insert(key);
    }

    let surviving_apps_from_prev: HashSet<String> = next_windows
        .iter()
        .filter(|nw| {
            let pk = if !nw.process_instance_id.is_empty() {
                nw.process_instance_id.as_str()
            } else {
                ""
            };
            if !pk.is_empty() {
                prev_procs.contains(pk)
            } else {
                prev_procs.contains(&format!("{}:{}", nw.app_id, nw.pid))
            }
        })
        .map(|nw| nw.app_id.clone())
        .collect();

    // 2. Process lifecycle (process_started) vs window lifecycle (window_created, window_moved, window_minimized/restored)
    let mut started_procs: HashSet<String> = HashSet::new();
    let mut started_apps_this_tick: HashSet<String> = HashSet::new();
    for w in next_windows {
        let proc_key = if !w.process_instance_id.is_empty() {
            w.process_instance_id.clone()
        } else {
            format!("{}:{}", w.app_id, w.pid)
        };
        let proc_lifetime = if w.process_start_ms > 0 {
            (ts_ms - w.process_start_ms).max(0)
        } else {
            0
        };

        let mut emitted_proc_start = false;
        // Emit `process_started` ONLY for a genuinely new PID+creation-time process instance
        // when no prior process instance for that app survives on this tick.
        if !prev_procs.contains(&proc_key) && started_procs.insert(proc_key.clone()) {
            let is_first_for_app = !surviving_apps_from_prev.contains(&w.app_id)
                && started_apps_this_tick.insert(w.app_id.clone());
            if is_first_for_app || !prev_procs.is_empty() {
                emitted_proc_start = true;
                events.push(WorkspaceLifecycleEvent {
                    event_id: format!("proc_start:{proc_key}"),
                    event_type: if is_first_for_app {
                        "process_started".to_string()
                    } else {
                        "window_created".to_string()
                    },
                    app_id: w.app_id.clone(),
                    display_name: w.display_name.clone(),
                    category: w.category.clone(),
                    process_instance_id: proc_key.clone(),
                    app_session_id: w.session_id.clone(),
                    is_initial_snapshot: is_initial,
                    hwnd: w.hwnd,
                    monitor_id: w.monitor_id.clone(),
                    prev_monitor_id: None,
                    process_lifetime_ms: proc_lifetime,
                    foreground_duration_ms: 0,
                    ts_ms,
                });
            }
        }

        if !emitted_proc_start && !prev_by_hwnd.contains_key(&w.hwnd) {
            if !is_initial {
                events.push(WorkspaceLifecycleEvent {
                    event_id: format!("win_create:{}:{ts_ms}", w.hwnd),
                    event_type: "window_created".to_string(),
                    app_id: w.app_id.clone(),
                    display_name: w.display_name.clone(),
                    category: w.category.clone(),
                    process_instance_id: proc_key,
                    app_session_id: w.session_id.clone(),
                    is_initial_snapshot: false,
                    hwnd: w.hwnd,
                    monitor_id: w.monitor_id.clone(),
                    prev_monitor_id: None,
                    process_lifetime_ms: proc_lifetime,
                    foreground_duration_ms: 0,
                    ts_ms,
                });
            }
        } else if let Some(pw) = prev_by_hwnd.get(&w.hwnd) {
            // Monitor move (must NOT emit process_exited or process_started!)
            if pw.monitor_id != w.monitor_id {
                events.push(WorkspaceLifecycleEvent {
                    event_id: format!("win_move:{}:{}:{ts_ms}", w.hwnd, w.monitor_id),
                    event_type: "window_moved".to_string(),
                    app_id: w.app_id.clone(),
                    display_name: w.display_name.clone(),
                    category: w.category.clone(),
                    process_instance_id: proc_key.clone(),
                    app_session_id: w.session_id.clone(),
                    is_initial_snapshot: false,
                    hwnd: w.hwnd,
                    monitor_id: w.monitor_id.clone(),
                    prev_monitor_id: Some(pw.monitor_id.clone()),
                    process_lifetime_ms: proc_lifetime,
                    foreground_duration_ms: 0,
                    ts_ms,
                });
            }
            // Minimize / Restore
            if pw.visibility != WindowVisibility::Minimized && w.visibility == WindowVisibility::Minimized {
                events.push(WorkspaceLifecycleEvent {
                    event_id: format!("win_min:{}:{ts_ms}", w.hwnd),
                    event_type: "window_minimized".to_string(),
                    app_id: w.app_id.clone(),
                    display_name: w.display_name.clone(),
                    category: w.category.clone(),
                    process_instance_id: proc_key,
                    app_session_id: w.session_id.clone(),
                    is_initial_snapshot: false,
                    hwnd: w.hwnd,
                    monitor_id: w.monitor_id.clone(),
                    prev_monitor_id: None,
                    process_lifetime_ms: proc_lifetime,
                    foreground_duration_ms: 0,
                    ts_ms,
                });
            } else if pw.visibility == WindowVisibility::Minimized && w.visibility != WindowVisibility::Minimized {
                events.push(WorkspaceLifecycleEvent {
                    event_id: format!("win_restore:{}:{ts_ms}", w.hwnd),
                    event_type: "window_restored".to_string(),
                    app_id: w.app_id.clone(),
                    display_name: w.display_name.clone(),
                    category: w.category.clone(),
                    process_instance_id: proc_key,
                    app_session_id: w.session_id.clone(),
                    is_initial_snapshot: false,
                    hwnd: w.hwnd,
                    monitor_id: w.monitor_id.clone(),
                    prev_monitor_id: None,
                    process_lifetime_ms: proc_lifetime,
                    foreground_duration_ms: 0,
                    ts_ms,
                });
            }
        }
    }

    // 3. Focus transitions (window_deactivated / window_activated / foreground_changed / monitor_changed)
    let prev_fg = prev_windows.iter().find(|w| w.is_foreground);
    let next_fg = next_windows.iter().find(|w| w.is_foreground);
    if !is_initial && prev_fg.map(|w| w.hwnd) != next_fg.map(|w| w.hwnd) {
        if let Some(pf) = prev_fg {
            let pk = if !pf.process_instance_id.is_empty() { pf.process_instance_id.clone() } else { format!("{}:{}", pf.app_id, pf.pid) };
            events.push(WorkspaceLifecycleEvent {
                event_id: format!("deact:{}:{ts_ms}", pf.hwnd),
                event_type: "window_deactivated".to_string(),
                app_id: pf.app_id.clone(),
                display_name: pf.display_name.clone(),
                category: pf.category.clone(),
                process_instance_id: pk,
                app_session_id: pf.session_id.clone(),
                is_initial_snapshot: false,
                hwnd: pf.hwnd,
                monitor_id: pf.monitor_id.clone(),
                prev_monitor_id: None,
                process_lifetime_ms: 0,
                foreground_duration_ms: 0,
                ts_ms,
            });
        }
        if let Some(nf) = next_fg {
            let nk = if !nf.process_instance_id.is_empty() { nf.process_instance_id.clone() } else { format!("{}:{}", nf.app_id, nf.pid) };
            events.push(WorkspaceLifecycleEvent {
                event_id: format!("act:{}:{ts_ms}", nf.hwnd),
                event_type: "window_activated".to_string(),
                app_id: nf.app_id.clone(),
                display_name: nf.display_name.clone(),
                category: nf.category.clone(),
                process_instance_id: nk.clone(),
                app_session_id: nf.session_id.clone(),
                is_initial_snapshot: false,
                hwnd: nf.hwnd,
                monitor_id: nf.monitor_id.clone(),
                prev_monitor_id: None,
                process_lifetime_ms: 0,
                foreground_duration_ms: 0,
                ts_ms,
            });
            events.push(WorkspaceLifecycleEvent {
                event_id: format!("fg:{}:{ts_ms}", nf.hwnd),
                event_type: "foreground_changed".to_string(),
                app_id: nf.app_id.clone(),
                display_name: nf.display_name.clone(),
                category: nf.category.clone(),
                process_instance_id: nk.clone(),
                app_session_id: nf.session_id.clone(),
                is_initial_snapshot: false,
                hwnd: nf.hwnd,
                monitor_id: nf.monitor_id.clone(),
                prev_monitor_id: prev_fg.map(|w| w.monitor_id.clone()),
                process_lifetime_ms: 0,
                foreground_duration_ms: 0,
                ts_ms,
            });
            if let Some(pf) = prev_fg {
                if pf.monitor_id != nf.monitor_id {
                    events.push(WorkspaceLifecycleEvent {
                        event_id: format!("mon:{}:{}:{ts_ms}", nf.hwnd, nf.monitor_id),
                        event_type: "monitor_changed".to_string(),
                        app_id: nf.app_id.clone(),
                        display_name: nf.display_name.clone(),
                        category: nf.category.clone(),
                        process_instance_id: nk,
                        app_session_id: nf.session_id.clone(),
                        is_initial_snapshot: false,
                        hwnd: nf.hwnd,
                        monitor_id: nf.monitor_id.clone(),
                        prev_monitor_id: Some(pf.monitor_id.clone()),
                        process_lifetime_ms: 0,
                        foreground_duration_ms: 0,
                        ts_ms,
                    });
                }
            }
        }
    }

    // 4. Destroyed windows vs exited processes (PID+creation_time aware!)
    let mut exited_procs: HashSet<String> = HashSet::new();
    for pw in prev_windows {
        if !next_by_hwnd.contains_key(&pw.hwnd) {
            let pk = if !pw.process_instance_id.is_empty() {
                pw.process_instance_id.clone()
            } else {
                format!("{}:{}", pw.app_id, pw.pid)
            };
            events.push(WorkspaceLifecycleEvent {
                event_id: format!("win_destroy:{}:{ts_ms}", pw.hwnd),
                event_type: "window_destroyed".to_string(),
                app_id: pw.app_id.clone(),
                display_name: pw.display_name.clone(),
                category: pw.category.clone(),
                process_instance_id: pk.clone(),
                app_session_id: pw.session_id.clone(),
                is_initial_snapshot: false,
                hwnd: pw.hwnd,
                monitor_id: pw.monitor_id.clone(),
                prev_monitor_id: None,
                process_lifetime_ms: 0,
                foreground_duration_ms: 0,
                ts_ms,
            });
            if !next_procs.contains(&pk) && exited_procs.insert(pk.clone()) {
                events.push(WorkspaceLifecycleEvent {
                    event_id: format!("proc_exit:{pk}:{ts_ms}"),
                    event_type: "process_exited".to_string(),
                    app_id: pw.app_id.clone(),
                    display_name: pw.display_name.clone(),
                    category: pw.category.clone(),
                    process_instance_id: pk,
                    app_session_id: pw.session_id.clone(),
                    is_initial_snapshot: false,
                    hwnd: pw.hwnd,
                    monitor_id: pw.monitor_id.clone(),
                    prev_monitor_id: None,
                    process_lifetime_ms: 0,
                    foreground_duration_ms: 0,
                    ts_ms,
                });
            }
        }
    }

    events
}

fn count_apps(windows: &[TrackedWindow]) -> HashMap<String, usize> {
    let mut map: HashMap<String, usize> = HashMap::new();
    for w in windows {
        *map.entry(w.app_id.clone()).or_insert(0) += 1;
    }
    map
}

pub fn build_public_snapshot(
    monitors: Vec<MonitorDescriptor>,
    windows: &[TrackedWindow],
    capture_latency_ms: u32,
    captured_at_ms: i64,
    trigger: &str,
) -> PublicWorkspaceSnapshot {
    let focused_window = windows.iter().find(|w| w.is_foreground).cloned();
    let fg_mon = focused_window.as_ref().map(|w| w.monitor_id.as_str());

    // Deduplicate secondary-monitor visible apps cleanly (preserve foreground app exclusion)
    let mut visible_other_monitors = Vec::new();
    let mut seen_other: HashSet<(String, String)> = HashSet::new();
    for w in windows {
        if w.is_foreground || w.visibility == WindowVisibility::Minimized || w.visibility == WindowVisibility::SystemOverlay {
            continue;
        }
        let on_other_mon = match fg_mon {
            Some(fm) => w.monitor_id != fm,
            None => true,
        };
        if on_other_mon && seen_other.insert((w.app_id.clone(), w.monitor_id.clone())) {
            visible_other_monitors.push(w.clone());
        }
    }

    let mut minimized_set: HashSet<String> = HashSet::new();
    for w in windows {
        if w.visibility == WindowVisibility::Minimized {
            minimized_set.insert(w.display_name.clone());
        }
    }
    let mut minimized_apps: Vec<String> = minimized_set.into_iter().collect();
    minimized_apps.sort();

    let counts = count_apps(windows);
    let running_app_count = counts.len();

    PublicWorkspaceSnapshot {
        monitors,
        focused_window,
        visible_other_monitors,
        minimized_apps,
        window_counts_by_app: counts,
        app_durations: Vec::new(),
        running_app_count,
        capture_latency_ms,
        captured_at_ms,
        trigger: trigger.to_string(),
    }
}

fn default_continuity_path() -> Option<std::path::PathBuf> {
    std::env::var_os("APPDATA").map(|p| {
        std::path::PathBuf::from(p)
            .join("friday-desktop")
            .join("activity")
            .join("app_continuity.json")
    })
}

fn load_continuity_map(path: Option<&std::path::Path>) -> HashMap<String, PublicAppDuration> {
    let Some(p) = path else {
        return HashMap::new();
    };
    let Ok(raw) = std::fs::read_to_string(p) else {
        return HashMap::new();
    };
    serde_json::from_str::<HashMap<String, PublicAppDuration>>(&raw).unwrap_or_default()
}

fn save_continuity_map(path: Option<&std::path::Path>, map: &HashMap<String, PublicAppDuration>) {
    let Some(p) = path else {
        return;
    };
    if let Some(parent) = p.parent() {
        let _ = std::fs::create_dir_all(parent);
    }
    if let Ok(json) = serde_json::to_string(map) {
        let tmp = p.with_extension("json.tmp");
        if std::fs::write(&tmp, json).is_ok() {
            let _ = std::fs::rename(&tmp, p);
        }
    }
}

struct WorkspaceInner {
    resolver: AppIdentityResolver,
    prev_monitors: Vec<MonitorDescriptor>,
    prev_windows: Vec<TrackedWindow>,
    last_public: PublicWorkspaceSnapshot,
    recent_events: Vec<WorkspaceLifecycleEvent>,
    active_by_hwnd: HashMap<u64, (i64, String)>,
    app_durations: HashMap<String, PublicAppDuration>,
    last_tick_ms: i64,
    last_persist_ms: i64,
    continuity_path: Option<std::path::PathBuf>,
}

pub struct WorkspaceMonitor {
    inner: Mutex<WorkspaceInner>,
}

impl WorkspaceMonitor {
    pub fn new() -> Self {
        let path = default_continuity_path();
        let mut loaded = load_continuity_map(path.as_deref());
        // Mark loaded entries as not currently running until live Win32 confirms process existence
        for rec in loaded.values_mut() {
            rec.is_running = false;
            rec.window_count = 0;
        }
        Self {
            inner: Mutex::new(WorkspaceInner {
                resolver: AppIdentityResolver::new(),
                prev_monitors: Vec::new(),
                prev_windows: Vec::new(),
                last_public: PublicWorkspaceSnapshot::default(),
                recent_events: Vec::new(),
                active_by_hwnd: HashMap::new(),
                app_durations: loaded,
                last_tick_ms: 0,
                last_persist_ms: 0,
                continuity_path: path,
            }),
        }
    }

    pub fn flush_now(&self) {
        let mut g = self.inner.lock().unwrap();
        save_continuity_map(g.continuity_path.as_deref(), &g.app_durations);
        g.last_persist_ms = now_ms();
    }

    pub fn snapshot_now(
        &self,
        mappings: &[AppIdentityMapping],
        custom_rules_csv: &str,
        trigger: WorkspaceTrigger,
    ) -> (PublicWorkspaceSnapshot, Vec<WorkspaceLifecycleEvent>) {
        let t0 = std::time::Instant::now();
        let monitors = enumerate_monitors_native();
        let raw_windows = enumerate_windows_native(&monitors);
        let ts = now_ms();

        let mut guard = self.inner.lock().unwrap();
        let mon_labels: HashMap<String, String> = monitors
            .iter()
            .map(|m| (m.monitor_id.clone(), m.label.clone()))
            .collect();

        let mut next_windows = Vec::with_capacity(raw_windows.len());
        let mut live_hwnds = HashSet::with_capacity(raw_windows.len());
        for rw in raw_windows {
            let identity = guard.resolver.resolve(
                &rw.exe_name,
                &rw.exe_path,
                &rw.window_title,
                mappings,
                custom_rules_csv,
            );
            if identity.is_helper_process {
                continue;
            }
            live_hwnds.insert(rw.hwnd);
            let display_name = sanitize_user_facing_name(&identity.display_name);
            let (last_act, sess_id) = guard
                .active_by_hwnd
                .entry(rw.hwnd)
                .or_insert_with(|| (ts, format!("win_{}_{ts}", rw.hwnd)));
            if rw.is_foreground {
                *last_act = ts;
            }
            let mon_label = mon_labels
                .get(&rw.monitor_id)
                .cloned()
                .unwrap_or_else(|| "Display".to_string());

            let visibility = if rw.is_foreground {
                if rw.is_fullscreen {
                    WindowVisibility::Fullscreen
                } else {
                    WindowVisibility::Foreground
                }
            } else if rw.minimized {
                WindowVisibility::Minimized
            } else if rw.is_fullscreen {
                WindowVisibility::Fullscreen
            } else {
                WindowVisibility::VisibleBackground
            };

            let proc_instance_id = format!("{}:{}:{}", identity.app_id, rw.pid, rw.process_start_ms);
            next_windows.push(TrackedWindow {
                hwnd: rw.hwnd,
                pid: rw.pid,
                process_instance_id: proc_instance_id,
                process_start_ms: rw.process_start_ms,
                app_id: identity.app_id,
                display_name,
                category: identity.category.as_str().to_string(),
                role: identity.role.as_str().to_string(),
                window_class: rw.window_class,
                monitor_id: rw.monitor_id,
                monitor_label: mon_label,
                bounds: rw.bounds,
                visibility,
                is_foreground: rw.is_foreground,
                last_activated_ms: *last_act,
                session_id: sess_id.clone(),
            });
        }
        guard.active_by_hwnd.retain(|h, _| live_hwnds.contains(h));

        // Promote non-foreground visible windows on non-foreground monitors to VisibleOtherMonitor
        let fg_mon = next_windows
            .iter()
            .find(|w| w.is_foreground)
            .map(|w| w.monitor_id.clone());
        if let Some(ref fm) = fg_mon {
            for w in &mut next_windows {
                if !w.is_foreground && w.visibility == WindowVisibility::VisibleBackground && &w.monitor_id != fm {
                    w.visibility = WindowVisibility::VisibleOtherMonitor;
                }
            }
        }

        // Update continuous per-app lifetime / session / foreground / visibility durations
        // WITHOUT resetting durations when focus shifts across apps or monitors!
        let dt = if guard.last_tick_ms > 0 {
            (ts - guard.last_tick_ms).clamp(0, 60_000)
        } else {
            0
        };
        guard.last_tick_ms = ts;

        let mut live_by_app: HashMap<String, Vec<&TrackedWindow>> = HashMap::new();
        for w in &next_windows {
            live_by_app.entry(w.app_id.clone()).or_default().push(w);
        }

        // First decay running state on exited apps (preserving previous_session_ms safely)
        for (aid, rec) in guard.app_durations.iter_mut() {
            if !live_by_app.contains_key(aid) && rec.is_running {
                rec.is_running = false;
                rec.window_count = 0;
                rec.previous_session_ms = rec.session_duration_ms;
                rec.last_deactivated_ms = ts;
            }
        }
        for (aid, wins) in &live_by_app {
            let first = wins[0];
            let earliest_start = wins
                .iter()
                .map(|w| w.process_start_ms)
                .filter(|&s| s > 0)
                .min()
                .unwrap_or(ts);
            let any_fg = wins.iter().any(|w| w.is_foreground);
            let any_vis = wins.iter().any(|w| w.visibility != WindowVisibility::Minimized);
            let rec = guard
                .app_durations
                .entry(aid.clone())
                .or_insert_with(|| PublicAppDuration {
                    app_id: aid.clone(),
                    display_name: first.display_name.clone(),
                    category: first.category.clone(),
                    app_session_id: format!("appsess_{}_{ts}", aid),
                    process_start_ms: earliest_start,
                    process_lifetime_ms: (ts - earliest_start).max(0),
                    session_start_ms: ts,
                    session_duration_ms: 0,
                    previous_session_ms: 0,
                    foreground_duration_ms: 0,
                    visible_duration_ms: 0,
                    last_activated_ms: if any_fg { ts } else { 0 },
                    last_deactivated_ms: 0,
                    last_interaction_ms: if any_fg { ts } else { 0 },
                    window_count: wins.len(),
                    is_running: true,
                });
            // Fresh session ONLY when process was previously NOT running (never on focus switch!)
            if !rec.is_running {
                rec.is_running = true;
                rec.app_session_id = format!("appsess_{}_{ts}", aid);
                rec.process_start_ms = earliest_start;
                rec.session_start_ms = ts;
                rec.session_duration_ms = 0;
            }
            rec.display_name = first.display_name.clone();
            rec.category = first.category.clone();
            rec.window_count = wins.len();
            let start_ms = match (rec.process_start_ms > 0, earliest_start > 0) {
                (true, true) => rec.process_start_ms.min(earliest_start),
                (true, false) => rec.process_start_ms,
                (false, true) => earliest_start,
                (false, false) => rec.session_start_ms,
            };
            rec.process_start_ms = start_ms;
            rec.process_lifetime_ms = (ts - start_ms).max(0);
            rec.session_duration_ms = (ts - rec.session_start_ms).max(0);
            if any_vis {
                rec.visible_duration_ms += dt;
            }
            if any_fg {
                rec.foreground_duration_ms += dt;
                rec.last_activated_ms = ts;
                rec.last_interaction_ms = ts;
            }
        }
        // Attach real continuous durations onto emitted lifecycle events & snapshot
        let mut events = diff_workspace_events(
            &guard.prev_monitors,
            &monitors,
            &guard.prev_windows,
            &next_windows,
            ts,
        );
        for ev in &mut events {
            if let Some(rec) = guard.app_durations.get(&ev.app_id) {
                ev.app_session_id = rec.app_session_id.clone();
                ev.process_lifetime_ms = rec.process_lifetime_ms;
                ev.foreground_duration_ms = rec.foreground_duration_ms;
            }
        }
        if !events.is_empty() {
            guard.recent_events.extend(events.iter().cloned());
            if guard.recent_events.len() > 200 {
                let drop_n = guard.recent_events.len() - 200;
                guard.recent_events.drain(0..drop_n);
            }
        }

        let latency = t0.elapsed().as_millis().min(u32::MAX as u128) as u32;
        let mut public = build_public_snapshot(monitors.clone(), &next_windows, latency, ts, trigger.as_str());
        let mut durs: Vec<PublicAppDuration> = guard
            .app_durations
            .values()
            .filter(|r| r.is_running || r.foreground_duration_ms > 0)
            .cloned()
            .collect();
        durs.sort_by(|a, b| b.foreground_duration_ms.cmp(&a.foreground_duration_ms));
        durs.truncate(32);
        public.app_durations = durs;

        // Periodic bounded persistence (every 30 s)
        if ts - guard.last_persist_ms >= 30_000 {
            save_continuity_map(guard.continuity_path.as_deref(), &guard.app_durations);
            guard.last_persist_ms = ts;
        }

        guard.prev_monitors = monitors;
        guard.prev_windows = next_windows;
        guard.last_public = public.clone();
        (public, events)
    }

    pub fn cached_snapshot(&self) -> PublicWorkspaceSnapshot {
        self.inner.lock().unwrap().last_public.clone()
    }

    pub fn recent_events(&self, limit: usize) -> Vec<WorkspaceLifecycleEvent> {
        let g = self.inner.lock().unwrap();
        let cap = limit.clamp(1, 200);
        g.recent_events.iter().rev().take(cap).cloned().collect()
    }
}

#[allow(dead_code)]
struct RawWindow {
    hwnd: u64,
    pid: u32,
    process_start_ms: i64,
    exe_name: String,
    exe_path: String,
    window_class: String,
    window_title: String,
    monitor_id: String,
    bounds: [i32; 4],
    minimized: bool,
    is_foreground: bool,
    is_fullscreen: bool,
    fg_kind: ForegroundKind,
}

#[cfg(windows)]
pub fn enumerate_monitors_native() -> Vec<MonitorDescriptor> {
    use windows::core::PCWSTR;
    use windows::Win32::Foundation::{BOOL, LPARAM, RECT};
    use windows::Win32::Graphics::Gdi::{
        EnumDisplayMonitors, EnumDisplaySettingsW, GetMonitorInfoW, DEVMODEW,
        ENUM_CURRENT_SETTINGS, HDC, HMONITOR, MONITORINFOEXW,
    };
    use windows::Win32::UI::HiDpi::{GetDpiForMonitor, MDT_EFFECTIVE_DPI};

    unsafe extern "system" fn cb(
        hmon: HMONITOR,
        _hdc: HDC,
        _rect: *mut RECT,
        data: LPARAM,
    ) -> BOOL {
        let list = &mut *(data.0 as *mut Vec<MonitorDescriptor>);
        let mut mi = MONITORINFOEXW::default();
        mi.monitorInfo.cbSize = std::mem::size_of::<MONITORINFOEXW>() as u32;
        if !GetMonitorInfoW(hmon, &mut mi.monitorInfo).as_bool() {
            return BOOL(1);
        }
        let end = mi
            .szDevice
            .iter()
            .position(|&c| c == 0)
            .unwrap_or(mi.szDevice.len());
        let dev_name = String::from_utf16_lossy(&mi.szDevice[..end]);
        let r = mi.monitorInfo.rcMonitor;
        let w = mi.monitorInfo.rcWork;
        let primary = (mi.monitorInfo.dwFlags & 1) != 0;

        let mut dpi_x: u32 = 96;
        let mut dpi_y: u32 = 96;
        let scale = if GetDpiForMonitor(hmon, MDT_EFFECTIVE_DPI, &mut dpi_x, &mut dpi_y).is_ok() && dpi_x > 0 {
            (dpi_x as f64) / 96.0
        } else {
            1.0
        };

        let mut dm = DEVMODEW::default();
        dm.dmSize = std::mem::size_of::<DEVMODEW>() as u16;
        let (refresh_hz, rotation_deg) = if EnumDisplaySettingsW(
            PCWSTR(mi.szDevice.as_ptr()),
            ENUM_CURRENT_SETTINGS,
            &mut dm,
        )
        .as_bool()
        {
            let rot = match unsafe { dm.Anonymous1.Anonymous2.dmDisplayOrientation.0 } {
                1 => 90,
                2 => 180,
                3 => 270,
                _ => 0,
            };
            (dm.dmDisplayFrequency, rot)
        } else {
            (0, 0)
        };

        let mon_id = normalize_monitor_id(&dev_name, r.left, r.top, r.right - r.left, r.bottom - r.top);
        let idx = list.len() + 1;
        list.push(MonitorDescriptor {
            monitor_id: mon_id,
            label: if primary { format!("Monitor {idx} (Primary)") } else { format!("Monitor {idx}") },
            device_name: dev_name,
            primary,
            x: r.left,
            y: r.top,
            width: r.right - r.left,
            height: r.bottom - r.top,
            work_x: w.left,
            work_y: w.top,
            work_w: w.right - w.left,
            work_h: w.bottom - w.top,
            scale_factor: scale,
            refresh_hz,
            rotation_deg,
        });
        BOOL(1)
    }

    let mut out: Vec<MonitorDescriptor> = Vec::new();
    unsafe {
        let _ = EnumDisplayMonitors(HDC::default(), None, Some(cb), LPARAM(&mut out as *mut _ as isize));
    }
    // Keep stable ordering: primary first, then left-to-right, top-to-bottom
    out.sort_by(|a, b| (!a.primary).cmp(&(!b.primary)).then(a.x.cmp(&b.x)).then(a.y.cmp(&b.y)));
    for (i, m) in out.iter_mut().enumerate() {
        m.label = if m.primary {
            format!("Monitor {} (Primary)", i + 1)
        } else {
            format!("Monitor {}", i + 1)
        };
    }
    out
}

#[cfg(not(windows))]
pub fn enumerate_monitors_native() -> Vec<MonitorDescriptor> {
    Vec::new()
}

#[cfg(windows)]
fn is_system_shell_class(cls: &str) -> bool {
    matches!(
        cls,
        "Progman"
            | "WorkerW"
            | "Shell_TrayWnd"
            | "Shell_SecondaryTrayWnd"
            | "Windows.UI.Core.CoreWindow"
            | "NotifyIconOverflowWindow"
            | "TopLevelWindowForOverflowXamlIsland"
            | "MultitaskingViewFrame"
            | "ForegroundStaging"
    )
}

#[cfg(windows)]
fn enumerate_windows_native(monitors: &[MonitorDescriptor]) -> Vec<RawWindow> {
    use windows::core::PWSTR;
    use windows::Win32::Foundation::{BOOL, CloseHandle, HWND, LPARAM, RECT};
    use windows::Win32::Graphics::Dwm::{DwmGetWindowAttribute, DWMWA_CLOAKED};
    use windows::Win32::Graphics::Gdi::{GetMonitorInfoW, MonitorFromWindow, MONITORINFOEXW, MONITOR_DEFAULTTONEAREST};
    use windows::Win32::System::Threading::{
        OpenProcess, QueryFullProcessImageNameW, PROCESS_NAME_FORMAT, PROCESS_QUERY_LIMITED_INFORMATION,
    };
    use windows::Win32::UI::WindowsAndMessaging::{
        EnumWindows, GetClassNameW, GetForegroundWindow, GetWindowLongPtrW, GetWindowRect,
        GetWindowTextW, GetWindowThreadProcessId, IsIconic, IsWindowVisible, GWL_EXSTYLE,
        GWL_STYLE, WS_CAPTION, WS_EX_TOOLWINDOW,
    };

    struct Ctx<'a> {
        fg_hwnd: isize,
        self_pid: u32,
        monitors: &'a [MonitorDescriptor],
        out: Vec<RawWindow>,
        exe_cache: HashMap<u32, (String, String, i64)>,
    }

    unsafe extern "system" fn cb(hwnd: HWND, data: LPARAM) -> BOOL {
        let ctx = &mut *(data.0 as *mut Ctx<'_>);
        if ctx.out.len() >= 120 || !IsWindowVisible(hwnd).as_bool() {
            return BOOL(1);
        }
        let ex_style = GetWindowLongPtrW(hwnd, GWL_EXSTYLE) as u32;
        if (ex_style & WS_EX_TOOLWINDOW.0) != 0 {
            return BOOL(1);
        }
        // Skip DWM-cloaked windows (suspended UWP apps & windows on other virtual desktops)
        let mut cloaked: u32 = 0;
        let _ = DwmGetWindowAttribute(
            hwnd,
            DWMWA_CLOAKED,
            &mut cloaked as *mut _ as *mut std::ffi::c_void,
            std::mem::size_of::<u32>() as u32,
        );
        if cloaked != 0 {
            return BOOL(1);
        }

        let mut pid: u32 = 0;
        let _ = GetWindowThreadProcessId(hwnd, Some(&mut pid));
        if pid == 0 || pid == ctx.self_pid {
            return BOOL(1);
        }

        let mut cls_buf = [0u16; 128];
        let cls_len = GetClassNameW(hwnd, &mut cls_buf);
        let window_class = if cls_len > 0 {
            String::from_utf16_lossy(&cls_buf[..cls_len as usize])
        } else {
            String::new()
        };
        if is_system_shell_class(&window_class) {
            return BOOL(1);
        }

        let minimized = IsIconic(hwnd).as_bool();
        let mut rect = RECT::default();
        let has_rect = GetWindowRect(hwnd, &mut rect).is_ok();
        let win_w = rect.right - rect.left;
        let win_h = rect.bottom - rect.top;
        // Skip invisible 0x0 helper windows (unless minimized, which Windows places at -32000)
        if !minimized && (!has_rect || win_w < 80 || win_h < 60) {
            return BOOL(1);
        }

        let mut title_buf = [0u16; 256];
        let tlen = GetWindowTextW(hwnd, &mut title_buf);
        let window_title = if tlen > 0 {
            String::from_utf16_lossy(&title_buf[..tlen as usize]).trim().to_string()
        } else {
            String::new()
        };
        if window_title.is_empty() && !minimized {
            return BOOL(1);
        }

        let (exe_name, exe_path, process_start_ms) = ctx.exe_cache.entry(pid).or_insert_with(|| {
            let mut path = String::new();
            let mut name = String::new();
            let mut start_ms = 0i64;
            if let Ok(ph) = OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, false, pid) {
                let mut buf = [0u16; 512];
                let mut len = buf.len() as u32;
                if QueryFullProcessImageNameW(ph, PROCESS_NAME_FORMAT(0), PWSTR(buf.as_mut_ptr()), &mut len).is_ok() {
                    path = String::from_utf16_lossy(&buf[..len as usize]);
                    if let Some(n) = std::path::Path::new(&path).file_name().and_then(|s| s.to_str()) {
                        name = n.to_lowercase();
                    }
                }
                let mut creation = windows::Win32::Foundation::FILETIME::default();
                let mut exit = windows::Win32::Foundation::FILETIME::default();
                let mut kernel = windows::Win32::Foundation::FILETIME::default();
                let mut user = windows::Win32::Foundation::FILETIME::default();
                if windows::Win32::System::Threading::GetProcessTimes(
                    ph,
                    &mut creation,
                    &mut exit,
                    &mut kernel,
                    &mut user,
                )
                .is_ok()
                {
                    let ft_100ns = ((creation.dwHighDateTime as u64) << 32) | (creation.dwLowDateTime as u64);
                    // Windows FILETIME epoch (1601-01-01) -> Unix epoch (1970-01-01) = 11644473600s
                    const EPOCH_DIFF_100NS: u64 = 116_444_736_000_000_000;
                    if ft_100ns > EPOCH_DIFF_100NS {
                        start_ms = ((ft_100ns - EPOCH_DIFF_100NS) / 10_000) as i64;
                    }
                }
                let _ = CloseHandle(ph);
            }
            (name, path, start_ms)
        }).clone();
        if exe_name.is_empty() {
            return BOOL(1);
        }

        let hmon = MonitorFromWindow(hwnd, MONITOR_DEFAULTTONEAREST);
        let mut mi = MONITORINFOEXW::default();
        mi.monitorInfo.cbSize = std::mem::size_of::<MONITORINFOEXW>() as u32;
        let (monitor_id, mon_w, mon_h, mon_top) = if GetMonitorInfoW(hmon, &mut mi.monitorInfo).as_bool() {
            let end = mi.szDevice.iter().position(|&c| c == 0).unwrap_or(mi.szDevice.len());
            let dev = String::from_utf16_lossy(&mi.szDevice[..end]);
            let mr = mi.monitorInfo.rcMonitor;
            let mw = (mr.right - mr.left).max(1);
            let mh = (mr.bottom - mr.top).max(1);
            let id = ctx
                .monitors
                .iter()
                .find(|m| m.device_name == dev)
                .map(|m| m.monitor_id.clone())
                .unwrap_or_else(|| normalize_monitor_id(&dev, mr.left, mr.top, mw, mh));
            (id, mw, mh, mr.top)
        } else {
            (String::new(), 1920, 1080, 0)
        };

        let style = GetWindowLongPtrW(hwnd, GWL_STYLE) as u32;
        let has_caption = (style & WS_CAPTION.0) == WS_CAPTION.0;
        let is_fullscreen = !minimized
            && has_rect
            && win_w >= mon_w - 4
            && win_h >= mon_h - 4
            && rect.top <= mon_top + 4
            && !has_caption;

        let is_foreground = hwnd.0 as isize == ctx.fg_hwnd;
        ctx.out.push(RawWindow {
            hwnd: hwnd.0 as u64,
            pid,
            process_start_ms,
            exe_name,
            exe_path,
            window_class,
            window_title,
            monitor_id,
            bounds: [rect.left, rect.top, rect.right, rect.bottom],
            minimized,
            is_foreground,
            is_fullscreen,
            fg_kind: if is_fullscreen {
                ForegroundKind::BorderlessFullscreen
            } else {
                ForegroundKind::NormalApp
            },
        });
        BOOL(1)
    }

    let mut ctx = Ctx {
        fg_hwnd: unsafe { GetForegroundWindow().0 as isize },
        self_pid: std::process::id(),
        monitors,
        out: Vec::new(),
        exe_cache: HashMap::new(),
    };
    unsafe {
        let _ = EnumWindows(Some(cb), LPARAM(&mut ctx as *mut _ as isize));
    }
    ctx.out
}

#[cfg(not(windows))]
fn enumerate_windows_native(_monitors: &[MonitorDescriptor]) -> Vec<RawWindow> {
    Vec::new()
}

/// Spawn a lightweight native Windows event-hook thread (`SetWinEventHook` + `WM_DISPLAYCHANGE`)
/// pushing debounced wakeups onto a bounded `SyncSender` (never blocks, cleanly unhooked on exit).
#[cfg(windows)]
pub fn spawn_workspace_event_listener() -> Receiver<WorkspaceTrigger> {
    use std::sync::OnceLock;
    use windows::Win32::Foundation::{HWND, LPARAM, LRESULT, WPARAM};
    use windows::Win32::UI::Accessibility::{SetWinEventHook, UnhookWinEvent, HWINEVENTHOOK};
    use windows::Win32::UI::WindowsAndMessaging::{
        CreateWindowExW, DefWindowProcW, DispatchMessageW, GetMessageW, RegisterClassW,
        TranslateMessage, EVENT_OBJECT_CREATE, EVENT_OBJECT_DESTROY, EVENT_OBJECT_LOCATIONCHANGE,
        EVENT_SYSTEM_FOREGROUND, EVENT_SYSTEM_MINIMIZEEND, EVENT_SYSTEM_MINIMIZESTART, MSG,
        OBJID_WINDOW, WINDOW_EX_STYLE, WINDOW_STYLE, WINEVENT_OUTOFCONTEXT, WINEVENT_SKIPOWNPROCESS,
        WM_DISPLAYCHANGE, WNDCLASSW,
    };

    static TX: OnceLock<SyncSender<WorkspaceTrigger>> = OnceLock::new();
    let (tx, rx) = mpsc::sync_channel::<WorkspaceTrigger>(64);
    let _ = TX.set(tx);

    unsafe extern "system" fn win_event_cb(
        _hook: HWINEVENTHOOK,
        event: u32,
        _hwnd: HWND,
        id_object: i32,
        id_child: i32,
        _event_thread: u32,
        _event_time: u32,
    ) {
        if id_object != OBJID_WINDOW.0 || id_child != 0 {
            return;
        }
        let trig = match event {
            EVENT_SYSTEM_FOREGROUND => WorkspaceTrigger::Foreground,
            EVENT_SYSTEM_MINIMIZESTART | EVENT_SYSTEM_MINIMIZEEND => WorkspaceTrigger::Minimize,
            EVENT_OBJECT_CREATE | EVENT_OBJECT_DESTROY => WorkspaceTrigger::WindowChange,
            EVENT_OBJECT_LOCATIONCHANGE => WorkspaceTrigger::LocationChange,
            _ => return,
        };
        if let Some(sender) = TX.get() {
            match sender.try_send(trig) {
                Ok(()) | Err(TrySendError::Full(_)) | Err(TrySendError::Disconnected(_)) => {}
            }
        }
    }

    unsafe extern "system" fn disp_wnd_proc(hwnd: HWND, msg: u32, wparam: WPARAM, lparam: LPARAM) -> LRESULT {
        if msg == WM_DISPLAYCHANGE {
            if let Some(sender) = TX.get() {
                let _ = sender.try_send(WorkspaceTrigger::DisplayChange);
            }
        }
        DefWindowProcW(hwnd, msg, wparam, lparam)
    }

    std::thread::spawn(move || unsafe {
        let flags = WINEVENT_OUTOFCONTEXT | WINEVENT_SKIPOWNPROCESS;
        let h1 = SetWinEventHook(EVENT_SYSTEM_FOREGROUND, EVENT_SYSTEM_FOREGROUND, None, Some(win_event_cb), 0, 0, flags);
        let h2 = SetWinEventHook(EVENT_SYSTEM_MINIMIZESTART, EVENT_SYSTEM_MINIMIZEEND, None, Some(win_event_cb), 0, 0, flags);
        let h3 = SetWinEventHook(EVENT_OBJECT_CREATE, EVENT_OBJECT_DESTROY, None, Some(win_event_cb), 0, 0, flags);
        let h4 = SetWinEventHook(EVENT_OBJECT_LOCATIONCHANGE, EVENT_OBJECT_LOCATIONCHANGE, None, Some(win_event_cb), 0, 0, flags);

        let class_name: Vec<u16> = "FridayWorkspaceDispWatcher\0".encode_utf16().collect();
        let wc = WNDCLASSW {
            lpfnWndProc: Some(disp_wnd_proc),
            lpszClassName: windows::core::PCWSTR(class_name.as_ptr()),
            ..Default::default()
        };
        let _ = RegisterClassW(&wc);
        let _msg_win = CreateWindowExW(
            WINDOW_EX_STYLE(0),
            windows::core::PCWSTR(class_name.as_ptr()),
            windows::core::PCWSTR(class_name.as_ptr()),
            WINDOW_STYLE(0),
            0, 0, 0, 0,
            None, None, None, None,
        );

        let mut msg = MSG::default();
        while GetMessageW(&mut msg, HWND(std::ptr::null_mut()), 0, 0).as_bool() {
            let _ = TranslateMessage(&msg);
            DispatchMessageW(&msg);
        }

        for h in [h1, h2, h3, h4] {
            if !h.0.is_null() {
                let _ = UnhookWinEvent(h);
            }
        }
    });

    rx
}

#[cfg(not(windows))]
pub fn spawn_workspace_event_listener() -> Receiver<WorkspaceTrigger> {
    let (_tx, rx) = mpsc::sync_channel::<WorkspaceTrigger>(1);
    rx
}

#[cfg(test)]
mod tests {
    use super::*;

    fn mk_mon(id: &str, x: i32, primary: bool) -> MonitorDescriptor {
        MonitorDescriptor {
            monitor_id: id.into(),
            label: if primary { "Monitor 1 (Primary)" } else { "Monitor 2" }.into(),
            device_name: format!(r"\\.\{id}"),
            primary,
            x,
            y: 0,
            width: 1920,
            height: 1080,
            work_x: x,
            work_y: 0,
            work_w: 1920,
            work_h: 1040,
            scale_factor: 1.0,
            refresh_hz: 60,
            rotation_deg: 0,
        }
    }

    fn mk_win(hwnd: u64, app_id: &str, name: &str, mon: &str, fg: bool, vis: WindowVisibility) -> TrackedWindow {
        TrackedWindow {
            hwnd,
            pid: hwnd as u32,
            process_instance_id: format!("{app_id}:{hwnd}:1000"),
            process_start_ms: 1000,
            app_id: app_id.into(),
            display_name: name.into(),
            category: "development".into(),
            role: "application".into(),
            window_class: "Chrome_WidgetWin_1".into(),
            monitor_id: mon.into(),
            monitor_label: if mon == "display1" { "Monitor 1 (Primary)" } else { "Monitor 2" }.into(),
            bounds: [0, 0, 1920, 1080],
            visibility: vis,
            is_foreground: fg,
            last_activated_ms: 1000,
            session_id: format!("s_{hwnd}"),
        }
    }

    #[test]
    fn keeps_secondary_monitor_vscode_visible_when_chrome_is_focused() {
        let m1 = mk_mon("display1", 0, true);
        let m2 = mk_mon("display2", 1920, false);
        let prev = vec![
            mk_win(1, "app_chrome", "Google Chrome", "display1", false, WindowVisibility::VisibleBackground),
            mk_win(2, "app_vscode", "Visual Studio Code", "display2", true, WindowVisibility::Foreground),
        ];
        let next = vec![
            mk_win(1, "app_chrome", "Google Chrome", "display1", true, WindowVisibility::Foreground),
            mk_win(2, "app_vscode", "Visual Studio Code", "display2", false, WindowVisibility::VisibleOtherMonitor),
        ];
        let evs = diff_workspace_events(&[m1.clone(), m2.clone()], &[m1.clone(), m2.clone()], &prev, &next, 5000);
        assert!(evs.iter().any(|e| e.event_type == "window_activated" && e.display_name == "Google Chrome"));
        assert!(evs.iter().any(|e| e.event_type == "foreground_changed" && e.display_name == "Google Chrome"));
        assert!(evs.iter().any(|e| e.event_type == "monitor_changed"));
        assert!(evs.iter().any(|e| e.event_type == "window_deactivated" && e.display_name == "Visual Studio Code"));
        assert!(!evs.iter().any(|e| e.event_type == "process_started"));
        assert!(!evs.iter().any(|e| e.event_type == "process_exited"));

        let pub_snap = build_public_snapshot(vec![m1, m2], &next, 2, 5000, "test");
        assert_eq!(pub_snap.focused_window.unwrap().display_name, "Google Chrome");
        assert_eq!(pub_snap.visible_other_monitors.len(), 1);
        assert_eq!(pub_snap.visible_other_monitors[0].display_name, "Visual Studio Code");
    }

    #[test]
    fn chrome_secondary_and_vscode_primary_and_multi_window_close() {
        let m1 = mk_mon("display1", 0, true);
        let m2 = mk_mon("display2", 1920, false);
        let mut w10 = mk_win(10, "app_vscode", "Visual Studio Code", "display1", true, WindowVisibility::Foreground);
        let mut w11 = mk_win(11, "app_vscode", "Visual Studio Code", "display1", false, WindowVisibility::VisibleBackground);
        // Same process_instance_id (multi-window VS Code)
        w10.process_instance_id = "app_vscode:999:5000".into();
        w11.process_instance_id = "app_vscode:999:5000".into();
        let prev = vec![
            w10.clone(),
            w11,
            mk_win(20, "app_chrome", "Google Chrome", "display2", false, WindowVisibility::VisibleOtherMonitor),
        ];
        // Close one of two VS Code windows -> emits window_destroyed, NEVER process_exited!
        let next = vec![
            w10,
            mk_win(20, "app_chrome", "Google Chrome", "display2", false, WindowVisibility::VisibleOtherMonitor),
        ];
        let evs = diff_workspace_events(&[m1.clone(), m2.clone()], &[m1, m2], &prev, &next, 6000);
        assert!(evs.iter().any(|e| e.event_type == "window_destroyed"));
        assert!(!evs.iter().any(|e| e.event_type == "process_exited"));
    }

    #[test]
    fn pid_reuse_with_new_creation_time_emits_exit_and_new_process_started() {
        let m1 = mk_mon("display1", 0, true);
        let mut old = mk_win(5, "app_spotify", "Spotify", "display1", false, WindowVisibility::VisibleBackground);
        old.pid = 4242;
        old.process_instance_id = "app_spotify:4242:1000".into();
        let mut restarted = old.clone();
        restarted.hwnd = 9;
        restarted.process_start_ms = 90_000;
        restarted.process_instance_id = "app_spotify:4242:90000".into();
        let evs = diff_workspace_events(&[m1.clone()], &[m1], &[old], &[restarted], 95_000);
        assert!(evs.iter().any(|e| e.event_type == "process_exited" && e.process_instance_id == "app_spotify:4242:1000"));
        assert!(evs.iter().any(|e| e.event_type == "process_started" && e.process_instance_id == "app_spotify:4242:90000"));
    }

    #[test]
    fn move_minimize_restore_display_disconnect_and_dedup() {
        let m1 = mk_mon("display1", 0, true);
        let m2 = mk_mon("display2", 1920, false);
        let w1 = mk_win(5, "app_chrome", "Google Chrome", "display1", true, WindowVisibility::Foreground);
        // Identical snapshot -> zero duplicate events
        assert!(diff_workspace_events(&[m1.clone()], &[m1.clone()], &[w1.clone()], &[w1.clone()], 100).is_empty());

        // Move across monitors + disconnect display2 -> window_moved, NOT process_started/exited
        let w1_moved = mk_win(5, "app_chrome", "Google Chrome", "display2", true, WindowVisibility::Foreground);
        let evs = diff_workspace_events(&[m1.clone(), m2.clone()], &[m1.clone()], &[w1.clone()], &[w1_moved.clone()], 200);
        assert!(evs.iter().any(|e| e.event_type == "display_topology_changed"));
        assert!(evs.iter().any(|e| e.event_type == "window_moved"));
        assert!(!evs.iter().any(|e| e.event_type == "process_exited"));
        assert!(!evs.iter().any(|e| e.event_type == "process_started"));

        // Minimize & restore
        let w1_min = mk_win(5, "app_chrome", "Google Chrome", "display1", false, WindowVisibility::Minimized);
        assert!(diff_workspace_events(&[m1.clone()], &[m1.clone()], &[w1.clone()], &[w1_min.clone()], 300).iter().any(|e| e.event_type == "window_minimized"));
        assert!(diff_workspace_events(&[m1.clone()], &[m1], &[w1_min], &[w1], 400).iter().any(|e| e.event_type == "window_restored"));
    }

    #[test]
    fn sanitize_never_leaks_exe_extensions() {
        assert_eq!(sanitize_user_facing_name("spotify.exe"), "spotify");
        assert_eq!(sanitize_user_facing_name(r"C:\Program Files\App\MyTool.EXE"), "MyTool");
        assert_eq!(sanitize_user_facing_name("Visual Studio Code"), "Visual Studio Code");
    }

    #[cfg(windows)]
    #[test]
    fn live_windows_monitor_and_window_enumeration_is_fast_and_clean() {
        let mon = WorkspaceMonitor::new();
        let (snap, evs) = mon.snapshot_now(&[], "", WorkspaceTrigger::PollRecovery);
        assert!(!snap.monitors.is_empty(), "Expected at least 1 real Windows monitor");
        if let Some(fw) = &snap.focused_window {
            assert!(!fw.display_name.to_ascii_lowercase().ends_with(".exe"));
            assert!(!fw.process_instance_id.is_empty(), "Expected PID+creation process_instance_id");
            assert!(fw.process_start_ms > 0, "Expected GetProcessTimes start_ms > 0");
        }
        // First snapshot must mark any emitted process_started events as initial baseline
        assert!(
            evs.iter().all(|e| e.event_type != "process_started" || e.is_initial_snapshot),
            "Baseline snapshot must set is_initial_snapshot=true"
        );
        // Sanity check continuous duration never overflows to epoch scale (e.g. > 10 years)
        for d in &snap.app_durations {
            assert!(
                d.process_lifetime_ms < 10 * 365 * 24 * 3600 * 1000i64,
                "Invalid process_lifetime_ms for {}: {}",
                d.display_name,
                d.process_lifetime_ms
            );
        }
        println!(
            "LIVE_WS monitors={} running_apps={} visible_other={} latency_ms={} baseline_events={}",
            snap.monitors.len(),
            snap.running_app_count,
            snap.visible_other_monitors.len(),
            snap.capture_latency_ms,
            evs.len()
        );
        assert!(snap.capture_latency_ms < 500, "Enumeration too slow: {}ms", snap.capture_latency_ms);
    }
}
