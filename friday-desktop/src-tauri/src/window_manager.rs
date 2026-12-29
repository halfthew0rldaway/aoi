//! Native Windows Multi-Monitor Manager, Window Control & In-Process UI Automation.
//!
//! Pure OS-native Win32 + COM `IUIAutomation` layer (zero PowerShell startup latency,
//! zero blind coordinate guessing for structured window operations, full mixed-DPI and
//! negative virtual-desktop coordinate support such as portrait monitors at negative Y).
//!
//! Precedence follows the UFO² hybrid execution hierarchy:
//! 1. App-specific APIs / COM (handled in `desktop_automation.rs` for Word/Spotify)
//! 2. Windows UI Automation (`inspect_ui_elements`, `click_ui_element`)
//! 3. Native Win32 window management (`manage_window`)
//! 4. Stale-geometry-guarded direct input (`dispatch_direct_input`, Direct Control only)

use crate::workspace_monitor::enumerate_monitors_native;
use serde::{Deserialize, Serialize};
use std::collections::HashMap;
use std::sync::{Mutex, OnceLock};
use std::time::Instant;

static PREV_WINDOW_STATE: OnceLock<Mutex<HashMap<isize, ([i32; 4], bool)>>> = OnceLock::new();

fn remember_window_state(hwnd: isize, bounds: [i32; 4], was_maximized: bool) {
    // Never overwrite previous good bounds with minimized Win32 (-32000,-32000) placeholders
    if bounds[0] <= -30000 || bounds[1] <= -30000 || bounds[2] <= 50 || bounds[3] <= 50 {
        return;
    }
    let map = PREV_WINDOW_STATE.get_or_init(|| Mutex::new(HashMap::new()));
    if let Ok(mut guard) = map.lock() {
        guard.insert(hwnd, (bounds, was_maximized));
    }
}

