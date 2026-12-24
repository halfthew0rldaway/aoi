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
    pub hwnd: u64,
    pub monitor_id: String,
    pub prev_monitor_id: Option<String>,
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
            hwnd: 0,
            monitor_id: String::new(),
            prev_monitor_id: None,
            ts_ms,
        });
    }

    let prev_by_hwnd: HashMap<u64, &TrackedWindow> = prev_windows.iter().map(|w| (w.hwnd, w)).collect();
    let next_by_hwnd: HashMap<u64, &TrackedWindow> = next_windows.iter().map(|w| (w.hwnd, w)).collect();

    let prev_app_counts = count_apps(prev_windows);
    let next_app_counts = count_apps(next_windows);

    // 2. Launched windows / apps
    for w in next_windows {
        if !prev_by_hwnd.contains_key(&w.hwnd) {
            let is_first_for_app = prev_app_counts.get(&w.app_id).copied().unwrap_or(0) == 0;
            if is_first_for_app {
                events.push(WorkspaceLifecycleEvent {
                    event_id: format!("launch:{}:{ts_ms}", w.app_id),
                    event_type: "app_launched".to_string(),
                    app_id: w.app_id.clone(),
                    display_name: w.display_name.clone(),
                    hwnd: w.hwnd,
                    monitor_id: w.monitor_id.clone(),
                    prev_monitor_id: None,
                    ts_ms,
                });
            }
        } else if let Some(pw) = prev_by_hwnd.get(&w.hwnd) {
            // Monitor move (must NOT emit app_closed or focus greeting!)
            if pw.monitor_id != w.monitor_id {
                events.push(WorkspaceLifecycleEvent {
                    event_id: format!("move:{}:{}:{ts_ms}", w.hwnd, w.monitor_id),
                    event_type: "window_moved_monitor".to_string(),
                    app_id: w.app_id.clone(),
                    display_name: w.display_name.clone(),
                    hwnd: w.hwnd,
                    monitor_id: w.monitor_id.clone(),
                    prev_monitor_id: Some(pw.monitor_id.clone()),
                    ts_ms,
                });
            }
            // Minimize / Restore
            if pw.visibility != WindowVisibility::Minimized && w.visibility == WindowVisibility::Minimized {
                events.push(WorkspaceLifecycleEvent {
                    event_id: format!("min:{}:{ts_ms}", w.hwnd),
                    event_type: "app_minimized".to_string(),
                    app_id: w.app_id.clone(),
                    display_name: w.display_name.clone(),
                    hwnd: w.hwnd,
                    monitor_id: w.monitor_id.clone(),
                    prev_monitor_id: None,
                    ts_ms,
                });
            } else if pw.visibility == WindowVisibility::Minimized && w.visibility != WindowVisibility::Minimized {
                events.push(WorkspaceLifecycleEvent {
                    event_id: format!("restore:{}:{ts_ms}", w.hwnd),
                    event_type: "app_restored".to_string(),
                    app_id: w.app_id.clone(),
                    display_name: w.display_name.clone(),
                    hwnd: w.hwnd,
                    monitor_id: w.monitor_id.clone(),
                    prev_monitor_id: None,
                    ts_ms,
                });
            }
        }
    }

    // 3. Focus transitions (only when focused HWND actually changes)
    let prev_fg = prev_windows.iter().find(|w| w.is_foreground);
    let next_fg = next_windows.iter().find(|w| w.is_foreground);
    if prev_fg.map(|w| w.hwnd) != next_fg.map(|w| w.hwnd) {
        if let Some(pf) = prev_fg {
            events.push(WorkspaceLifecycleEvent {
                event_id: format!("away:{}:{ts_ms}", pf.hwnd),
                event_type: "app_switched_away".to_string(),
                app_id: pf.app_id.clone(),
                display_name: pf.display_name.clone(),
                hwnd: pf.hwnd,
                monitor_id: pf.monitor_id.clone(),
                prev_monitor_id: None,
                ts_ms,
            });
        }
        if let Some(nf) = next_fg {
            events.push(WorkspaceLifecycleEvent {
                event_id: format!("focus:{}:{ts_ms}", nf.hwnd),
                event_type: "app_focused".to_string(),
                app_id: nf.app_id.clone(),
                display_name: nf.display_name.clone(),
                hwnd: nf.hwnd,
                monitor_id: nf.monitor_id.clone(),
                prev_monitor_id: None,
                ts_ms,
            });
            if prev_fg.map(|w| w.app_id.as_str()) != Some(nf.app_id.as_str()) {
                events.push(WorkspaceLifecycleEvent {
                    event_id: format!("activate:{}:{ts_ms}", nf.app_id),
                    event_type: "app_activated".to_string(),
                    app_id: nf.app_id.clone(),
                    display_name: nf.display_name.clone(),
                    hwnd: nf.hwnd,
                    monitor_id: nf.monitor_id.clone(),
                    prev_monitor_id: None,
                    ts_ms,
                });
            }
        }
    }

    // 4. Closed apps (ONLY when the last window of an app exits — never on focus loss or multi-window close!)
    let mut closed_emitted: HashSet<String> = HashSet::new();
    for pw in prev_windows {
        if !next_by_hwnd.contains_key(&pw.hwnd)
            && next_app_counts.get(&pw.app_id).copied().unwrap_or(0) == 0
            && closed_emitted.insert(pw.app_id.clone())
        {
            events.push(WorkspaceLifecycleEvent {
                event_id: format!("close:{}:{ts_ms}", pw.app_id),
                event_type: "app_closed".to_string(),
                app_id: pw.app_id.clone(),
                display_name: pw.display_name.clone(),
                hwnd: pw.hwnd,
                monitor_id: pw.monitor_id.clone(),
                prev_monitor_id: None,
                ts_ms,
            });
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
        running_app_count,
        capture_latency_ms,
        captured_at_ms,
        trigger: trigger.to_string(),
    }
}