fn take_previous_window_state(hwnd: isize) -> Option<([i32; 4], bool)> {
    let map = PREV_WINDOW_STATE.get_or_init(|| Mutex::new(HashMap::new()));
    map.lock().ok().and_then(|mut g| g.remove(&hwnd))
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct VirtualDesktopBounds {
    pub x: i32,
    pub y: i32,
    pub width: i32,
    pub height: i32,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct DetailedMonitorInfo {
    pub index: usize,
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
    pub orientation: String, // "landscape" | "portrait"
    pub position_tags: Vec<String>,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct MonitorSummary {
    pub monitors: Vec<DetailedMonitorInfo>,
    pub virtual_desktop: VirtualDesktopBounds,
    pub primary_monitor_id: String,
    pub capture_latency_ms: u64,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct DetailedWindowInfo {
    pub hwnd: isize,
    pub pid: u32,
    pub exe_name: String,
    pub title: String,
    pub monitor_id: String,
    pub monitor_label: String,
    pub x: i32,
    pub y: i32,
    pub width: i32,
    pub height: i32,
    pub minimized: bool,
    pub maximized: bool,
    pub foreground: bool,
    pub rect_fingerprint: String,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct WindowActionResult {
    pub ok: bool,
    pub verified: bool,
    pub action: String,
    pub status: String,
    pub message: String,
    pub hwnd: Option<isize>,
    pub window_title: Option<String>,
    pub monitor_id: Option<String>,
    pub monitor_label: Option<String>,
    pub bounds: Option<[i32; 4]>,
    pub minimized: bool,
    pub maximized: bool,
    pub duration_ms: u64,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct UiElementInfo {
    pub name: String,
    pub control_type: String,
    pub automation_id: String,
    pub bounds: [i32; 4], // [x, y, w, h] physical desktop coords
    pub enabled: bool,
    pub focused: bool,
    pub is_password: bool,
    pub can_invoke: bool,
    pub can_value: bool,
    pub value_preview: Option<String>,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct UiInspectResult {
    pub ok: bool,
    pub hwnd: isize,
    pub window_title: String,
    pub rect_fingerprint: String,
    pub window_bounds: [i32; 4],
    pub element_count: usize,
    pub elements: Vec<UiElementInfo>,
    pub truncated: bool,
    pub duration_ms: u64,
    pub error: Option<String>,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct DirectInputRequest {
    pub action: String, // "click" | "double_click" | "right_click" | "move" | "drag" | "scroll" | "key_tap" | "hotkey" | "type_text"
    pub x: Option<i32>,
    pub y: Option<i32>,
    #[serde(default)]
    pub end_x: Option<i32>,
    #[serde(default)]
    pub end_y: Option<i32>,
    #[serde(default)]
    pub steps: Option<u32>,
    pub scroll_delta: Option<i32>,
    pub text: Option<String>,
    pub keys: Option<Vec<String>>,
    pub expected_hwnd: Option<isize>,
    pub expected_fingerprint: Option<String>,
    pub direct_control_authorized: bool,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct DirectInputResult {
    pub ok: bool,
    pub verified: bool,
    pub status: String,
    pub message: String,
    pub physical_x: Option<i32>,
    pub physical_y: Option<i32>,
    pub blocked_reason: Option<String>,
    pub duration_ms: u64,
}

use std::sync::atomic::{AtomicBool, Ordering};

#[derive(Debug, Clone)]
struct ActiveRustInputLease {
    owner: String,
    acquired_at: Instant,
    ttl_ms: u64,
}

static RUST_INPUT_LEASE: OnceLock<Mutex<Option<ActiveRustInputLease>>> = OnceLock::new();
static RUST_INPUT_CANCELLED: AtomicBool = AtomicBool::new(false);

fn rust_input_lease_slot() -> &'static Mutex<Option<ActiveRustInputLease>> {
    RUST_INPUT_LEASE.get_or_init(|| Mutex::new(None))
}

/// Immediately cancel any in-flight native Rust input sequence (e.g., on voice barge-in or Escape).
pub fn cancel_active_input_lease() {
    RUST_INPUT_CANCELLED.store(true, Ordering::SeqCst);
}

/// Check whether an active native Rust input/automation sequence has been cancelled.
pub fn is_active_input_lease_cancelled() -> bool {
    RUST_INPUT_CANCELLED.load(Ordering::SeqCst)
}

/// RAII input lease guard guaranteeing single automated input ownership and guaranteed release
/// of held mouse buttons / modifier keys on normal exit, error, user takeover, or panic!
pub struct RustInputLeaseGuard {
    owner: String,
    left_mouse_down: bool,
    held_vks: Vec<u16>,
}

impl RustInputLeaseGuard {
    pub fn try_acquire(owner: &str, ttl_ms: u64) -> Result<Self, String> {
        let mut slot = rust_input_lease_slot()
            .lock()
            .unwrap_or_else(|p| p.into_inner());
        let now = Instant::now();
        if let Some(cur) = slot.as_ref() {
            if now.duration_since(cur.acquired_at).as_millis() < cur.ttl_ms as u128 {
                return Err(format!("input_lease_busy:{}", cur.owner));
            }
        }
        RUST_INPUT_CANCELLED.store(false, Ordering::SeqCst);
        *slot = Some(ActiveRustInputLease {
            owner: owner.to_string(),
            acquired_at: now,
            ttl_ms: ttl_ms.max(1000),
        });
        Ok(Self {
            owner: owner.to_string(),
            left_mouse_down: false,
            held_vks: Vec::new(),
        })
    }

    pub fn is_cancelled(&self) -> bool {
        RUST_INPUT_CANCELLED.load(Ordering::SeqCst)
    }

    pub fn mark_left_down(&mut self, down: bool) {
        self.left_mouse_down = down;
    }

    pub fn track_held_vks(&mut self, vks: &[u16]) {
        self.held_vks.clear();
        self.held_vks.extend_from_slice(vks);
    }

    pub fn clear_held_vks(&mut self) {
        self.held_vks.clear();
    }
}

impl Drop for RustInputLeaseGuard {
    fn drop(&mut self) {
        #[cfg(windows)]
        {
            use windows::Win32::UI::Input::KeyboardAndMouse::{
                SendInput, INPUT, INPUT_0, INPUT_KEYBOARD, INPUT_MOUSE, KEYBDINPUT,
                KEYEVENTF_KEYUP, MOUSEEVENTF_LEFTUP, MOUSEINPUT, VIRTUAL_KEY,
            };
            if self.left_mouse_down {
                let up = [INPUT {
                    r#type: INPUT_MOUSE,
                    Anonymous: INPUT_0 {
                        mi: MOUSEINPUT {
                            dwFlags: MOUSEEVENTF_LEFTUP,
                            ..Default::default()
                        },
                    },
                }];
                let _ = unsafe { SendInput(&up, std::mem::size_of::<INPUT>() as i32) };
                self.left_mouse_down = false;
            }
            if !self.held_vks.is_empty() {
                let ups: Vec<INPUT> = self
                    .held_vks
                    .iter()
                    .rev()
                    .map(|vk| INPUT {
                        r#type: INPUT_KEYBOARD,
                        Anonymous: INPUT_0 {
                            ki: KEYBDINPUT {
                                wVk: VIRTUAL_KEY(*vk),
                                dwFlags: KEYEVENTF_KEYUP,
                                ..Default::default()
                            },
                        },
                    })
                    .collect();
                let _ = unsafe { SendInput(&ups, std::mem::size_of::<INPUT>() as i32) };
                self.held_vks.clear();
            }
        }
        if let Ok(mut slot) = rust_input_lease_slot().lock() {
            if slot.as_ref().map(|c| c.owner.as_str()) == Some(self.owner.as_str()) {
                *slot = None;
            }
        }
    }
}

pub fn make_rect_fingerprint(hwnd: isize, x: i32, y: i32, w: i32, h: i32) -> String {
    format!("{hwnd}:{x},{y},{w}x{h}")
}

pub fn compute_virtual_desktop(monitors: &[DetailedMonitorInfo]) -> VirtualDesktopBounds {
    if monitors.is_empty() {
        return VirtualDesktopBounds {
            x: 0,
            y: 0,
            width: 1920,
            height: 1080,
        };
    }
    let min_x = monitors.iter().map(|m| m.x).min().unwrap_or(0);
    let min_y = monitors.iter().map(|m| m.y).min().unwrap_or(0);
    let max_x = monitors.iter().map(|m| m.x + m.width).max().unwrap_or(1920);
    let max_y = monitors.iter().map(|m| m.y + m.height).max().unwrap_or(1080);
    VirtualDesktopBounds {
        x: min_x,
        y: min_y,
        width: (max_x - min_x).max(1),
        height: (max_y - min_y).max(1),
    }
}

pub fn build_monitor_summary_from_descriptors(
    raw: Vec<crate::workspace_monitor::MonitorDescriptor>,
    capture_latency_ms: u64,
) -> MonitorSummary {
    let primary_cx = raw
        .iter()
        .find(|m| m.primary)
        .or_else(|| raw.first())
        .map(|m| m.x + m.width / 2)
        .unwrap_or(0);
    let primary_cy = raw
        .iter()
        .find(|m| m.primary)
        .or_else(|| raw.first())
        .map(|m| m.y + m.height / 2)
        .unwrap_or(0);

    let min_x = raw.iter().map(|m| m.x).min().unwrap_or(0);
    let max_x = raw.iter().map(|m| m.x + m.width).max().unwrap_or(0);

    let mut monitors: Vec<DetailedMonitorInfo> = raw
        .into_iter()
        .enumerate()
        .map(|(i, m)| {
            let mut tags = Vec::new();
            if m.primary {
                tags.push("primary".to_string());
            } else {
                tags.push("secondary".to_string());
            }
            let cx = m.x + m.width / 2;
            let cy = m.y + m.height / 2;
            if m.x == min_x && raw_len_gt_one(min_x, max_x, m.width) {
                tags.push("left".to_string());
            } else if cx < primary_cx {
                tags.push("left".to_string());
            }
            if m.x + m.width == max_x && raw_len_gt_one(min_x, max_x, m.width) {
                tags.push("right".to_string());
            } else if cx > primary_cx {
                tags.push("right".to_string());
            }
            if cy < primary_cy - 200 {
                tags.push("above".to_string());
            } else if cy > primary_cy + 200 {
                tags.push("below".to_string());
            }
            let orientation = if m.height > m.width {
                "portrait".to_string()
            } else {
                "landscape".to_string()
            };
            tags.push(orientation.clone());
            DetailedMonitorInfo {
                index: i,
                monitor_id: m.monitor_id,
                label: if m.primary {
                    format!("Display {} — Primary", i + 1)
                } else {
                    format!("Display {}", i + 1)
                },
                device_name: m.device_name,
                primary: m.primary,
                x: m.x,
                y: m.y,
                width: m.width,
                height: m.height,
                work_x: m.work_x,
                work_y: m.work_y,
                work_w: m.work_w,
                work_h: m.work_h,
                scale_factor: m.scale_factor,
                refresh_hz: m.refresh_hz,
                rotation_deg: m.rotation_deg,
                orientation,
                position_tags: tags,
            }
        })
        .collect();

    // Ensure clean uniqueness when two monitors share same bounds edge
    if monitors.len() == 1 {
        monitors[0].position_tags.retain(|t| t != "left" && t != "right");
    }

    let virtual_desktop = compute_virtual_desktop(&monitors);
    let primary_monitor_id = monitors
        .iter()
        .find(|m| m.primary)
        .or_else(|| monitors.first())
        .map(|m| m.monitor_id.clone())
        .unwrap_or_default();

    MonitorSummary {
        monitors,
        virtual_desktop,
        primary_monitor_id,
        capture_latency_ms,
    }
}

fn raw_len_gt_one(min_x: i32, max_x: i32, width: i32) -> bool {
    (max_x - min_x) > width
}

pub fn list_monitors_detailed() -> MonitorSummary {
    let t0 = Instant::now();
    let raw = enumerate_monitors_native();
    build_monitor_summary_from_descriptors(raw, t0.elapsed().as_millis() as u64)
}

/// Resolve natural monitor selectors ("primary", "display 2", "other", "left", "right",
/// "portrait", exact monitor_id or device_name) using actual physical desktop arrangement.
pub fn resolve_monitor_selector<'a>(
    monitors: &'a [DetailedMonitorInfo],
    query: &str,
) -> Option<&'a DetailedMonitorInfo> {
    if monitors.is_empty() {
        return None;
    }
    let q = query.trim().to_ascii_lowercase();
    if q.is_empty() || matches!(q.as_str(), "primary" | "main" | "main display" | "primary display" | "display 1" | "monitor 1" | "screen 1" | "first") {
        return monitors.iter().find(|m| m.primary).or_else(|| monitors.first());
    }
    // Exact ID or device name
    if let Some(m) = monitors
        .iter()
        .find(|m| m.monitor_id.eq_ignore_ascii_case(&q) || m.device_name.eq_ignore_ascii_case(&q))
    {
        return Some(m);
    }
    // Relative keywords
    if matches!(q.as_str(), "second" | "secondary" | "other" | "other screen" | "other monitor" | "display 2" | "monitor 2" | "screen 2" | "2") {
        return monitors
            .iter()
            .find(|m| !m.primary)
            .or_else(|| monitors.get(1))
            .or_else(|| monitors.first());
    }
    if matches!(q.as_str(), "third" | "display 3" | "monitor 3" | "screen 3" | "3") {
        return monitors.get(2);
    }
    if matches!(q.as_str(), "1") {
        return monitors.first();
    }
    for tag in ["left", "right", "above", "below", "portrait", "landscape"] {
        if q.contains(tag) {
            if let Some(m) = monitors.iter().find(|m| m.position_tags.iter().any(|t| t == tag)) {
                return Some(m);
            }
        }
    }
    // Numeric fallback ("display N" / "monitor N")
    let digits: String = q.chars().filter(|c| c.is_ascii_digit()).collect();
    if let Ok(num) = digits.parse::<usize>() {
        if num >= 1 && num <= monitors.len() {
            return monitors.get(num - 1);
        }
    }
    None
}

/// Compute target window rectangle inside a monitor's working area (supports negative origins).
pub fn compute_snap_rect(work_x: i32, work_y: i32, work_w: i32, work_h: i32, snap: &str) -> (i32, i32, i32, i32) {
    let hw = (work_w / 2).max(200);
    let hh = (work_h / 2).max(200);
    match snap.trim().to_ascii_lowercase().as_str() {
        "left" | "left_half" => (work_x, work_y, hw, work_h),
        "right" | "right_half" => (work_x + hw, work_y, work_w - hw, work_h),
        "top" | "top_half" => (work_x, work_y, work_w, hh),
        "bottom" | "bottom_half" => (work_x, work_y + hh, work_w, work_h - hh),
        "top_left" => (work_x, work_y, hw, hh),
        "top_right" => (work_x + hw, work_y, work_w - hw, hh),
        "bottom_left" => (work_x, work_y + hh, hw, work_h - hh),
        "bottom_right" => (work_x + hw, work_y + hh, work_w - hw, work_h - hh),
        "center" => {
            let cw = ((work_w as f64) * 0.78).round() as i32;
            let ch = ((work_h as f64) * 0.80).round() as i32;
            (work_x + (work_w - cw) / 2, work_y + (work_h - ch) / 2, cw, ch)
        }
        _ => (work_x, work_y, work_w, work_h),
    }
}

fn find_monitor_for_rect<'a>(
    monitors: &'a [DetailedMonitorInfo],
    x: i32,
    y: i32,
    w: i32,
    h: i32,
) -> Option<&'a DetailedMonitorInfo> {
    let cx = x + w / 2;
    let cy = y + h / 2;
    monitors
        .iter()
        .find(|m| cx >= m.x && cx < m.x + m.width && cy >= m.y && cy < m.y + m.height)
        .or_else(|| {
            monitors.iter().max_by_key(|m| {
                let ix = (x + w).min(m.x + m.width) - x.max(m.x);
                let iy = (y + h).min(m.y + m.height) - y.max(m.y);
                if ix > 0 && iy > 0 { (ix as i64) * (iy as i64) } else { 0 }
            })
        })
        .or_else(|| monitors.first())
}

#[cfg(windows)]
pub fn list_windows_detailed() -> Vec<DetailedWindowInfo> {
    use crate::local_actions::enumerate_visible_windows;
    use windows::Win32::Foundation::{HWND, RECT};
    use windows::Win32::UI::WindowsAndMessaging::{GetForegroundWindow, GetWindowRect, IsIconic, IsZoomed};

    let mon_summary = list_monitors_detailed();
    let fg_hwnd = unsafe { GetForegroundWindow().0 as isize };
    let base = enumerate_visible_windows();
    let mut out = Vec::with_capacity(base.len());
    for w in base {
        let hwnd = HWND(w.hwnd as *mut _);
        let mut rect = RECT::default();
        let has_rect = unsafe { GetWindowRect(hwnd, &mut rect).is_ok() };
        let (x, y, rw, rh) = if has_rect {
            (rect.left, rect.top, (rect.right - rect.left).max(0), (rect.bottom - rect.top).max(0))
        } else {
            (0, 0, 0, 0)
        };
        let mon = find_monitor_for_rect(&mon_summary.monitors, x, y, rw, rh);
        let minimized = unsafe { IsIconic(hwnd).as_bool() };
        let maximized = unsafe { IsZoomed(hwnd).as_bool() };
        out.push(DetailedWindowInfo {
            hwnd: w.hwnd,
            pid: w.pid,
            exe_name: w.exe_name,
            title: w.title,
            monitor_id: mon.map(|m| m.monitor_id.clone()).unwrap_or_default(),
            monitor_label: mon.map(|m| m.label.clone()).unwrap_or_else(|| "Unknown Display".to_string()),
            x,
            y,
            width: rw,
            height: rh,
            minimized,
            maximized,
            foreground: w.hwnd == fg_hwnd,
            rect_fingerprint: make_rect_fingerprint(w.hwnd, x, y, rw, rh),
        });
    }
    out
}

#[cfg(not(windows))]
pub fn list_windows_detailed() -> Vec<DetailedWindowInfo> {
    Vec::new()
}

fn find_target_window(
    windows: &[DetailedWindowInfo],
    hwnd_opt: Option<isize>,
    query_opt: Option<&str>,
) -> Option<DetailedWindowInfo> {
    if let Some(h) = hwnd_opt {
        if let Some(found) = windows.iter().find(|w| w.hwnd == h) {
            return Some(found.clone());
        }
    }
    let q = query_opt.unwrap_or("").trim().to_ascii_lowercase();
    if q.is_empty() || matches!(q.as_str(), "active" | "foreground" | "current" | "this" | "this window") {
        return windows.iter().find(|w| w.foreground).cloned();
    }
    // Exact exe match > exe substring > title substring
    windows
        .iter()
        .find(|w| w.exe_name.eq_ignore_ascii_case(&q))
        .or_else(|| windows.iter().find(|w| w.exe_name.to_ascii_lowercase().contains(&q)))
        .or_else(|| windows.iter().find(|w| w.title.to_ascii_lowercase().contains(&q)))
        .cloned()
}

#[cfg(windows)]
pub(crate) fn force_foreground_window(hwnd: windows::Win32::Foundation::HWND) -> bool {
    use windows::Win32::System::Threading::{AttachThreadInput, GetCurrentThreadId};
    use windows::Win32::UI::WindowsAndMessaging::{
        BringWindowToTop, GetForegroundWindow, GetWindowThreadProcessId, IsIconic,
        SetForegroundWindow, ShowWindow, SW_RESTORE,
    };
    unsafe {
        if IsIconic(hwnd).as_bool() {
            let _ = ShowWindow(hwnd, SW_RESTORE);
        }
        let fg = GetForegroundWindow();
        let fg_tid = GetWindowThreadProcessId(fg, None);
        let target_tid = GetWindowThreadProcessId(hwnd, None);
        let cur_tid = GetCurrentThreadId();
        let attached_fg = fg_tid != 0 && fg_tid != cur_tid && AttachThreadInput(cur_tid, fg_tid, true).as_bool();
        let attached_t = target_tid != 0 && target_tid != cur_tid && target_tid != fg_tid && AttachThreadInput(cur_tid, target_tid, true).as_bool();
        let _ = BringWindowToTop(hwnd);
        let ok = SetForegroundWindow(hwnd).as_bool();
        if attached_t {
            let _ = AttachThreadInput(cur_tid, target_tid, false);
        }
        if attached_fg {
            let _ = AttachThreadInput(cur_tid, fg_tid, false);
        }
        ok || GetForegroundWindow() == hwnd
    }
}

/// Wake Chromium/CEF/Electron accessibility providers (Chrome, Edge, Spotify, Discord)
/// before querying `IUIAutomation::ElementFromHandle`. Without `WM_GETOBJECT` with
/// `OBJID_CLIENT (-4)`, CEF windows frequently expose only the shallow frame shell.
#[cfg(windows)]
pub(crate) fn wake_cef_accessibility(hwnd: windows::Win32::Foundation::HWND) {
    use windows::Win32::Foundation::{LPARAM, WPARAM};
    use windows::Win32::UI::WindowsAndMessaging::{
        SendMessageTimeoutW, SMTO_ABORTIFHUNG, WM_GETOBJECT,
    };
    unsafe {
        let mut out: usize = 0;
        let _ = SendMessageTimeoutW(
            hwnd,
            WM_GETOBJECT,
            WPARAM(0),
            LPARAM(-4),
            SMTO_ABORTIFHUNG,
            500,
            Some(&mut out),
        );
    }
}

/// Send an ordered keyboard chord (press all in order, release in reverse) under the
/// RAII `RustInputLeaseGuard` so modifiers are guaranteed to be released on exit/panic.
#[cfg(windows)]
pub(crate) fn send_hotkey_keys(raw_keys: &[String]) -> Result<(), String> {
    use windows::Win32::UI::Input::KeyboardAndMouse::{
        SendInput, INPUT, INPUT_0, INPUT_KEYBOARD, KEYBDINPUT, KEYEVENTF_KEYUP, VIRTUAL_KEY,
    };
    if crate::win_native::is_workstation_locked() {
        return Err("Workstation is locked — keyboard input blocked.".to_string());
    }
    let mut vks = Vec::with_capacity(raw_keys.len());
    for k in raw_keys {
        if let Some(vk) = key_name_to_vk(k) {
            vks.push(vk);
        } else {
            return Err(format!("Unsupported key name '{k}'."));
        }
    }
    if vks.is_empty() {
        return Err("No keys specified.".to_string());
    }
    let mut lease = RustInputLeaseGuard::try_acquire("native_hotkey", 5_000)?;
    let mut inputs = Vec::with_capacity(vks.len() * 2);
    for vk in &vks {
        inputs.push(INPUT {
            r#type: INPUT_KEYBOARD,
            Anonymous: INPUT_0 {
                ki: KEYBDINPUT {
                    wVk: VIRTUAL_KEY(*vk),
                    ..Default::default()
                },
            },
        });
    }
    for vk in vks.iter().rev() {
        inputs.push(INPUT {
            r#type: INPUT_KEYBOARD,
            Anonymous: INPUT_0 {
                ki: KEYBDINPUT {
                    wVk: VIRTUAL_KEY(*vk),
                    dwFlags: KEYEVENTF_KEYUP,
                    ..Default::default()
                },
            },
        });
    }
    lease.track_held_vks(&vks);
    let sent = unsafe { SendInput(&inputs, std::mem::size_of::<INPUT>() as i32) };
    let ok = sent == inputs.len() as u32;
    if ok {
        lease.clear_held_vks();
        Ok(())
    } else {
        Err("Windows blocked keyboard shortcut (target window may be elevated).".to_string())
    }
}

/// Perform a single guarded left click at physical desktop coordinates `(x, y)` inside
/// an already-verified target window.
#[cfg(windows)]
pub(crate) fn send_guarded_left_click(x: i32, y: i32) -> Result<(), String> {
    use windows::Win32::UI::Input::KeyboardAndMouse::{
        SendInput, INPUT, INPUT_0, INPUT_MOUSE, MOUSEEVENTF_LEFTDOWN, MOUSEEVENTF_LEFTUP,
        MOUSEINPUT,
    };
    use windows::Win32::UI::WindowsAndMessaging::SetCursorPos;
    if crate::win_native::is_workstation_locked() {
        return Err("Workstation is locked — pointer input blocked.".to_string());
    }
    let mut lease = RustInputLeaseGuard::try_acquire("native_click", 4_000)?;
    if lease.is_cancelled() {
        return Err("Input lease cancelled.".to_string());
    }
    unsafe {
        let _ = SetCursorPos(x, y);
    }
    std::thread::sleep(std::time::Duration::from_millis(25));
    let inputs = [
        INPUT {
            r#type: INPUT_MOUSE,
            Anonymous: INPUT_0 {
                mi: MOUSEINPUT {
                    dwFlags: MOUSEEVENTF_LEFTDOWN,
                    ..Default::default()
                },
            },
        },
        INPUT {
            r#type: INPUT_MOUSE,
            Anonymous: INPUT_0 {
                mi: MOUSEINPUT {
                    dwFlags: MOUSEEVENTF_LEFTUP,
                    ..Default::default()
                },
            },
        },
    ];
    lease.mark_left_down(true);
    let sent = unsafe { SendInput(&inputs, std::mem::size_of::<INPUT>() as i32) };
    if sent == 2 {
        lease.mark_left_down(false);
        Ok(())
    } else {
        Err("Windows blocked mouse click (target window may be elevated).".to_string())
    }
}

#[allow(clippy::too_many_arguments)]
pub fn manage_window(
    hwnd_opt: Option<isize>,
    query_opt: Option<&str>,
    action: &str,
    target_monitor: Option<&str>,
    snap: Option<&str>,
    x: Option<i32>,
    y: Option<i32>,
    width: Option<i32>,
    height: Option<i32>,
) -> WindowActionResult {
    let t0 = Instant::now();
    let act = action.trim().to_ascii_lowercase();

    #[cfg(not(windows))]
    {
        let _ = (hwnd_opt, query_opt, target_monitor, snap, x, y, width, height);
        return WindowActionResult {
            ok: false,
            verified: false,
            action: act,
            status: "unsupported".to_string(),
            message: "Native window management is only supported on Windows.".to_string(),
            hwnd: None,
            window_title: None,
            monitor_id: None,
            monitor_label: None,
            bounds: None,
            minimized: false,
            maximized: false,
            duration_ms: t0.elapsed().as_millis() as u64,
        };
    }

    #[cfg(windows)]
    {
        use windows::Win32::Foundation::{HWND, LPARAM, RECT, WPARAM};
        use windows::Win32::UI::WindowsAndMessaging::{
            GetForegroundWindow, GetWindowRect, IsIconic, IsZoomed, PostMessageW, SetWindowPos,
            ShowWindow, SWP_NOZORDER, SW_MAXIMIZE, SW_MINIMIZE, SW_RESTORE, WM_CLOSE,
        };

        let windows = list_windows_detailed();
        let Some(target) = find_target_window(&windows, hwnd_opt, query_opt) else {
            return WindowActionResult {
                ok: false,
                verified: false,
                action: act,
                status: "not_found".to_string(),
                message: format!(
                    "Could not find an open window for '{}'.",
                    query_opt.unwrap_or("active window")
                ),
                hwnd: hwnd_opt,
                window_title: None,
                monitor_id: None,
                monitor_label: None,
                bounds: None,
                minimized: false,
                maximized: false,
                duration_ms: t0.elapsed().as_millis() as u64,
            };
        };

        let mon_summary = list_monitors_detailed();
        let hwnd = HWND(target.hwnd as *mut _);

        let (ok, verified, message) = match act.as_str() {
            "activate" | "focus" => {
                let focused = force_foreground_window(hwnd);
                std::thread::sleep(std::time::Duration::from_millis(60));
                let fg_now = unsafe { GetForegroundWindow() == hwnd };
                (
                    focused || fg_now,
                    fg_now,
                    if fg_now {
                        format!("Focused {}.", target.title)
                    } else {
                        format!("Brought {} forward (Windows kept focus on another prompt).", target.title)
                    },
                )
            }
            "maximize" => {
                let was_max_prev = unsafe { IsZoomed(hwnd).as_bool() };
                remember_window_state(target.hwnd, [target.x, target.y, target.width, target.height], was_max_prev);
                unsafe {
                    if let Some(m_q) = target_monitor {
                        if let Some(mon) = resolve_monitor_selector(&mon_summary.monitors, m_q) {
                            let _ = ShowWindow(hwnd, SW_RESTORE);
                            let (nx, ny, nw, nh) = compute_snap_rect(mon.work_x, mon.work_y, mon.work_w, mon.work_h, "center");
                            let _ = SetWindowPos(hwnd, None, nx, ny, nw, nh, SWP_NOZORDER);
                        }
                    }
                    let _ = ShowWindow(hwnd, SW_MAXIMIZE);
                }
                let _ = force_foreground_window(hwnd);
                std::thread::sleep(std::time::Duration::from_millis(80));
                let zoomed = unsafe { IsZoomed(hwnd).as_bool() };
                (
                    zoomed,
                    zoomed,
                    if zoomed {
                        format!("Maximized {}.", target.title)
                    } else {
                        format!("Sent maximize to {}, but it did not enter maximized state.", target.title)
                    },
                )
            }
            "minimize" => {
                unsafe { let _ = ShowWindow(hwnd, SW_MINIMIZE); }
                std::thread::sleep(std::time::Duration::from_millis(60));
                let min_now = unsafe { IsIconic(hwnd).as_bool() };
                (min_now, min_now, format!("Minimized {}.", target.title))
            }
            "restore" => {
                unsafe { let _ = ShowWindow(hwnd, SW_RESTORE); }
                std::thread::sleep(std::time::Duration::from_millis(60));
                let ok_r = unsafe { !IsIconic(hwnd).as_bool() && !IsZoomed(hwnd).as_bool() };
                (ok_r, ok_r, format!("Restored {}.", target.title))
            }
            "restore_previous" => {
                let Some(([px, py, pw, ph], prev_max)) = take_previous_window_state(target.hwnd) else {
                    return WindowActionResult {
                        ok: false,
                        verified: false,
                        action: act,
                        status: "no_previous_position".to_string(),
                        message: format!("No previous saved position recorded for {}.", target.title),
                        hwnd: Some(target.hwnd),
                        window_title: Some(target.title),
                        monitor_id: Some(target.monitor_id),
                        monitor_label: Some(target.monitor_label),
                        bounds: Some([target.x, target.y, target.width, target.height]),
                        minimized: target.minimized,
                        maximized: target.maximized,
                        duration_ms: t0.elapsed().as_millis() as u64,
                    };
                };
                unsafe {
                    if IsZoomed(hwnd).as_bool() || IsIconic(hwnd).as_bool() {
                        let _ = ShowWindow(hwnd, SW_RESTORE);
                    }
                    let _ = SetWindowPos(hwnd, None, px, py, pw, ph, SWP_NOZORDER);
                    if prev_max {
                        let _ = ShowWindow(hwnd, SW_MAXIMIZE);
                    }
                }
                let _ = force_foreground_window(hwnd);
                std::thread::sleep(std::time::Duration::from_millis(80));
                let mut r_after = RECT::default();
                let _ = unsafe { GetWindowRect(hwnd, &mut r_after) };
                let ok_pos = (r_after.left - px).abs() <= 24 && (r_after.top - py).abs() <= 24;
                (
                    ok_pos,
                    ok_pos,
                    if ok_pos {
                        format!("Restored {} to its previous position ({px},{py} {pw}×{ph}).", target.title)
                    } else {
                        format!("Attempted to restore {}, final bounds differed.", target.title)
                    },
                )
            }
            "move_to_monitor" | "snap" => {
                // Keep snap on the window's current monitor when target_monitor is omitted
                // instead of yanking Display 2 windows back onto the primary display!
                let dest_opt = if let Some(m_query) = target_monitor.filter(|s| !s.trim().is_empty()) {
                    resolve_monitor_selector(&mon_summary.monitors, m_query)
                } else if act == "snap" {
                    mon_summary
                        .monitors
                        .iter()
                        .find(|m| m.monitor_id == target.monitor_id)
                        .or_else(|| resolve_monitor_selector(&mon_summary.monitors, "primary"))
                } else {
                    resolve_monitor_selector(&mon_summary.monitors, "other")
                };
                let m_query = target_monitor.unwrap_or(if act == "snap" { "current" } else { "other" });
                let Some(dest_mon) = dest_opt else {
                    return WindowActionResult {
                        ok: false,
                        verified: false,
                        action: act,
                        status: "monitor_not_found".to_string(),
                        message: format!("Could not resolve display '{m_query}'."),
                        hwnd: Some(target.hwnd),
                        window_title: Some(target.title),
                        monitor_id: Some(target.monitor_id),
                        monitor_label: Some(target.monitor_label),
                        bounds: Some([target.x, target.y, target.width, target.height]),
                        minimized: target.minimized,
                        maximized: target.maximized,
                        duration_ms: t0.elapsed().as_millis() as u64,
                    };
                };
                let was_max = unsafe { IsZoomed(hwnd).as_bool() };
                remember_window_state(target.hwnd, [target.x, target.y, target.width, target.height], was_max);
                unsafe {
                    if was_max || IsIconic(hwnd).as_bool() {
                        let _ = ShowWindow(hwnd, SW_RESTORE);
                    }
                    let (nx, ny, nw, nh) = if let Some(s_mode) = snap {
                        compute_snap_rect(dest_mon.work_x, dest_mon.work_y, dest_mon.work_w, dest_mon.work_h, s_mode)
                    } else if was_max {
                        compute_snap_rect(dest_mon.work_x, dest_mon.work_y, dest_mon.work_w, dest_mon.work_h, "center")
                    } else {
                        let keep_w = target.width.clamp(420, dest_mon.work_w);
                        let keep_h = target.height.clamp(320, dest_mon.work_h);
                        let cx = dest_mon.work_x + (dest_mon.work_w - keep_w) / 2;
                        let cy = dest_mon.work_y + (dest_mon.work_h - keep_h) / 2;
                        (cx, cy, keep_w, keep_h)
                    };
                    let _ = SetWindowPos(hwnd, None, nx, ny, nw, nh, SWP_NOZORDER);
                    if was_max && snap.is_none() {
                        let _ = ShowWindow(hwnd, SW_MAXIMIZE);
                    }
                }
                let _ = force_foreground_window(hwnd);
                std::thread::sleep(std::time::Duration::from_millis(90));
                let mut r_after = RECT::default();
                let _ = unsafe { GetWindowRect(hwnd, &mut r_after) };
                let after_mon = find_monitor_for_rect(
                    &mon_summary.monitors,
                    r_after.left,
                    r_after.top,
                    r_after.right - r_after.left,
                    r_after.bottom - r_after.top,
                );
                let verified_mon = after_mon.map(|m| m.monitor_id == dest_mon.monitor_id).unwrap_or(false);
                let msg = if let Some(s_mode) = snap {
                    format!("Placed {} ({s_mode}) on {}.", target.title, dest_mon.label)
                } else {
                    format!("Moved {} to {}.", target.title, dest_mon.label)
                };
                (verified_mon, verified_mon, msg)
            }
            "resize" => {
                let mut r_cur = RECT::default();
                let _ = unsafe { GetWindowRect(hwnd, &mut r_cur) };
                let was_max_prev = unsafe { IsZoomed(hwnd).as_bool() };
                remember_window_state(
                    target.hwnd,
                    [r_cur.left, r_cur.top, r_cur.right - r_cur.left, r_cur.bottom - r_cur.top],
                    was_max_prev,
                );
                let nx = x.unwrap_or(r_cur.left);
                let ny = y.unwrap_or(r_cur.top);
                let nw = width.unwrap_or((r_cur.right - r_cur.left).max(320)).max(160);
                let nh = height.unwrap_or((r_cur.bottom - r_cur.top).max(240)).max(120);
                unsafe {
                    if IsZoomed(hwnd).as_bool() || IsIconic(hwnd).as_bool() {
                        let _ = ShowWindow(hwnd, SW_RESTORE);
                    }
                    let _ = SetWindowPos(hwnd, None, nx, ny, nw, nh, SWP_NOZORDER);
                }
                std::thread::sleep(std::time::Duration::from_millis(70));
                let mut r_after = RECT::default();
                let _ = unsafe { GetWindowRect(hwnd, &mut r_after) };
                let aw = r_after.right - r_after.left;
                let ah = r_after.bottom - r_after.top;
                let ok_sz = (aw - nw).abs() <= 40 && (ah - nh).abs() <= 40;
                (ok_sz, ok_sz, format!("Resized {} to {aw}×{ah}.", target.title))
            }
            "shrink" | "enlarge" => {
                let mut r_cur = RECT::default();
                let _ = unsafe { GetWindowRect(hwnd, &mut r_cur) };
                let was_max_prev = unsafe { IsZoomed(hwnd).as_bool() };
                let cur_w = (r_cur.right - r_cur.left).max(320);
                let cur_h = (r_cur.bottom - r_cur.top).max(240);
                remember_window_state(target.hwnd, [r_cur.left, r_cur.top, cur_w, cur_h], was_max_prev);
                let cur_mon = mon_summary
                    .monitors
                    .iter()
                    .find(|m| m.monitor_id == target.monitor_id)
                    .or_else(|| mon_summary.monitors.first());
                let (wx, wy, ww, wh) = cur_mon
                    .map(|m| (m.work_x, m.work_y, m.work_w, m.work_h))
                    .unwrap_or((0, 0, 1920, 1080));
                let (nw, nh) = if act == "shrink" {
                    let base_w = if was_max_prev { (ww as f32 * 0.72) as i32 } else { (cur_w as f32 * 0.78) as i32 };
                    let base_h = if was_max_prev { (wh as f32 * 0.72) as i32 } else { (cur_h as f32 * 0.78) as i32 };
                    (base_w.clamp(480, ww), base_h.clamp(340, wh))
                } else {
                    let base_w = (cur_w as f32 * 1.22) as i32;
                    let base_h = (cur_h as f32 * 1.22) as i32;
                    (base_w.clamp(480, ww), base_h.clamp(340, wh))
                };
                let nx = if was_max_prev {
                    wx + (ww - nw) / 2
                } else {
                    (r_cur.left + (cur_w - nw) / 2).clamp(wx, (wx + ww - nw).max(wx))
                };
                let ny = if was_max_prev {
                    wy + (wh - nh) / 2
                } else {
                    (r_cur.top + (cur_h - nh) / 2).clamp(wy, (wy + wh - nh).max(wy))
                };
                unsafe {
                    if was_max_prev || IsIconic(hwnd).as_bool() {
                        let _ = ShowWindow(hwnd, SW_RESTORE);
                    }
                    let _ = SetWindowPos(hwnd, None, nx, ny, nw, nh, SWP_NOZORDER);
                }
                std::thread::sleep(std::time::Duration::from_millis(70));
                let mut r_after = RECT::default();
                let _ = unsafe { GetWindowRect(hwnd, &mut r_after) };
                let aw = r_after.right - r_after.left;
                let ah = r_after.bottom - r_after.top;
                let ok_sz = (aw - nw).abs() <= 60 && (ah - nh).abs() <= 60;
                (
                    ok_sz,
                    ok_sz,
                    if act == "shrink" {
                        format!("Made {} smaller ({aw}×{ah}).", target.title)
                    } else {
                        format!("Made {} bigger ({aw}×{ah}).", target.title)
                    },
                )
            }
            "close" => {
                let sent = unsafe { PostMessageW(hwnd, WM_CLOSE, WPARAM(0), LPARAM(0)).is_ok() };
                (sent, sent, format!("Sent close request to {}.", target.title))
            }
            _ => {
                return WindowActionResult {
                    ok: false,
                    verified: false,
                    action: act.clone(),
                    status: "unsupported_action".to_string(),
                    message: format!("Unsupported window action '{act}'."),
                    hwnd: Some(target.hwnd),
                    window_title: Some(target.title),
                    monitor_id: Some(target.monitor_id),
                    monitor_label: Some(target.monitor_label),
                    bounds: Some([target.x, target.y, target.width, target.height]),
                    minimized: target.minimized,
                    maximized: target.maximized,
                    duration_ms: t0.elapsed().as_millis() as u64,
                };
            }
        };

        let mut rect = RECT::default();
        let _ = unsafe { GetWindowRect(hwnd, &mut rect) };
        let rw = (rect.right - rect.left).max(0);
        let rh = (rect.bottom - rect.top).max(0);
        let final_mon = find_monitor_for_rect(&mon_summary.monitors, rect.left, rect.top, rw, rh);
        let minimized = unsafe { IsIconic(hwnd).as_bool() };
        let maximized = unsafe { IsZoomed(hwnd).as_bool() };

        WindowActionResult {
            ok,
            verified,
            action: act,
            status: if verified { "verified".to_string() } else if ok { "completed".to_string() } else { "failed".to_string() },
            message,
            hwnd: Some(target.hwnd),
            window_title: Some(target.title),
            monitor_id: final_mon.map(|m| m.monitor_id.clone()),
            monitor_label: final_mon.map(|m| m.label.clone()),
            bounds: Some([rect.left, rect.top, rw, rh]),
            minimized,
            maximized,
            duration_ms: t0.elapsed().as_millis() as u64,
        }
    }
}

#[cfg(windows)]
fn uia_control_type_label(id: i32) -> &'static str {
    match id {
        50000 => "Button",
        50001 => "Calendar",
        50002 => "CheckBox",
        50003 => "ComboBox",
        50004 => "Edit",
        50005 => "Hyperlink",
        50006 => "Image",
        50007 => "ListItem",
        50008 => "List",
        50009 => "Menu",
        50010 => "MenuBar",
        50011 => "MenuItem",
        50012 => "ProgressBar",
        50013 => "RadioButton",
        50014 => "ScrollBar",
        50015 => "Slider",
        50016 => "Spinner",
        50017 => "StatusBar",
        50018 => "Tab",
        50019 => "TabItem",
        50020 => "Text",
        50021 => "ToolBar",
        50022 => "ToolTip",
        50023 => "Tree",
        50024 => "TreeItem",
        50025 => "Custom",
        50026 => "Group",
        50027 => "Thumb",
        50028 => "DataGrid",
        50029 => "DataItem",
        50030 => "Document",
        50032 => "Window",
        50033 => "Pane",
        _ => "Control",
    }
}

/// Inspect visible controls in a window using native in-process Rust COM `IUIAutomation`.
/// Strictly redacts password fields (`IsPassword == true`) and bounds tree traversal safely.
pub fn inspect_ui_elements(hwnd_opt: Option<isize>, query_opt: Option<&str>, max_nodes: usize) -> UiInspectResult {
    let t0 = Instant::now();
    let cap = max_nodes.clamp(10, 200);

    #[cfg(not(windows))]
    {
        let _ = (hwnd_opt, query_opt, cap);
        return UiInspectResult {
            ok: false,
            hwnd: 0,
            window_title: String::new(),
            rect_fingerprint: String::new(),
            window_bounds: [0, 0, 0, 0],
            element_count: 0,
            elements: vec![],
            truncated: false,
            duration_ms: t0.elapsed().as_millis() as u64,
            error: Some("UI Automation is only supported on Windows.".to_string()),
        };
    }

    #[cfg(windows)]
    {
        use std::collections::VecDeque;
        use windows::Win32::Foundation::HWND;
        use windows::Win32::System::Com::{
            CoCreateInstance, CoInitializeEx, CoUninitialize, CLSCTX_INPROC_SERVER, COINIT_MULTITHREADED,
        };
        use windows::Win32::UI::Accessibility::{
            CUIAutomation, IUIAutomation, IUIAutomationElement, IUIAutomationValuePattern,
            UIA_InvokePatternId, UIA_ValuePatternId,
        };
        use windows::core::Interface;

        let windows = list_windows_detailed();
        let Some(target) = find_target_window(&windows, hwnd_opt, query_opt) else {
            return UiInspectResult {
                ok: false,
                hwnd: 0,
                window_title: String::new(),
                rect_fingerprint: String::new(),
                window_bounds: [0, 0, 0, 0],
                element_count: 0,
                elements: vec![],
                truncated: false,
                duration_ms: t0.elapsed().as_millis() as u64,
                error: Some("No matching visible window found.".to_string()),
            };
        };

        let com_hr = unsafe { CoInitializeEx(None, COINIT_MULTITHREADED) };
        let should_uninit = com_hr.is_ok();

        let target_hwnd = HWND(target.hwnd as *mut _);
        wake_cef_accessibility(target_hwnd);

        let res = (|| -> Result<(Vec<UiElementInfo>, bool), String> {
            let uia: IUIAutomation = unsafe { CoCreateInstance(&CUIAutomation, None, CLSCTX_INPROC_SERVER) }
                .map_err(|e| format!("CoCreateInstance(CUIAutomation) failed: {e}"))?;
            let root: IUIAutomationElement = unsafe { uia.ElementFromHandle(target_hwnd) }
                .map_err(|e| format!("ElementFromHandle failed: {e}"))?;
            let walker = unsafe { uia.ControlViewWalker() }
                .map_err(|e| format!("ControlViewWalker failed: {e}"))?;

            let mut elements = Vec::new();
            let mut queue: VecDeque<(IUIAutomationElement, u32)> = VecDeque::new();
            queue.push_back((root, 0));
            let mut visited = 0usize;
            let mut truncated = false;

            while let Some((el, depth)) = queue.pop_front() {
                if elements.len() >= cap || visited >= 450 {
                    truncated = true;
                    break;
                }
                visited += 1;

                let name = unsafe { el.CurrentName().map(|b| b.to_string()).unwrap_or_default() };
                let auto_id = unsafe { el.CurrentAutomationId().map(|b| b.to_string()).unwrap_or_default() };
                let ctype_id = unsafe { el.CurrentControlType().map(|c| c.0).unwrap_or(0) };
                let is_pwd = unsafe { el.CurrentIsPassword().map(|b| b.as_bool()).unwrap_or(false) };
                let enabled = unsafe { el.CurrentIsEnabled().map(|b| b.as_bool()).unwrap_or(true) };
                let focused = unsafe { el.CurrentHasKeyboardFocus().map(|b| b.as_bool()).unwrap_or(false) };
                let rect = unsafe { el.CurrentBoundingRectangle().unwrap_or_default() };
                let rw = (rect.right - rect.left).max(0);
                let rh = (rect.bottom - rect.top).max(0);

                let can_invoke = unsafe { el.GetCurrentPattern(UIA_InvokePatternId).is_ok() };
                let val_pat: Option<IUIAutomationValuePattern> = if is_pwd {
                    None
                } else {
                    unsafe {
                        el.GetCurrentPattern(UIA_ValuePatternId)
                            .ok()
                            .and_then(|u| u.cast::<IUIAutomationValuePattern>().ok())
                    }
                };
                let can_value = val_pat.is_some();
                let value_preview = if is_pwd {
                    None
                } else {
                    val_pat.and_then(|vp| {
                        unsafe { vp.CurrentValue().ok() }
                            .map(|b| b.to_string())
                            .filter(|s| !s.is_empty())
                            .map(|s| s.chars().take(120).collect())
                    })
                };

                let interesting = matches!(
                    ctype_id,
                    50000 | 50002 | 50003 | 50004 | 50005 | 50007 | 50011 | 50013 | 50015 | 50018 | 50019 | 50020 | 50030
                );
                if depth > 0 && interesting && (!name.is_empty() || !auto_id.is_empty() || can_invoke || can_value) && rw > 0 && rh > 0 {
                    elements.push(UiElementInfo {
                        name: name.chars().take(100).collect(),
                        control_type: uia_control_type_label(ctype_id).to_string(),
                        automation_id: auto_id.chars().take(80).collect(),
                        bounds: [rect.left, rect.top, rw, rh],
                        enabled,
                        focused,
                        is_password: is_pwd,
                        can_invoke,
                        can_value,
                        value_preview,
                    });
                }

                if depth < 8 {
                    let mut child_opt = unsafe { walker.GetFirstChildElement(&el).ok() };
                    let mut siblings = 0u32;
                    while let Some(child) = child_opt {
                        if siblings >= 48 {
                            truncated = true;
                            break;
                        }
                        siblings += 1;
                        let next_opt = unsafe { walker.GetNextSiblingElement(&child).ok() };
                        queue.push_back((child, depth + 1));
                        child_opt = next_opt;
                    }
                }
            }
            Ok((elements, truncated))
        })();

        if should_uninit {
            unsafe { CoUninitialize() };
        }

        match res {
            Ok((elements, truncated)) => UiInspectResult {
                ok: true,
                hwnd: target.hwnd,
                window_title: target.title,
                rect_fingerprint: target.rect_fingerprint,
                window_bounds: [target.x, target.y, target.width, target.height],
                element_count: elements.len(),
                elements,
                truncated,
                duration_ms: t0.elapsed().as_millis() as u64,
                error: None,
            },
            Err(err) => UiInspectResult {
                ok: false,
                hwnd: target.hwnd,
                window_title: target.title,
                rect_fingerprint: target.rect_fingerprint,
                window_bounds: [target.x, target.y, target.width, target.height],
                element_count: 0,
                elements: vec![],
                truncated: false,
                duration_ms: t0.elapsed().as_millis() as u64,
                error: Some(err),
            },
        }
    }
}

/// Click a UI Automation element via `InvokePattern` first (coordinate-free), falling back
/// to a fresh-geometry-validated click ONLY if `expected_fingerprint` still matches.
pub fn click_ui_element(
    hwnd_opt: Option<isize>,
    query_opt: Option<&str>,
    element_name_or_id: &str,
    expected_fingerprint: Option<&str>,
    direct_control_authorized: bool,
) -> DirectInputResult {
    let t0 = Instant::now();
    let needle = element_name_or_id.trim().to_ascii_lowercase();
    if needle.is_empty() {
        return DirectInputResult {
            ok: false,
            verified: false,
            status: "invalid_target".to_string(),
            message: "No UI element name or automation ID provided.".to_string(),
            physical_x: None,
            physical_y: None,
            blocked_reason: None,
            duration_ms: t0.elapsed().as_millis() as u64,
        };
    }

    #[cfg(not(windows))]
    {
        let _ = (hwnd_opt, query_opt, expected_fingerprint);
        return DirectInputResult {
            ok: false,
            verified: false,
            status: "unsupported".to_string(),
            message: "UI element clicking is only supported on Windows.".to_string(),
            physical_x: None,
            physical_y: None,
            blocked_reason: None,
            duration_ms: t0.elapsed().as_millis() as u64,
        };
    }

    #[cfg(windows)]
    {
        use std::collections::VecDeque;
        use windows::core::Interface;
        use windows::Win32::Foundation::HWND;
        use windows::Win32::System::Com::{
            CoCreateInstance, CoInitializeEx, CoUninitialize, CLSCTX_INPROC_SERVER, COINIT_MULTITHREADED,
        };
        use windows::Win32::UI::Accessibility::{
            CUIAutomation, IUIAutomation, IUIAutomationElement, IUIAutomationInvokePattern,
            UIA_InvokePatternId,
        };

        let windows = list_windows_detailed();
        let Some(target) = find_target_window(&windows, hwnd_opt, query_opt) else {
            return DirectInputResult {
                ok: false,
                verified: false,
                status: "window_not_found".to_string(),
                message: "Target window is not open.".to_string(),
                physical_x: None,
                physical_y: None,
                blocked_reason: None,
                duration_ms: t0.elapsed().as_millis() as u64,
            };
        };

        if let Some(fp) = expected_fingerprint {
            if !fp.is_empty() && fp != target.rect_fingerprint {
                return DirectInputResult {
                    ok: false,
                    verified: false,
                    status: "stale_geometry".to_string(),
                    message: "Target window moved or resized before click — aborted stale interaction.".to_string(),
                    physical_x: None,
                    physical_y: None,
                    blocked_reason: Some("stale_window_rect".to_string()),
                    duration_ms: t0.elapsed().as_millis() as u64,
                };
            }
        }

        let com_hr = unsafe { CoInitializeEx(None, COINIT_MULTITHREADED) };
        let should_uninit = com_hr.is_ok();
        let mut fallback_center: Option<(i32, i32)> = None;
        let mut invoked_name: Option<String> = None;

        let target_hwnd = HWND(target.hwnd as *mut _);
        wake_cef_accessibility(target_hwnd);

        let uia_res = (|| -> Result<bool, String> {
            let uia: IUIAutomation = unsafe { CoCreateInstance(&CUIAutomation, None, CLSCTX_INPROC_SERVER) }
                .map_err(|e| e.to_string())?;
            let root = unsafe { uia.ElementFromHandle(target_hwnd) }
                .map_err(|e| e.to_string())?;
            let walker = unsafe { uia.ControlViewWalker() }.map_err(|e| e.to_string())?;
            let mut q: VecDeque<(IUIAutomationElement, u32)> = VecDeque::new();
            q.push_back((root, 0));
            let mut visited = 0usize;
            while let Some((el, depth)) = q.pop_front() {
                if visited >= 450 {
                    break;
                }
                visited += 1;
                let name = unsafe { el.CurrentName().map(|b| b.to_string()).unwrap_or_default() };
                let auto_id = unsafe { el.CurrentAutomationId().map(|b| b.to_string()).unwrap_or_default() };
                let is_pwd = unsafe { el.CurrentIsPassword().map(|b| b.as_bool()).unwrap_or(false) };
                if !is_pwd && (auto_id.eq_ignore_ascii_case(&needle) || name.to_ascii_lowercase().contains(&needle)) && depth > 0 {
                    if let Ok(pat_unk) = unsafe { el.GetCurrentPattern(UIA_InvokePatternId) } {
                        if let Ok(inv) = pat_unk.cast::<IUIAutomationInvokePattern>() {
                            if unsafe { inv.Invoke().is_ok() } {
                                invoked_name = Some(if name.is_empty() { auto_id } else { name });
                                return Ok(true);
                            }
                        }
                    }
                    if fallback_center.is_none() {
                        if let Ok(rect) = unsafe { el.CurrentBoundingRectangle() } {
                            if rect.right > rect.left && rect.bottom > rect.top {
                                fallback_center = Some(((rect.left + rect.right) / 2, (rect.top + rect.bottom) / 2));
                                invoked_name = Some(if name.is_empty() { auto_id } else { name });
                            }
                        }
                    }
                }
                if depth < 8 {
                    let mut child_opt = unsafe { walker.GetFirstChildElement(&el).ok() };
                    while let Some(child) = child_opt {
                        let next_opt = unsafe { walker.GetNextSiblingElement(&child).ok() };
                        q.push_back((child, depth + 1));
                        child_opt = next_opt;
                    }
                }
            }
            Ok(false)
        })();

        if should_uninit {
            unsafe { CoUninitialize() };
        }

        if matches!(uia_res, Ok(true)) {
            return DirectInputResult {
                ok: true,
                verified: true,
                status: "invoked_uia".to_string(),
                message: format!("Clicked '{}' via UI Automation.", invoked_name.unwrap_or_else(|| element_name_or_id.to_string())),
                physical_x: None,
                physical_y: None,
                blocked_reason: None,
                duration_ms: t0.elapsed().as_millis() as u64,
            };
        }

        if let Some((cx, cy)) = fallback_center {
            if !direct_control_authorized {
                return DirectInputResult {
                    ok: false,
                    verified: false,
                    status: "blocked_unauthorized".to_string(),
                    message: "Coordinate click fallback blocked — switch to Direct Control mode to click non-invokable controls.".to_string(),
                    physical_x: Some(cx),
                    physical_y: Some(cy),
                    blocked_reason: Some("observe_mode_active".to_string()),
                    duration_ms: t0.elapsed().as_millis() as u64,
                };
            }
            let _ = force_foreground_window(HWND(target.hwnd as *mut _));
            let res = dispatch_direct_input(DirectInputRequest {
                action: "click".to_string(),
                x: Some(cx),
                y: Some(cy),
                end_x: None,
                end_y: None,
                steps: None,
                scroll_delta: None,
                text: None,
                keys: None,
                expected_hwnd: Some(target.hwnd),
                expected_fingerprint: Some(target.rect_fingerprint),
                direct_control_authorized,
            });
            return DirectInputResult {
                message: if res.ok {
                    format!("Clicked '{}' at ({cx}, {cy}).", invoked_name.unwrap_or_else(|| element_name_or_id.to_string()))
                } else {
                    res.message
                },
                ..res
            };
        }

        DirectInputResult {
            ok: false,
            verified: false,
            status: "element_not_found".to_string(),
            message: format!("Could not find UI element '{element_name_or_id}' in {}.", target.title),
            physical_x: None,
            physical_y: None,
            blocked_reason: None,
            duration_ms: t0.elapsed().as_millis() as u64,
        }
    }
}

#[cfg(windows)]
fn key_name_to_vk(key: &str) -> Option<u16> {
    let k = key.trim().to_ascii_lowercase();
    let vk = match k.as_str() {
        "ctrl" | "control" => 0x11,
        "alt" | "menu" => 0x12,
        "shift" => 0x10,
        "win" | "meta" | "super" => 0x5B,
        "enter" | "return" => 0x0D,
        "esc" | "escape" => 0x1B,
        "tab" => 0x09,
        "space" => 0x20,
        "backspace" => 0x08,
        "delete" | "del" => 0x2E,
        "up" | "arrowup" => 0x26,
        "down" | "arrowdown" => 0x28,
        "left" | "arrowleft" => 0x25,
        "right" | "arrowright" => 0x27,
        "home" => 0x24,
        "end" => 0x23,
        "pageup" => 0x21,
        "pagedown" => 0x22,
        "f1" => 0x70, "f2" => 0x71, "f3" => 0x72, "f4" => 0x73,
        "f5" => 0x74, "f6" => 0x75, "f7" => 0x76, "f8" => 0x77,
        "f9" => 0x78, "f10" => 0x79, "f11" => 0x7A, "f12" => 0x7B,
        s if s.len() == 1 => {
            let ch = s.as_bytes()[0];
            if ch.is_ascii_alphanumeric() {
                ch.to_ascii_uppercase() as u16
            } else {
                return None;
            }
        }
        _ => return None,
    };
    Some(vk)
}

/// Dispatch direct mouse/keyboard input on the Windows desktop.
/// Enforces explicit Direct Control authorization, lock-screen blocking, and stale-geometry validation.
pub fn dispatch_direct_input(req: DirectInputRequest) -> DirectInputResult {
    let t0 = Instant::now();
    if !req.direct_control_authorized {
        return DirectInputResult {
            ok: false,
            verified: false,
            status: "blocked_unauthorized".to_string(),
            message: "Input forwarding blocked — switch to Direct Control mode to interact.".to_string(),
            physical_x: req.x,
            physical_y: req.y,
            blocked_reason: Some("observe_mode_active".to_string()),
            duration_ms: t0.elapsed().as_millis() as u64,
        };
    }

    if crate::win_native::is_workstation_locked() {
        return DirectInputResult {
            ok: false,
            verified: false,
            status: "blocked_secure_desktop".to_string(),
            message: "Windows lock screen or secure desktop is active — input blocked.".to_string(),
            physical_x: req.x,
            physical_y: req.y,
            blocked_reason: Some("secure_desktop".to_string()),
            duration_ms: t0.elapsed().as_millis() as u64,
        };
    }

    let mut lease = match RustInputLeaseGuard::try_acquire(&format!("direct_input:{}", req.action), 12_000) {
        Ok(g) => g,
        Err(reason) => {
            return DirectInputResult {
                ok: false,
                verified: false,
                status: "blocked_ownership".to_string(),
                message: "Another desktop action currently holds the input lease.".to_string(),
                physical_x: req.x,
                physical_y: req.y,
                blocked_reason: Some(reason),
                duration_ms: t0.elapsed().as_millis() as u64,
            };
        }
    };

    #[cfg(not(windows))]
    {
        return DirectInputResult {
            ok: false,
            verified: false,
            status: "unsupported".to_string(),
            message: "Direct input is only supported on Windows.".to_string(),
            physical_x: req.x,
            physical_y: req.y,
            blocked_reason: None,
            duration_ms: t0.elapsed().as_millis() as u64,
        };
    }

    #[cfg(windows)]
    {
        use windows::Win32::Foundation::{HWND, RECT};
        use windows::Win32::UI::Input::KeyboardAndMouse::{
            SendInput, INPUT, INPUT_0, INPUT_KEYBOARD, INPUT_MOUSE, KEYBDINPUT,
            KEYEVENTF_KEYUP, MOUSEEVENTF_LEFTDOWN, MOUSEEVENTF_LEFTUP,
            MOUSEEVENTF_RIGHTDOWN, MOUSEEVENTF_RIGHTUP, MOUSEEVENTF_WHEEL, MOUSEINPUT, VIRTUAL_KEY,
        };
        use windows::Win32::UI::WindowsAndMessaging::{GetWindowRect, SetCursorPos};

        if let (Some(hwnd_raw), Some(expected_fp)) = (req.expected_hwnd, req.expected_fingerprint.as_deref()) {
            if !expected_fp.is_empty() {
                let mut r = RECT::default();
                let ok_r = unsafe { GetWindowRect(HWND(hwnd_raw as *mut _), &mut r).is_ok() };
                let cur_fp = if ok_r {
                    make_rect_fingerprint(hwnd_raw, r.left, r.top, r.right - r.left, r.bottom - r.top)
                } else {
                    String::new()
                };
                if cur_fp != expected_fp {
                    return DirectInputResult {
                        ok: false,
                        verified: false,
                        status: "stale_geometry".to_string(),
                        message: "Screen geometry changed before input — aborted stale action.".to_string(),
                        physical_x: req.x,
                        physical_y: req.y,
                        blocked_reason: Some("stale_window_rect".to_string()),
                        duration_ms: t0.elapsed().as_millis() as u64,
                    };
                }
            }
        }

        let act = req.action.trim().to_ascii_lowercase();
        match act.as_str() {
            "move" => {
                let (Some(x), Some(y)) = (req.x, req.y) else {
                    return DirectInputResult {
                        ok: false,
                        verified: false,
                        status: "missing_coords".to_string(),
                        message: "Move requires x and y coordinates.".to_string(),
                        physical_x: None,
                        physical_y: None,
                        blocked_reason: None,
                        duration_ms: t0.elapsed().as_millis() as u64,
                    };
                };
                let ok = unsafe { SetCursorPos(x, y).is_ok() };
                DirectInputResult {
                    ok,
                    verified: ok,
                    status: if ok { "verified".to_string() } else { "failed".to_string() },
                    message: format!("Moved pointer to ({x}, {y})."),
                    physical_x: Some(x),
                    physical_y: Some(y),
                    blocked_reason: None,
                    duration_ms: t0.elapsed().as_millis() as u64,
                }
            }
            "click" | "double_click" | "right_click" => {
                let (Some(x), Some(y)) = (req.x, req.y) else {
                    return DirectInputResult {
                        ok: false,
                        verified: false,
                        status: "missing_coords".to_string(),
                        message: "Click requires x and y coordinates.".to_string(),
                        physical_x: None,
                        physical_y: None,
                        blocked_reason: None,
                        duration_ms: t0.elapsed().as_millis() as u64,
                    };
                };
                let moved = unsafe { SetCursorPos(x, y).is_ok() };
                if !moved {
                    return DirectInputResult {
                        ok: false,
                        verified: false,
                        status: "blocked_or_failed".to_string(),
                        message: "Windows blocked pointer positioning.".to_string(),
                        physical_x: Some(x),
                        physical_y: Some(y),
                        blocked_reason: Some("set_cursor_failed".to_string()),
                        duration_ms: t0.elapsed().as_millis() as u64,
                    };
                }
                let (down, up) = if act == "right_click" {
                    (MOUSEEVENTF_RIGHTDOWN, MOUSEEVENTF_RIGHTUP)
                } else {
                    (MOUSEEVENTF_LEFTDOWN, MOUSEEVENTF_LEFTUP)
                };
                let repeats = if act == "double_click" { 2 } else { 1 };
                let mut inputs = Vec::with_capacity(repeats * 2);
                for _ in 0..repeats {
                    inputs.push(INPUT {
                        r#type: INPUT_MOUSE,
                        Anonymous: INPUT_0 { mi: MOUSEINPUT { dwFlags: down, ..Default::default() } },
                    });
                    inputs.push(INPUT {
                        r#type: INPUT_MOUSE,
                        Anonymous: INPUT_0 { mi: MOUSEINPUT { dwFlags: up, ..Default::default() } },
                    });
                }
                let sent = unsafe { SendInput(&inputs, std::mem::size_of::<INPUT>() as i32) };
                let ok = sent == inputs.len() as u32;
                DirectInputResult {
                    ok,
                    verified: ok,
                    status: if ok { "verified".to_string() } else { "blocked_or_failed".to_string() },
                    message: if ok {
                        format!("{act} sent at ({x}, {y}).")
                    } else {
                        "Windows blocked mouse input (window may be elevated).".to_string()
                    },
                    physical_x: Some(x),
                    physical_y: Some(y),
                    blocked_reason: if ok { None } else { Some("send_input_blocked".to_string()) },
                    duration_ms: t0.elapsed().as_millis() as u64,
                }
            }
            "drag" => {
                let (Some(sx), Some(sy), Some(ex), Some(ey)) = (req.x, req.y, req.end_x, req.end_y) else {
                    return DirectInputResult {
                        ok: false,
                        verified: false,
                        status: "missing_coords".to_string(),
                        message: "Drag requires x, y, endX, and endY coordinates.".to_string(),
                        physical_x: req.x,
                        physical_y: req.y,
                        blocked_reason: None,
                        duration_ms: t0.elapsed().as_millis() as u64,
                    };
                };
                if !unsafe { SetCursorPos(sx, sy).is_ok() } {
                    return DirectInputResult {
                        ok: false,
                        verified: false,
                        status: "blocked_or_failed".to_string(),
                        message: "Windows blocked pointer positioning at drag origin.".to_string(),
                        physical_x: Some(sx),
                        physical_y: Some(sy),
                        blocked_reason: Some("set_cursor_failed".to_string()),
                        duration_ms: t0.elapsed().as_millis() as u64,
                    };
                }
                let down = [INPUT {
                    r#type: INPUT_MOUSE,
                    Anonymous: INPUT_0 { mi: MOUSEINPUT { dwFlags: MOUSEEVENTF_LEFTDOWN, ..Default::default() } },
                }];
                let sent_down = unsafe { SendInput(&down, std::mem::size_of::<INPUT>() as i32) };
                if sent_down != 1 {
                    return DirectInputResult {
                        ok: false,
                        verified: false,
                        status: "blocked_or_failed".to_string(),
                        message: "Windows blocked mouse-down for drag (window may be elevated).".to_string(),
                        physical_x: Some(sx),
                        physical_y: Some(sy),
                        blocked_reason: Some("send_input_blocked".to_string()),
                        duration_ms: t0.elapsed().as_millis() as u64,
                    };
                }
                lease.mark_left_down(true);
                let steps = req.steps.unwrap_or(10).clamp(2, 32);
                let mut prev_x = sx;
                let mut prev_y = sy;
                for i in 1..=steps {
                    if lease.is_cancelled() {
                        return DirectInputResult {
                            ok: false,
                            verified: false,
                            status: "cancelled".to_string(),
                            message: "Drag cancelled — released mouse button cleanly.".to_string(),
                            physical_x: Some(prev_x),
                            physical_y: Some(prev_y),
                            blocked_reason: Some("lease_cancelled".to_string()),
                            duration_ms: t0.elapsed().as_millis() as u64,
                        };
                    }
                    let cur = crate::win_native::get_cursor_position();
                    if ((cur.x - prev_x).abs() > 55 || (cur.y - prev_y).abs() > 55) && i > 1 {
                        return DirectInputResult {
                            ok: false,
                            verified: false,
                            status: "user_takeover".to_string(),
                            message: "Paused drag because you moved the mouse — released controls.".to_string(),
                            physical_x: Some(cur.x),
                            physical_y: Some(cur.y),
                            blocked_reason: Some("user_cursor_takeover".to_string()),
                            duration_ms: t0.elapsed().as_millis() as u64,
                        };
                    }
                    let t = (i as f64) / (steps as f64);
                    let ix = sx + ((ex - sx) as f64 * t).round() as i32;
                    let iy = sy + ((ey - sy) as f64 * t).round() as i32;
                    let _ = unsafe { SetCursorPos(ix, iy) };
                    prev_x = ix;
                    prev_y = iy;
                    std::thread::sleep(std::time::Duration::from_millis(8));
                }
                // Always emit LEFTUP (and disarm Drop guard on success) so button can never remain stuck down.
                let up = [INPUT {
                    r#type: INPUT_MOUSE,
                    Anonymous: INPUT_0 { mi: MOUSEINPUT { dwFlags: MOUSEEVENTF_LEFTUP, ..Default::default() } },
                }];
                let sent_up = unsafe { SendInput(&up, std::mem::size_of::<INPUT>() as i32) };
                if sent_up == 1 {
                    lease.mark_left_down(false);
                }
                let ok = sent_up == 1;
                DirectInputResult {
                    ok,
                    verified: ok,
                    status: if ok { "verified".to_string() } else { "blocked_or_failed".to_string() },
                    message: if ok {
                        format!("Dragged from ({sx}, {sy}) to ({ex}, {ey}).")
                    } else {
                        "Mouse-up event failed during drag.".to_string()
                    },
                    physical_x: Some(ex),
                    physical_y: Some(ey),
                    blocked_reason: if ok { None } else { Some("send_input_blocked".to_string()) },
                    duration_ms: t0.elapsed().as_millis() as u64,
                }
            }
            "scroll" => {
                let delta = req.scroll_delta.unwrap_or(-120);
                if let (Some(x), Some(y)) = (req.x, req.y) {
                    let _ = unsafe { SetCursorPos(x, y) };
                }
                let inputs = [INPUT {
                    r#type: INPUT_MOUSE,
                    Anonymous: INPUT_0 {
                        mi: MOUSEINPUT {
                            mouseData: delta as u32,
                            dwFlags: MOUSEEVENTF_WHEEL,
                            ..Default::default()
                        },
                    },
                }];
                let sent = unsafe { SendInput(&inputs, std::mem::size_of::<INPUT>() as i32) };
                DirectInputResult {
                    ok: sent == 1,
                    verified: sent == 1,
                    status: if sent == 1 { "verified".to_string() } else { "failed".to_string() },
                    message: format!("Scrolled by {delta}."),
                    physical_x: req.x,
                    physical_y: req.y,
                    blocked_reason: None,
                    duration_ms: t0.elapsed().as_millis() as u64,
                }
            }
            "type_text" => {
                let r = crate::desktop_automation::send_unicode_text(req.text.as_deref().unwrap_or(""), None);
                DirectInputResult {
                    ok: r.ok,
                    verified: r.verified,
                    status: r.status,
                    message: r.message,
                    physical_x: None,
                    physical_y: None,
                    blocked_reason: None,
                    duration_ms: t0.elapsed().as_millis() as u64,
                }
            }
            "key_tap" | "hotkey" => {
                let raw_keys = req.keys.unwrap_or_default();
                let mut vks = Vec::new();
                for k in &raw_keys {
                    if let Some(vk) = key_name_to_vk(k) {
                        vks.push(vk);
                    } else {
                        return DirectInputResult {
                            ok: false,
                            verified: false,
                            status: "invalid_key".to_string(),
                            message: format!("Unsupported key name '{k}'."),
                            physical_x: None,
                            physical_y: None,
                            blocked_reason: None,
                            duration_ms: t0.elapsed().as_millis() as u64,
                        };
                    }
                }
                if vks.is_empty() {
                    return DirectInputResult {
                        ok: false,
                        verified: false,
                        status: "invalid_key".to_string(),
                        message: "No keys specified.".to_string(),
                        physical_x: None,
                        physical_y: None,
                        blocked_reason: None,
                        duration_ms: t0.elapsed().as_millis() as u64,
                    };
                }
                let mut inputs = Vec::with_capacity(vks.len() * 2);
                for vk in &vks {
                    inputs.push(INPUT {
                        r#type: INPUT_KEYBOARD,
                        Anonymous: INPUT_0 {
                            ki: KEYBDINPUT { wVk: VIRTUAL_KEY(*vk), ..Default::default() },
                        },
                    });
                }
                for vk in vks.iter().rev() {
                    inputs.push(INPUT {
                        r#type: INPUT_KEYBOARD,
                        Anonymous: INPUT_0 {
                            ki: KEYBDINPUT { wVk: VIRTUAL_KEY(*vk), dwFlags: KEYEVENTF_KEYUP, ..Default::default() },
                        },
                    });
                }
                lease.track_held_vks(&vks);
                let sent = unsafe { SendInput(&inputs, std::mem::size_of::<INPUT>() as i32) };
                let ok = sent == inputs.len() as u32;
                if ok {
                    lease.clear_held_vks();
                }
                DirectInputResult {
                    ok,
                    verified: ok,
                    status: if ok { "verified".to_string() } else { "blocked_or_failed".to_string() },
                    message: format!("Sent shortcut {}.", raw_keys.join("+")),
                    physical_x: None,
                    physical_y: None,
                    blocked_reason: if ok { None } else { Some("send_input_blocked".to_string()) },
                    duration_ms: t0.elapsed().as_millis() as u64,
                }
            }
            _ => DirectInputResult {
                ok: false,
                verified: false,
                status: "unsupported_action".to_string(),
                message: format!("Unsupported direct input action '{act}'."),
                physical_x: req.x,
                physical_y: req.y,
                blocked_reason: None,
                duration_ms: t0.elapsed().as_millis() as u64,
            },
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::workspace_monitor::MonitorDescriptor;

    fn bleu_monitors() -> Vec<DetailedMonitorInfo> {
        build_monitor_summary_from_descriptors(
            vec![
                MonitorDescriptor {
                    monitor_id: "mon-1".to_string(),
                    label: "Monitor 1 (Primary)".to_string(),
                    device_name: r"\\.\DISPLAY1".to_string(),
                    primary: true,
                    x: 0,
                    y: 0,
                    width: 1920,
                    height: 1080,
                    work_x: 0,
                    work_y: 0,
                    work_w: 1920,
                    work_h: 1032,
                    scale_factor: 1.0,
                    refresh_hz: 144,
                    rotation_deg: 0,
                },
                MonitorDescriptor {
                    monitor_id: "mon-2".to_string(),
                    label: "Monitor 2".to_string(),
                    device_name: r"\\.\DISPLAY2".to_string(),
                    primary: false,
                    x: 1920,
                    y: -150,
                    width: 1080,
                    height: 1920,
                    work_x: 1920,
                    work_y: -150,
                    work_w: 1080,
                    work_h: 1920,
                    scale_factor: 1.25,
                    refresh_hz: 60,
                    rotation_deg: 90,
                },
            ],
            2,
        )
        .monitors
    }

    #[test]
    fn virtual_desktop_handles_negative_y_portrait_layout() {
        let mons = bleu_monitors();
        let vd = compute_virtual_desktop(&mons);
        assert_eq!(vd.x, 0);
        assert_eq!(vd.y, -150);
        assert_eq!(vd.width, 3000);
        assert_eq!(vd.height, 1920);
    }

    #[test]
    fn spatial_monitor_resolution_matches_actual_arrangement() {
        let mons = bleu_monitors();
        assert_eq!(resolve_monitor_selector(&mons, "primary").unwrap().monitor_id, "mon-1");
        assert_eq!(resolve_monitor_selector(&mons, "second").unwrap().monitor_id, "mon-2");
        assert_eq!(resolve_monitor_selector(&mons, "right").unwrap().monitor_id, "mon-2");
        assert_eq!(resolve_monitor_selector(&mons, "portrait").unwrap().monitor_id, "mon-2");
        assert_eq!(resolve_monitor_selector(&mons, "left").unwrap().monitor_id, "mon-1");
        assert_eq!(resolve_monitor_selector(&mons, "other screen").unwrap().monitor_id, "mon-2");
    }

    #[test]
    fn snap_rects_preserve_negative_origin_coordinates() {
        let (x, y, w, h) = compute_snap_rect(1920, -150, 1080, 1920, "top");
        assert_eq!((x, y, w, h), (1920, -150, 1080, 960));
        let (lx, ly, lw, lh) = compute_snap_rect(0, 0, 1920, 1032, "left_half");
        assert_eq!((lx, ly, lw, lh), (0, 0, 960, 1032));
        let (rx, ry, rw, rh) = compute_snap_rect(0, 0, 1920, 1032, "right_half");
        assert_eq!((rx, ry, rw, rh), (960, 0, 960, 1032));
    }

    #[test]
    fn direct_input_blocks_when_unauthorized() {
        let res = dispatch_direct_input(DirectInputRequest {
            action: "click".to_string(),
            x: Some(100),
            y: Some(100),
            end_x: None,
            end_y: None,
            steps: None,
            scroll_delta: None,
            text: None,
            keys: None,
            expected_hwnd: None,
            expected_fingerprint: None,
            direct_control_authorized: false,
        });
        assert!(!res.ok);
        assert_eq!(res.status, "blocked_unauthorized");
    }

    #[test]
    fn direct_input_drag_validates_auth_and_endpoints() {
        let unauth = dispatch_direct_input(DirectInputRequest {
            action: "drag".to_string(),
            x: Some(10),
            y: Some(10),
            end_x: Some(100),
            end_y: Some(100),
            steps: Some(4),
            scroll_delta: None,
            text: None,
            keys: None,
            expected_hwnd: None,
            expected_fingerprint: None,
            direct_control_authorized: false,
        });
        assert!(!unauth.ok);
        assert_eq!(unauth.status, "blocked_unauthorized");

        let _serial = LEASE_TEST_GUARD.lock().unwrap_or_else(|p| p.into_inner());
        let missing = dispatch_direct_input(DirectInputRequest {
            action: "drag".to_string(),
            x: Some(10),
            y: Some(10),
            end_x: None,
            end_y: Some(100),
            steps: None,
            scroll_delta: None,
            text: None,
            keys: None,
            expected_hwnd: None,
            expected_fingerprint: None,
            direct_control_authorized: true,
        });
        assert!(!missing.ok);
        assert_eq!(missing.status, "missing_coords");
    }

    #[test]
    #[ignore]
    fn live_real_multi_monitor_window_and_uia_validation() {
        let mons = list_monitors_detailed();
        println!("LIVE_MONITORS count={} vd=({},{},{}x{}) latency={}ms", mons.monitors.len(), mons.virtual_desktop.x, mons.virtual_desktop.y, mons.virtual_desktop.width, mons.virtual_desktop.height, mons.capture_latency_ms);
        assert!(mons.monitors.len() >= 2, "expected dual monitors");

        let wins = list_windows_detailed();
        println!("LIVE_WINDOWS count={}", wins.len());
        let spotify = wins.iter().find(|w| w.exe_name.eq_ignore_ascii_case("spotify")).cloned();
        let chrome = wins.iter().find(|w| w.exe_name.eq_ignore_ascii_case("chrome")).cloned();

        // Real Spotify move to Monitor 1 -> verify -> restore_previous back to Monitor 2!
        if let Some(sp) = spotify {
            let orig_mon = sp.monitor_id.clone();
            let orig_bounds = [sp.x, sp.y, sp.width, sp.height];
            let orig_max = sp.maximized;
            println!("SPOTIFY_ORIG mon={} bounds={:?} max={}", orig_mon, orig_bounds, orig_max);

            let mv = manage_window(Some(sp.hwnd), None, "move_to_monitor", Some("primary"), None, None, None, None, None);
            println!("SPOTIFY_MOVE_PRIMARY ok={} ver={} mon={:?} bounds={:?} ms={}", mv.ok, mv.verified, mv.monitor_label, mv.bounds, mv.duration_ms);
            assert!(mv.ok && mv.verified);

            let rst = manage_window(Some(sp.hwnd), None, "restore_previous", None, None, None, None, None, None);
            println!("SPOTIFY_RESTORE ok={} ver={} mon={:?} bounds={:?} max={} ms={}", rst.ok, rst.verified, rst.monitor_label, rst.bounds, rst.maximized, rst.duration_ms);
            assert!(rst.ok && rst.verified);

            // Real UIA inspection on Spotify
            let ui = inspect_ui_elements(Some(sp.hwnd), None, 40);
            println!("SPOTIFY_UIA ok={} count={} trunc={} ms={} err={:?}", ui.ok, ui.element_count, ui.truncated, ui.duration_ms, ui.error);
            assert!(ui.ok);

            // Stale fingerprint MUST be rejected before clicking!
            let stale = click_ui_element(Some(sp.hwnd), None, "Play", Some("stale:0,0,1x1"), false);
            println!("STALE_CHECK ok={} status={} reason={:?}", stale.ok, stale.status, stale.blocked_reason);
            assert!(!stale.ok && stale.status == "stale_geometry");
        }

        // Real Chrome snap left_half on Monitor 1 -> verify -> restore_previous!
        if let Some(ch) = chrome {
            let orig_bounds = [ch.x, ch.y, ch.width, ch.height];
            println!("CHROME_ORIG mon={} bounds={:?} max={}", ch.monitor_label, orig_bounds, ch.maximized);

            let sn = manage_window(Some(ch.hwnd), None, "snap", Some("primary"), Some("left_half"), None, None, None, None);
            println!("CHROME_SNAP_LEFT ok={} ver={} bounds={:?} ms={}", sn.ok, sn.verified, sn.bounds, sn.duration_ms);
            assert!(sn.ok && sn.verified);

            let rst = manage_window(Some(ch.hwnd), None, "restore_previous", None, None, None, None, None, None);
            println!("CHROME_RESTORE ok={} ver={} bounds={:?} max={} ms={}", rst.ok, rst.verified, rst.bounds, rst.maximized, rst.duration_ms);
            assert!(rst.ok && rst.verified);

            let ui = inspect_ui_elements(Some(ch.hwnd), None, 40);
            println!("CHROME_UIA ok={} count={} trunc={} ms={} err={:?}", ui.ok, ui.element_count, ui.truncated, ui.duration_ms, ui.error);
            assert!(ui.ok);
        }
    }

    static LEASE_TEST_GUARD: Mutex<()> = Mutex::new(());

    #[test]
    fn rust_input_lease_enforces_exclusivity_cancel_and_drop_cleanup() {
        let _serial = LEASE_TEST_GUARD.lock().unwrap_or_else(|p| p.into_inner());
        let g1 = RustInputLeaseGuard::try_acquire("task-a", 5000).expect("first lease must succeed");
        let g2 = RustInputLeaseGuard::try_acquire("task-b", 5000);
        assert!(g2.is_err(), "second concurrent lease must be rejected");
        assert!(!g1.is_cancelled());
        cancel_active_input_lease();
        assert!(g1.is_cancelled());
        drop(g1);
        let g3 = RustInputLeaseGuard::try_acquire("task-b", 5000).expect("lease must be free after Drop");
        assert!(!g3.is_cancelled());
        drop(g3);
    }
}