struct WorkspaceInner {
    resolver: AppIdentityResolver,
    prev_monitors: Vec<MonitorDescriptor>,
    prev_windows: Vec<TrackedWindow>,
    last_public: PublicWorkspaceSnapshot,
    recent_events: Vec<WorkspaceLifecycleEvent>,
    active_by_hwnd: HashMap<u64, (i64, String)>,
}

pub struct WorkspaceMonitor {
    inner: Mutex<WorkspaceInner>,
}

impl WorkspaceMonitor {
    pub fn new() -> Self {
        Self {
            inner: Mutex::new(WorkspaceInner {
                resolver: AppIdentityResolver::new(),
                prev_monitors: Vec::new(),
                prev_windows: Vec::new(),
                last_public: PublicWorkspaceSnapshot::default(),
                recent_events: Vec::new(),
                active_by_hwnd: HashMap::new(),
            }),
        }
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

            next_windows.push(TrackedWindow {
                hwnd: rw.hwnd,
                pid: rw.pid,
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

        let events = diff_workspace_events(
            &guard.prev_monitors,
            &monitors,
            &guard.prev_windows,
            &next_windows,
            ts,
        );
        if !events.is_empty() {
            guard.recent_events.extend(events.iter().cloned());
            if guard.recent_events.len() > 200 {
                let drop_n = guard.recent_events.len() - 200;
                guard.recent_events.drain(0..drop_n);
            }
        }

        let latency = t0.elapsed().as_millis().min(u32::MAX as u128) as u32;
        let public = build_public_snapshot(monitors.clone(), &next_windows, latency, ts, trigger.as_str());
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
        exe_cache: HashMap<u32, (String, String)>,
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

        let (exe_name, exe_path) = ctx.exe_cache.entry(pid).or_insert_with(|| {
            let mut path = String::new();
            let mut name = String::new();
            if let Ok(ph) = OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, false, pid) {
                let mut buf = [0u16; 512];
                let mut len = buf.len() as u32;
                if QueryFullProcessImageNameW(ph, PROCESS_NAME_FORMAT(0), PWSTR(buf.as_mut_ptr()), &mut len).is_ok() {
                    path = String::from_utf16_lossy(&buf[..len as usize]);
                    if let Some(n) = std::path::Path::new(&path).file_name().and_then(|s| s.to_str()) {
                        name = n.to_lowercase();
                    }
                }
                let _ = CloseHandle(ph);
            }
            (name, path)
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
        assert!(evs.iter().any(|e| e.event_type == "app_focused" && e.display_name == "Google Chrome"));
        assert!(evs.iter().any(|e| e.event_type == "app_switched_away" && e.display_name == "Visual Studio Code"));
        assert!(!evs.iter().any(|e| e.event_type == "app_closed"));

        let pub_snap = build_public_snapshot(vec![m1, m2], &next, 2, 5000, "test");
        assert_eq!(pub_snap.focused_window.unwrap().display_name, "Google Chrome");
        assert_eq!(pub_snap.visible_other_monitors.len(), 1);
        assert_eq!(pub_snap.visible_other_monitors[0].display_name, "Visual Studio Code");
    }

    #[test]
    fn chrome_secondary_and_vscode_primary_and_multi_window_close() {
        let m1 = mk_mon("display1", 0, true);
        let m2 = mk_mon("display2", 1920, false);
        let prev = vec![
            mk_win(10, "app_vscode", "Visual Studio Code", "display1", true, WindowVisibility::Foreground),
            mk_win(11, "app_vscode", "Visual Studio Code", "display1", false, WindowVisibility::VisibleBackground),
            mk_win(20, "app_chrome", "Google Chrome", "display2", false, WindowVisibility::VisibleOtherMonitor),
        ];
        // Close one of two VS Code windows -> MUST NOT emit app_closed!
        let next = vec![
            mk_win(10, "app_vscode", "Visual Studio Code", "display1", true, WindowVisibility::Foreground),
            mk_win(20, "app_chrome", "Google Chrome", "display2", false, WindowVisibility::VisibleOtherMonitor),
        ];
        let evs = diff_workspace_events(&[m1.clone(), m2.clone()], &[m1, m2], &prev, &next, 6000);
        assert!(!evs.iter().any(|e| e.event_type == "app_closed"));
    }

    #[test]
    fn move_minimize_restore_display_disconnect_and_dedup() {
        let m1 = mk_mon("display1", 0, true);
        let m2 = mk_mon("display2", 1920, false);
        let w1 = mk_win(5, "app_chrome", "Google Chrome", "display1", true, WindowVisibility::Foreground);
        // Identical snapshot -> zero duplicate events
        assert!(diff_workspace_events(&[m1.clone()], &[m1.clone()], &[w1.clone()], &[w1.clone()], 100).is_empty());

        // Move across monitors + disconnect display2
        let w1_moved = mk_win(5, "app_chrome", "Google Chrome", "display2", true, WindowVisibility::Foreground);
        let evs = diff_workspace_events(&[m1.clone(), m2.clone()], &[m1.clone()], &[w1.clone()], &[w1_moved.clone()], 200);
        assert!(evs.iter().any(|e| e.event_type == "display_topology_changed"));
        assert!(evs.iter().any(|e| e.event_type == "window_moved_monitor"));
        assert!(!evs.iter().any(|e| e.event_type == "app_closed"));

        // Minimize & restore
        let w1_min = mk_win(5, "app_chrome", "Google Chrome", "display1", false, WindowVisibility::Minimized);
        assert!(diff_workspace_events(&[m1.clone()], &[m1.clone()], &[w1.clone()], &[w1_min.clone()], 300).iter().any(|e| e.event_type == "app_minimized"));
        assert!(diff_workspace_events(&[m1.clone()], &[m1], &[w1_min], &[w1], 400).iter().any(|e| e.event_type == "app_restored"));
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
        let (snap, _) = mon.snapshot_now(&[], "", WorkspaceTrigger::PollRecovery);
        assert!(!snap.monitors.is_empty(), "Expected at least 1 real Windows monitor");
        if let Some(fw) = &snap.focused_window {
            assert!(!fw.display_name.to_ascii_lowercase().ends_with(".exe"));
        }
        assert!(snap.capture_latency_ms < 500, "Enumeration too slow: {}ms", snap.capture_latency_ms);
    }
}
