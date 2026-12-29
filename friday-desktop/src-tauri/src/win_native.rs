use serde::{Deserialize, Serialize};
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::mpsc::{self, Receiver, SyncSender};
use tauri::{window::Color, LogicalPosition, LogicalSize, WebviewWindow};

static WORKSTATION_LOCKED: AtomicBool = AtomicBool::new(false);

/// Genuine Windows Lock Screen / Secure Desktop detection.
/// Unlike `SHQueryUserNotificationState() == QUNS_NOT_PRESENT` (which also fires during ordinary
/// desktop idle, screensaver, and display power-off), this ONLY returns true when the workstation
/// is actually locked (`WTS_SESSION_LOCK` or Winlogon secure input desktop).
pub fn is_workstation_locked() -> bool {
    if WORKSTATION_LOCKED.load(Ordering::SeqCst) {
        return true;
    }
    #[cfg(windows)]
    unsafe {
        use std::ffi::c_void;
        use windows::Win32::Foundation::{GetLastError, ERROR_ACCESS_DENIED};

        #[link(name = "user32")]
        extern "system" {
            fn OpenInputDesktop(dw_flags: u32, f_inherit: i32, dw_desired_access: u32) -> *mut c_void;
            fn CloseDesktop(h_desktop: *mut c_void) -> i32;
            fn GetUserObjectInformationW(
                h_obj: *mut c_void,
                n_index: i32,
                pv_info: *mut c_void,
                n_length: u32,
                lpn_length_needed: *mut u32,
            ) -> i32;
        }

        const DESKTOP_READOBJECTS: u32 = 0x0001;
        const UOI_NAME: i32 = 2;

        let hdesk = OpenInputDesktop(0, 0, DESKTOP_READOBJECTS);
        if hdesk.is_null() {
            return GetLastError() == ERROR_ACCESS_DENIED;
        }
        let mut buf = [0u16; 128];
        let mut needed: u32 = 0;
        let ok = GetUserObjectInformationW(
            hdesk,
            UOI_NAME,
            buf.as_mut_ptr() as *mut c_void,
            (buf.len() * std::mem::size_of::<u16>()) as u32,
            &mut needed,
        );
        let _ = CloseDesktop(hdesk);
        if ok != 0 {
            let end = buf.iter().position(|&c| c == 0).unwrap_or(buf.len());
            let name = String::from_utf16_lossy(&buf[..end]);
            return name.eq_ignore_ascii_case("Winlogon");
        }
    }
    false
}

/// Native Windows power, display, session-lock, and CoreAudio capture endpoint lifecycle event.
#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct SystemLifecycleEvent {
    pub event_type: String,
    pub device_id: String,
    pub device_name: String,
    pub role: String,
    pub state: String,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct MonitorInfo {
    pub index: usize,
    pub name: String,
    pub width: u32,
    pub height: u32,
    pub scale_factor: f64,
    pub x: i32,
    pub y: i32,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct MediaSessionSummary {
    pub source_app: String,
    pub label: String,
    pub playing: bool,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct NativeMediaState {
    pub available: bool,
    pub playing: bool,
    pub title: String,
    pub artist: String,
    pub album: String,
    pub source_app: String,
    pub artwork_data_url: Option<String>,
    pub position_sec: f64,
    pub duration_sec: f64,
    pub can_play_pause: bool,
    pub can_next: bool,
    pub can_previous: bool,
    pub can_seek: bool,
    pub sessions: Vec<MediaSessionSummary>,
}

impl Default for NativeMediaState {
    fn default() -> Self {
        Self {
            available: false,
            playing: false,
            title: String::new(),
            artist: String::new(),
            album: String::new(),
            source_app: String::new(),
            artwork_data_url: None,
            position_sec: 0.0,
            duration_sec: 0.0,
            can_play_pause: false,
            can_next: false,
            can_previous: false,
            can_seek: false,
            sessions: vec![],
        }
    }
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct CursorPoint {
    pub x: i32,
    pub y: i32,
}

/// Eliminate Windows 10/11 rectangular border and classic frame artifacts completely
/// so both Friday Island and Detached Friday Mascot render with 100% per-pixel alpha.
pub fn apply_true_transparency(window: &WebviewWindow) {
    let _ = window.set_background_color(Some(Color(0, 0, 0, 0)));
    let _ = window.set_decorations(false);
    let _ = window.set_minimizable(false);
    let _ = window.set_maximizable(false);
    let _ = window.set_closable(false);
    let _ = window.set_shadow(false);

    #[cfg(windows)]
    {
        use std::ffi::c_void;
        use windows::Win32::Foundation::HWND;
        use windows::Win32::Graphics::Dwm::{
            DwmSetWindowAttribute, DWMWA_BORDER_COLOR, DWMWA_WINDOW_CORNER_PREFERENCE,
            DWMWCP_DONOTROUND,
        };
        use windows::Win32::UI::WindowsAndMessaging::{
            GetWindowLongPtrW, SetWindowLongPtrW, SetWindowPos, GWL_EXSTYLE, GWL_STYLE,
            HWND_TOPMOST, SWP_FRAMECHANGED, SWP_NOACTIVATE, SWP_NOMOVE, SWP_NOOWNERZORDER,
            SWP_NOSIZE, WS_BORDER, WS_CAPTION, WS_DLGFRAME, WS_EX_CLIENTEDGE,
            WS_EX_DLGMODALFRAME, WS_EX_NOACTIVATE, WS_EX_STATICEDGE, WS_EX_TOOLWINDOW,
            WS_EX_WINDOWEDGE, WS_MAXIMIZEBOX, WS_MINIMIZEBOX, WS_POPUP, WS_SYSMENU,
            WS_THICKFRAME,
        };

        if let Ok(raw_hwnd) = window.hwnd() {
            let hwnd = HWND(raw_hwnd.0 as *mut c_void);
            unsafe {
                // 1. Strip ALL classic Win32 frame/titlebar/border/min/max/close styles -> pure borderless WS_POPUP
                let style = GetWindowLongPtrW(hwnd, GWL_STYLE) as u32;
                let clean_style = (style
                    & !(WS_CAPTION.0
                        | WS_THICKFRAME.0
                        | WS_BORDER.0
                        | WS_DLGFRAME.0
                        | WS_SYSMENU.0
                        | WS_MINIMIZEBOX.0
                        | WS_MAXIMIZEBOX.0))
                    | WS_POPUP.0;
                let _ = SetWindowLongPtrW(hwnd, GWL_STYLE, clean_style as isize);

                // 2. Strip edge ex-styles, keep out of Alt+Tab/taskbar, and apply WS_EX_NOACTIVATE
                //    so hovering/clicking the Notch never steals keyboard focus from other apps!
                let ex_style = GetWindowLongPtrW(hwnd, GWL_EXSTYLE) as u32;
                let clean_ex = (ex_style
                    & !(WS_EX_DLGMODALFRAME.0
                        | WS_EX_WINDOWEDGE.0
                        | WS_EX_CLIENTEDGE.0
                        | WS_EX_STATICEDGE.0))
                    | WS_EX_TOOLWINDOW.0
                    | WS_EX_NOACTIVATE.0;
                let _ = SetWindowLongPtrW(hwnd, GWL_EXSTYLE, clean_ex as isize);

                // 3. Commit style change & assert topmost Z-order without activating
                let _ = SetWindowPos(
                    hwnd,
                    HWND_TOPMOST,
                    0,
                    0,
                    0,
                    0,
                    SWP_NOMOVE
                        | SWP_NOSIZE
                        | SWP_NOACTIVATE
                        | SWP_NOOWNERZORDER
                        | SWP_FRAMECHANGED,
                );

                // 4. Disable Windows 11 1px border & default corner clip (let CSS/SVG define exact contour)
                let no_border: u32 = 0xFFFFFFFE;
                let _ = DwmSetWindowAttribute(
                    hwnd,
                    DWMWA_BORDER_COLOR,
                    &no_border as *const u32 as *const c_void,
                    std::mem::size_of::<u32>() as u32,
                );
                let no_round = DWMWCP_DONOTROUND;
                let _ = DwmSetWindowAttribute(
                    hwnd,
                    DWMWA_WINDOW_CORNER_PREFERENCE,
                    &no_round as *const _ as *const c_void,
                    std::mem::size_of_val(&no_round) as u32,
                );
            }
        }
    }
}

/// Apply crisp Windows 11 rounded corners and subtle dark border to the frameless Settings window.
pub fn apply_settings_window_chrome(window: &WebviewWindow) {
    #[cfg(windows)]
    {
        use std::ffi::c_void;
        use windows::Win32::Foundation::HWND;
        use windows::Win32::Graphics::Dwm::{
            DwmSetWindowAttribute, DWMWA_BORDER_COLOR, DWMWA_WINDOW_CORNER_PREFERENCE, DWMWCP_ROUND,
        };

        if let Ok(raw_hwnd) = window.hwnd() {
            let hwnd = HWND(raw_hwnd.0 as *mut c_void);
            unsafe {
                let round = DWMWCP_ROUND;
                let _ = DwmSetWindowAttribute(
                    hwnd,
                    DWMWA_WINDOW_CORNER_PREFERENCE,
                    &round as *const _ as *const c_void,
                    std::mem::size_of_val(&round) as u32,
                );
                // Subtle solid charcoal border (0x002F2623 in COLORREF BGR -> #23262F)
                let border_bgr: u32 = 0x002F_2623;
                let _ = DwmSetWindowAttribute(
                    hwnd,
                    DWMWA_BORDER_COLOR,
                    &border_bgr as *const u32 as *const c_void,
                    std::mem::size_of::<u32>() as u32,
                );
            }
        }
    }
}

pub fn get_cursor_position() -> CursorPoint {
    #[cfg(windows)]
    unsafe {
        use windows::Win32::Foundation::POINT;
        use windows::Win32::UI::WindowsAndMessaging::GetCursorPos;
        let mut pt = POINT::default();
        if GetCursorPos(&mut pt).is_ok() {
            return CursorPoint { x: pt.x, y: pt.y };
        }
    }
    CursorPoint { x: 240, y: 180 }
}

/// Milliseconds elapsed since the last physical keyboard/mouse input on Windows (`GetLastInputInfo`).
#[allow(dead_code)]
pub fn get_last_input_idle_ms() -> u64 {
    #[cfg(windows)]
    unsafe {
        use windows::Win32::UI::Input::KeyboardAndMouse::{GetLastInputInfo, LASTINPUTINFO};
        extern "system" {
            fn GetTickCount() -> u32;
        }
        let mut info = LASTINPUTINFO {
            cbSize: std::mem::size_of::<LASTINPUTINFO>() as u32,
            dwTime: 0,
        };
        if GetLastInputInfo(&mut info).as_bool() {
            let now = GetTickCount();
            return now.wrapping_sub(info.dwTime) as u64;
        }
    }
    0
}

/// Toggle WS_EX_NOACTIVATE dynamically so intentional text input (Chat / Search / Todo)
/// can receive keyboard focus, then restore non-activating overlay behavior immediately.
pub fn set_window_no_activate(window: &WebviewWindow, no_activate: bool) {
    #[cfg(windows)]
    {
        use std::ffi::c_void;
        use windows::Win32::Foundation::HWND;
        use windows::Win32::UI::WindowsAndMessaging::{
            GetWindowLongPtrW, SetWindowLongPtrW, GWL_EXSTYLE, WS_EX_NOACTIVATE,
        };
        if let Ok(raw_hwnd) = window.hwnd() {
            let hwnd = HWND(raw_hwnd.0 as *mut c_void);
            unsafe {
                let ex = GetWindowLongPtrW(hwnd, GWL_EXSTYLE) as u32;
                let next = if no_activate {
                    ex | WS_EX_NOACTIVATE.0
                } else {
                    ex & !WS_EX_NOACTIVATE.0
                };
                if next != ex {
                    let _ = SetWindowLongPtrW(hwnd, GWL_EXSTYLE, next as isize);
                }
            }
        }
    }
    #[cfg(not(windows))]
    {
        let _ = (window, no_activate);
    }
}

/// Gently re-assert HWND_TOPMOST without activating or stealing focus (only when needed).
pub fn ensure_topmost_no_activate(window: &WebviewWindow) {
    #[cfg(windows)]
    {
        use std::ffi::c_void;
        use windows::Win32::Foundation::HWND;
        use windows::Win32::UI::WindowsAndMessaging::{
            SetWindowPos, HWND_TOPMOST, SWP_NOACTIVATE, SWP_NOMOVE, SWP_NOOWNERZORDER, SWP_NOSIZE,
        };
        if let Ok(raw_hwnd) = window.hwnd() {
            let hwnd = HWND(raw_hwnd.0 as *mut c_void);
            unsafe {
                let _ = SetWindowPos(
                    hwnd,
                    HWND_TOPMOST,
                    0,
                    0,
                    0,
                    0,
                    SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE | SWP_NOOWNERZORDER,
                );
            }
        }
    }
    #[cfg(not(windows))]
    {
        let _ = window;
    }
}

/// Detailed classification of the current Windows foreground environment.
#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq)]
#[serde(rename_all = "snake_case")]
pub enum ForegroundKind {
    Desktop,
    NormalApp,
    MaximizedApp,
    BorderlessFullscreen,
    ExclusiveFullscreen,
    LockScreen,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct ForegroundEnvironment {
    pub kind: ForegroundKind,
    pub exe_name: String,
    pub window_title: String,
    pub is_friday_self: bool,
}

/// Extended snapshot for Personal Activity Intelligence (adds exe_path, minimized state & OS idle seconds).
/// Never captures keystrokes, clipboard, screenshots, or browser contents.
#[derive(Debug, Clone)]
pub struct ForegroundActivitySnapshot {
    pub env: ForegroundEnvironment,
    pub exe_path: String,
    #[allow(dead_code)]
    pub pid: u32,
    pub minimized: bool,
    pub idle_sec: u64,
}

/// Returns seconds since the last keyboard/mouse OS input event without reading any input content.
pub fn get_os_idle_seconds() -> u64 {
    #[cfg(windows)]
    unsafe {
        use windows::Win32::UI::Input::KeyboardAndMouse::{GetLastInputInfo, LASTINPUTINFO};
        extern "system" {
            fn GetTickCount() -> u32;
        }
        let mut lii = LASTINPUTINFO {
            cbSize: std::mem::size_of::<LASTINPUTINFO>() as u32,
            dwTime: 0,
        };
        if GetLastInputInfo(&mut lii).as_bool() {
            let elapsed_ms = GetTickCount().wrapping_sub(lii.dwTime);
            return (elapsed_ms / 1000) as u64;
        }
    }
    0
}

/// Single lightweight foreground inspection used by both OverlayController and ActivityTracker.
pub fn inspect_foreground_activity() -> ForegroundActivitySnapshot {
    let env = inspect_foreground_environment();
    #[cfg(windows)]
    unsafe {
        use windows::core::PWSTR;
        use windows::Win32::Foundation::CloseHandle;
        use windows::Win32::System::Threading::{
            OpenProcess, QueryFullProcessImageNameW, PROCESS_NAME_FORMAT,
            PROCESS_QUERY_LIMITED_INFORMATION,
        };
        use windows::Win32::UI::WindowsAndMessaging::{
            GetForegroundWindow, GetWindowThreadProcessId, IsIconic,
        };

        let hwnd = GetForegroundWindow();
        let mut pid: u32 = 0;
        let mut exe_path = String::new();
        let mut minimized = false;
        if !hwnd.0.is_null() {
            minimized = IsIconic(hwnd).as_bool();
            let _ = GetWindowThreadProcessId(hwnd, Some(&mut pid));
            if pid != 0 {
                if let Ok(proc_h) = OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, false, pid) {
                    let mut buf = [0u16; 512];
                    let mut len = buf.len() as u32;
                    if QueryFullProcessImageNameW(
                        proc_h,
                        PROCESS_NAME_FORMAT(0),
                        PWSTR(buf.as_mut_ptr()),
                        &mut len,
                    )
                    .is_ok()
                    {
                        exe_path = String::from_utf16_lossy(&buf[..len as usize]);
                    }
                    let _ = CloseHandle(proc_h);
                }
            }
        }
        return ForegroundActivitySnapshot {
            env,
            exe_path,
            pid,
            minimized,
            idle_sec: get_os_idle_seconds(),
        };
    }
    #[cfg(not(windows))]
    {
        ForegroundActivitySnapshot {
            env,
            exe_path: String::new(),
            pid: 0,
            minimized: false,
            idle_sec: 0,
        }
    }
}

/// Acquire a process-lifetime Win32 named mutex so Friday Desktop can never run twice.
/// Returns `true` if this is the sole active instance, `false` if another instance is already running.
pub fn acquire_single_instance_lock() -> bool {
    #[cfg(windows)]
    unsafe {
        use std::sync::OnceLock;
        use windows::core::w;
        use windows::Win32::Foundation::{GetLastError, ERROR_ALREADY_EXISTS};
        use windows::Win32::System::Threading::CreateMutexW;

        static MUTEX_HANDLE: OnceLock<isize> = OnceLock::new();
        if MUTEX_HANDLE.get().is_some() {
            return true;
        }
        match CreateMutexW(None, false, w!("Local\\FridayDesktopSingleInstanceMutex")) {
            Ok(handle) => {
                if GetLastError() == ERROR_ALREADY_EXISTS {
                    let _ = windows::Win32::Foundation::CloseHandle(handle);
                    return false;
                }
                let _ = MUTEX_HANDLE.set(handle.0 as isize);
                true
            }
            Err(_) => true,
        }
    }
    #[cfg(not(windows))]
    {
        true
    }
}

/// Inspect the Windows foreground window, process executable, monitor bounds, and QUNS state
/// without misclassifying ordinary maximized apps (Chrome, Antigravity, Blender) as fullscreen!
pub fn inspect_foreground_environment() -> ForegroundEnvironment {
    #[cfg(windows)]
    unsafe {
        use windows::core::PWSTR;
        use windows::Win32::Foundation::{CloseHandle, RECT};
        use windows::Win32::Graphics::Gdi::{
            GetMonitorInfoW, MonitorFromWindow, MONITORINFO, MONITOR_DEFAULTTONEAREST,
        };
        use windows::Win32::System::Threading::{
            OpenProcess, QueryFullProcessImageNameW, PROCESS_NAME_FORMAT,
            PROCESS_QUERY_LIMITED_INFORMATION,
        };
        use windows::Win32::UI::Shell::{
            SHQueryUserNotificationState, QUNS_RUNNING_D3D_FULL_SCREEN,
        };
        use windows::Win32::UI::WindowsAndMessaging::{
            GetForegroundWindow, GetWindowLongPtrW, GetWindowRect, GetWindowTextW,
            GetWindowThreadProcessId, IsZoomed, GWL_STYLE, WS_CAPTION,
        };

        // Only treat genuine Windows Lock Screen / Winlogon secure desktop as LockScreen.
        // Do NOT use QUNS_NOT_PRESENT, which also triggers on idle/screensaver/display-off
        // and would erroneously pause/close the wake-word microphone!
        if is_workstation_locked() {
            return ForegroundEnvironment {
                kind: ForegroundKind::LockScreen,
                exe_name: "lockscreen".to_string(),
                window_title: String::new(),
                is_friday_self: false,
            };
        }

        let quns = SHQueryUserNotificationState().ok();

        let hwnd = GetForegroundWindow();
        if hwnd.0.is_null() {
            return ForegroundEnvironment {
                kind: ForegroundKind::Desktop,
                exe_name: String::new(),
                window_title: String::new(),
                is_friday_self: false,
            };
        }

        let mut pid: u32 = 0;
        let _ = GetWindowThreadProcessId(hwnd, Some(&mut pid));
        let is_friday_self = pid == std::process::id();

        let mut exe_name = String::new();
        if pid != 0 {
            if let Ok(proc_h) = OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, false, pid) {
                let mut buf = [0u16; 512];
                let mut len = buf.len() as u32;
                if QueryFullProcessImageNameW(
                    proc_h,
                    PROCESS_NAME_FORMAT(0),
                    PWSTR(buf.as_mut_ptr()),
                    &mut len,
                )
                .is_ok()
                {
                    let full = String::from_utf16_lossy(&buf[..len as usize]);
                    if let Some(name) = std::path::Path::new(&full)
                        .file_name()
                        .and_then(|n| n.to_str())
                    {
                        exe_name = name.to_lowercase();
                    }
                }
                let _ = CloseHandle(proc_h);
            }
        }

        let mut title_buf = [0u16; 256];
        let title_len = GetWindowTextW(hwnd, &mut title_buf);
        let window_title = if title_len > 0 {
            String::from_utf16_lossy(&title_buf[..title_len as usize])
                .trim()
                .to_string()
        } else {
            String::new()
        };

        if exe_name == "lockapp.exe" || exe_name == "logonui.exe" {
            return ForegroundEnvironment {
                kind: ForegroundKind::LockScreen,
                exe_name,
                window_title,
                is_friday_self,
            };
        }

        if quns == Some(QUNS_RUNNING_D3D_FULL_SCREEN) {
            return ForegroundEnvironment {
                kind: ForegroundKind::ExclusiveFullscreen,
                exe_name,
                window_title,
                is_friday_self,
            };
        }

        if exe_name == "explorer.exe"
            && (window_title.is_empty()
                || window_title == "Program Manager"
                || window_title == "Task Switching")
        {
            return ForegroundEnvironment {
                kind: ForegroundKind::Desktop,
                exe_name,
                window_title,
                is_friday_self,
            };
        }

        let mut win_rect = RECT::default();
        let has_rect = GetWindowRect(hwnd, &mut win_rect).is_ok();
        let style = GetWindowLongPtrW(hwnd, GWL_STYLE) as u32;
        let has_caption = (style & WS_CAPTION.0) == WS_CAPTION.0;
        let zoomed = IsZoomed(hwnd).as_bool();

        if has_rect && !is_friday_self {
            let hmon = MonitorFromWindow(hwnd, MONITOR_DEFAULTTONEAREST);
            let mut mi = MONITORINFO {
                cbSize: std::mem::size_of::<MONITORINFO>() as u32,
                ..Default::default()
            };
            if GetMonitorInfoW(hmon, &mut mi).as_bool() {
                let mon_w = (mi.rcMonitor.right - mi.rcMonitor.left).max(1);
                let mon_h = (mi.rcMonitor.bottom - mi.rcMonitor.top).max(1);
                let win_w = win_rect.right - win_rect.left;
                let win_h = win_rect.bottom - win_rect.top;
                let covers_full_monitor =
                    win_w >= mon_w - 4 && win_h >= mon_h - 4 && win_rect.top <= mi.rcMonitor.top + 4;

                if covers_full_monitor && !has_caption {
                    return ForegroundEnvironment {
                        kind: ForegroundKind::BorderlessFullscreen,
                        exe_name,
                        window_title,
                        is_friday_self,
                    };
                }
            }
        }

        let kind = if zoomed {
            ForegroundKind::MaximizedApp
        } else {
            ForegroundKind::NormalApp
        };

        ForegroundEnvironment {
            kind,
            exe_name,
            window_title,
            is_friday_self,
        }
    }
    #[cfg(not(windows))]
    {
        ForegroundEnvironment {
            kind: ForegroundKind::Desktop,
            exe_name: String::new(),
            window_title: String::new(),
            is_friday_self: false,
        }
    }
}

/// Detect exclusive fullscreen games / D3D / presentation mode so the Island does not interfere.
pub fn is_fullscreen_app_active() -> bool {
    let env = inspect_foreground_environment();
    matches!(
        env.kind,
        ForegroundKind::ExclusiveFullscreen | ForegroundKind::LockScreen
    )
}

/// List available monitors with DPI scale factors for multi-monitor settings.
pub fn list_monitors(window: &WebviewWindow) -> Vec<MonitorInfo> {
    match window.available_monitors() {
        Ok(list) => list
            .into_iter()
            .enumerate()
            .map(|(index, m)| {
                let pos = m.position();
                let size = m.size();
                MonitorInfo {
                    index,
                    name: m
                        .name()
                        .map(|n| n.to_string())
                        .unwrap_or_else(|| format!("Monitor {}", index + 1)),
                    width: size.width,
                    height: size.height,
                    scale_factor: m.scale_factor(),
                    x: pos.x,
                    y: pos.y,
                }
            })
            .collect(),
        Err(_) => vec![],
    }
}

/// Compute exact physical-pixel top-center window bounds for any monitor (handles
/// 100%/125%/150%/200%/4K, mixed-DPI secondary monitors, and negative origins).
pub fn compute_island_window_bounds(
    mon_pos_x: i32,
    mon_pos_y: i32,
    mon_w: u32,
    scale_factor: f64,
    logical_width: f64,
    logical_height: f64,
) -> (i32, i32, u32, u32) {
    let scale = scale_factor.max(0.5);
    let phys_w = (logical_width * scale).round().max(1.0) as u32;
    let phys_h = (logical_height * scale).round().max(1.0) as u32;
    let phys_x = mon_pos_x + ((mon_w as i32) - (phys_w as i32)) / 2;
    let phys_y = mon_pos_y;
    (phys_x, phys_y, phys_w, phys_h)
}

/// Compute exact physical-pixel interactive hitbox accounting for floating top offset
/// so transparent pixels above the floating pill stay click-through.
pub fn compute_island_hitbox_rect(
    mon_pos_x: i32,
    mon_pos_y: i32,
    mon_w: i32,
    scale_factor: f64,
    hit_w: f64,
    hit_h: f64,
    top_offset_px: f64,
) -> (i32, i32, i32, i32) {
    let scale = scale_factor.max(0.5);
    let phys_w = (hit_w * scale).round() as i32;
    let phys_h = (hit_h * scale).round() as i32;
    let phys_top = (top_offset_px.max(0.0) * scale).round() as i32;
    let left = mon_pos_x + (mon_w - phys_w) / 2;
    let right = left + phys_w;
    let top = mon_pos_y + phys_top;
    let bottom = top + phys_h;
    (left, top, right, bottom)
}

/// Position the Island window centered at the top of the selected monitor using exact
/// physical coordinates (zero mixed-DPI drift on multi-monitor / negative-origin layouts).
pub fn position_island_top_center(
    window: &WebviewWindow,
    monitor_index: usize,
    logical_width: f64,
    logical_height: f64,
) -> Result<(), String> {
    let monitors = window.available_monitors().unwrap_or_default();
    let target_monitor = monitors.get(monitor_index).or_else(|| monitors.first());

    if let Some(mon) = target_monitor {
        let (phys_x, phys_y, phys_w, phys_h) = compute_island_window_bounds(
            mon.position().x,
            mon.position().y,
            mon.size().width,
            mon.scale_factor(),
            logical_width,
            logical_height,
        );
        window
            .set_size(tauri::PhysicalSize::new(phys_w, phys_h))
            .map_err(|e| e.to_string())?;
        window
            .set_position(tauri::PhysicalPosition::new(phys_x, phys_y))
            .map_err(|e| e.to_string())?;
    } else {
        window
            .set_size(LogicalSize::new(logical_width, logical_height))
            .map_err(|e| e.to_string())?;
    }
    Ok(())
}

/// Clamp detached mascot position within available monitor bounds so it never gets lost after monitor changes.
pub fn position_mascot_clamped(
    window: &WebviewWindow,
    x: i32,
    y: i32,
    logical_width: f64,
    logical_height: f64,
) -> Result<(i32, i32), String> {
    let monitors = window.available_monitors().unwrap_or_default();
    let mut clamped_x = x;
    let mut clamped_y = y;

    if let Some(mon) = monitors.first() {
        let scale = mon.scale_factor().max(1.0);
        let phys_x = (x as f64 * scale).round() as i32;
        let phys_y = (y as f64 * scale).round() as i32;
        let inside_any = monitors.iter().any(|m| {
            let mx = m.position().x;
            let my = m.position().y;
            let mw = m.size().width as i32;
            let mh = m.size().height as i32;
            phys_x >= mx - 20 && phys_x <= mx + mw - 40 && phys_y >= my - 10 && phys_y <= my + mh - 40
        });
        if !inside_any {
            let min_x = (mon.position().x as f64 / scale) as i32;
            let min_y = (mon.position().y as f64 / scale) as i32;
            let max_x = min_x + ((mon.size().width as f64 / scale) as i32) - (logical_width as i32);
            let max_y = min_y + ((mon.size().height as f64 / scale) as i32) - (logical_height as i32);
            clamped_x = x.clamp(min_x + 12, max_x.max(min_x + 12));
            clamped_y = y.clamp(min_y + 48, max_y.max(min_y + 48));
        }
    }

    window
        .set_size(LogicalSize::new(logical_width, logical_height))
        .map_err(|e| e.to_string())?;
    window
        .set_position(LogicalPosition::new(clamped_x as f64, clamped_y as f64))
        .map_err(|e| e.to_string())?;
    Ok((clamped_x, clamped_y))
}

#[cfg(windows)]
fn friendly_app_label(app_id: &str) -> String {
    let clean = app_id.trim();
    if clean.is_empty() {
        return "Media".to_string();
    }
    let lower = clean.to_lowercase();
    if lower.contains("spotify") {
        return "Spotify".to_string();
    }
    if lower.contains("chrome") {
        return "Chrome".to_string();
    }
    if lower.contains("msedge") || lower.contains("edge") {
        return "Edge".to_string();
    }
    if lower.contains("firefox") {
        return "Firefox".to_string();
    }
    if lower.contains("vlc") {
        return "VLC".to_string();
    }
    clean
        .rsplit('\\')
        .next()
        .unwrap_or(clean)
        .split('!')
        .next()
        .unwrap_or(clean)
        .trim_end_matches(".exe")
        .to_string()
}

/// Query real Windows GSMTC with artwork, timeline position/duration, and multi-session enumeration.
pub fn query_native_media_state(preferred_source: Option<&str>) -> NativeMediaState {
    #[cfg(windows)]
    {
        use base64::{engine::general_purpose::STANDARD as B64, Engine as _};
        use windows::Media::Control::{
            GlobalSystemMediaTransportControlsSession,
            GlobalSystemMediaTransportControlsSessionManager,
            GlobalSystemMediaTransportControlsSessionPlaybackStatus,
        };
        use windows::Storage::Streams::DataReader;

        let Ok(op) = GlobalSystemMediaTransportControlsSessionManager::RequestAsync() else {
            return NativeMediaState::default();
        };
        let Ok(manager) = op.get() else {
            return NativeMediaState::default();
        };

        let mut sessions_summary: Vec<MediaSessionSummary> = Vec::new();
        let mut chosen: Option<GlobalSystemMediaTransportControlsSession> = None;
        let mut chosen_playing = false;

        if let Ok(list) = manager.GetSessions() {
            let count = list.Size().unwrap_or(0);
            for idx in 0..count {
                if let Ok(sess) = list.GetAt(idx) {
                    let app_id = sess
                        .SourceAppUserModelId()
                        .map(|s| s.to_string_lossy())
                        .unwrap_or_default();
                    let is_playing = sess
                        .GetPlaybackInfo()
                        .ok()
                        .and_then(|p| p.PlaybackStatus().ok())
                        .map(|s| s == GlobalSystemMediaTransportControlsSessionPlaybackStatus::Playing)
                        .unwrap_or(false);
                    sessions_summary.push(MediaSessionSummary {
                        source_app: app_id.clone(),
                        label: friendly_app_label(&app_id),
                        playing: is_playing,
                    });
                    if let Some(pref) = preferred_source {
                        let pref_low = pref.to_ascii_lowercase();
                        if !pref_low.is_empty() && app_id.to_ascii_lowercase().contains(&pref_low) {
                            // Prefer an actively playing matching session over a stale paused/zombie session
                            if chosen.is_none() || (is_playing && !chosen_playing) {
                                chosen = Some(sess);
                                chosen_playing = is_playing;
                            }
                        }
                    }
                }
            }
        }

        // Never silently fall back to an unrelated session (e.g. Chrome) when a specific source was requested
        let session = if preferred_source.map(|p| !p.trim().is_empty()).unwrap_or(false) {
            match chosen {
                Some(s) => s,
                None => return NativeMediaState { sessions: sessions_summary, ..NativeMediaState::default() },
            }
        } else {
            match chosen.or_else(|| manager.GetCurrentSession().ok()) {
                Some(s) => s,
                None => return NativeMediaState::default(),
            }
        };

        let source_app = session
            .SourceAppUserModelId()
            .map(|s| s.to_string_lossy())
            .unwrap_or_default();
        let playback = session.GetPlaybackInfo().ok();
        let playing = playback
            .as_ref()
            .and_then(|p| p.PlaybackStatus().ok())
            .map(|s| s == GlobalSystemMediaTransportControlsSessionPlaybackStatus::Playing)
            .unwrap_or(false);
        let controls = playback.as_ref().and_then(|p| p.Controls().ok());
        let can_play_pause = controls
            .as_ref()
            .and_then(|c| c.IsPlayPauseToggleEnabled().ok())
            .unwrap_or(true);
        let can_next = controls
            .as_ref()
            .and_then(|c| c.IsNextEnabled().ok())
            .unwrap_or(true);
        let can_previous = controls
            .as_ref()
            .and_then(|c| c.IsPreviousEnabled().ok())
            .unwrap_or(true);
        let can_seek = controls
            .as_ref()
            .and_then(|c| c.IsPlaybackPositionEnabled().ok())
            .unwrap_or(false);

        // Timeline position & duration (Windows TimeSpan uses 100-nanosecond ticks).
        // CRITICAL: GSMTC tl.Position() is the position at tl.LastUpdatedTime(), NOT live now!
        // While playing, extrapolate: actual_pos = pos + (now_utc - last_updated) * playback_rate.
        let playback_rate = playback
            .as_ref()
            .and_then(|p| p.PlaybackRate().ok())
            .and_then(|r| r.Value().ok())
            .filter(|r| *r >= 0.25 && *r <= 4.0)
            .unwrap_or(1.0);

        let (position_sec, duration_sec) = match session.GetTimelineProperties() {
            Ok(tl) => {
                let mut pos = tl
                    .Position()
                    .map(|t| (t.Duration as f64) / 10_000_000.0)
                    .unwrap_or(0.0);
                let end = tl
                    .EndTime()
                    .map(|t| (t.Duration as f64) / 10_000_000.0)
                    .unwrap_or(0.0);
                if playing {
                    if let Ok(last_upd) = tl.LastUpdatedTime() {
                        const UNIX_TO_WIN_EPOCH_100NS: i64 = 116_444_736_000_000_000;
                        if last_upd.UniversalTime > UNIX_TO_WIN_EPOCH_100NS {
                            if let Ok(since_unix) =
                                std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH)
                            {
                                let now_100ns =
                                    (since_unix.as_nanos() / 100) as i64 + UNIX_TO_WIN_EPOCH_100NS;
                                let elapsed =
                                    ((now_100ns - last_upd.UniversalTime) as f64) / 10_000_000.0;
                                if elapsed > 0.0 && elapsed < 86_400.0 {
                                    pos += elapsed * playback_rate;
                                }
                            }
                        }
                    }
                }
                let clamped_pos = if end > 0.0 {
                    pos.clamp(0.0, end)
                } else {
                    pos.max(0.0)
                };
                (clamped_pos, end.max(0.0))
            }
            Err(_) => (0.0, 0.0),
        };

        let (title, artist, album, artwork_data_url) =
            match session.TryGetMediaPropertiesAsync().and_then(|o| o.get()) {
                Ok(props) => {
                    let t = props.Title().map(|s| s.to_string_lossy()).unwrap_or_default();
                    let a = props.Artist().map(|s| s.to_string_lossy()).unwrap_or_default();
                    let al = props.AlbumTitle().map(|s| s.to_string_lossy()).unwrap_or_default();
                    // Read album artwork thumbnail stream safely (capped at 512 KB)
                    let art = props.Thumbnail().ok().and_then(|thumb_ref| {
                        let stream = thumb_ref.OpenReadAsync().ok()?.get().ok()?;
                        let size = stream.Size().ok()? as usize;
                        if size == 0 || size > 512 * 1024 {
                            return None;
                        }
                        let reader = DataReader::CreateDataReader(&stream).ok()?;
                        let loaded = reader.LoadAsync(size as u32).ok()?.get().ok()? as usize;
                        if loaded == 0 {
                            return None;
                        }
                        let mut bytes = vec![0u8; loaded];
                        reader.ReadBytes(&mut bytes).ok()?;
                        let mime = if bytes.starts_with(&[0x89, 0x50, 0x4E, 0x47]) {
                            "image/png"
                        } else {
                            "image/jpeg"
                        };
                        Some(format!("data:{mime};base64,{}", B64.encode(bytes)))
                    });
                    (t, a, al, art)
                }
                Err(_) => (String::new(), String::new(), String::new(), None),
            };

        return NativeMediaState {
            available: !title.is_empty() || !source_app.is_empty(),
            playing,
            title,
            artist,
            album,
            source_app,
            artwork_data_url,
            position_sec,
            duration_sec,
            can_play_pause,
            can_next,
            can_previous,
            can_seek,
            sessions: sessions_summary,
        };
    }
    #[cfg(not(windows))]
    {
        let _ = preferred_source;
        NativeMediaState::default()
    }
}

/// Send a non-toggling native Play command (`TryPlayAsync`) to the matching Windows GSMTC session.
/// Safe to retry when Spotify loaded a track in Paused state — can NEVER accidentally pause playback.
pub fn try_play_native_media(preferred_source: Option<&str>) -> bool {
    #[cfg(windows)]
    {
        use windows::Media::Control::{
            GlobalSystemMediaTransportControlsSession,
            GlobalSystemMediaTransportControlsSessionManager,
            GlobalSystemMediaTransportControlsSessionPlaybackStatus,
        };
        let Ok(manager) = GlobalSystemMediaTransportControlsSessionManager::RequestAsync()
            .and_then(|op| op.get())
        else {
            return false;
        };
        let mut chosen: Option<GlobalSystemMediaTransportControlsSession> = None;
        if let Ok(list) = manager.GetSessions() {
            let count = list.Size().unwrap_or(0);
            for idx in 0..count {
                if let Ok(sess) = list.GetAt(idx) {
                    let app_id = sess
                        .SourceAppUserModelId()
                        .map(|s| s.to_string_lossy())
                        .unwrap_or_default();
                    if let Some(pref) = preferred_source {
                        let pref_low = pref.to_ascii_lowercase();
                        if !pref_low.is_empty() && app_id.to_ascii_lowercase().contains(&pref_low) {
                            let is_playing = sess
                                .GetPlaybackInfo()
                                .ok()
                                .and_then(|p| p.PlaybackStatus().ok())
                                .map(|s| s == GlobalSystemMediaTransportControlsSessionPlaybackStatus::Playing)
                                .unwrap_or(false);
                            if is_playing {
                                return true;
                            }
                            chosen = Some(sess);
                        }
                    }
                }
            }
        }
        if let Some(sess) = chosen {
            return sess.TryPlayAsync().and_then(|op| op.get()).unwrap_or(false);
        }
        false
    }
    #[cfg(not(windows))]
    {
        let _ = preferred_source;
        false
    }
}

/// Send native transport command (play_pause | next | previous) to the selected Windows GSMTC session.
pub fn control_native_media(action: &str, preferred_source: Option<&str>) -> Result<bool, String> {
    #[cfg(windows)]
    {
        use windows::Media::Control::GlobalSystemMediaTransportControlsSessionManager;
        let manager = GlobalSystemMediaTransportControlsSessionManager::RequestAsync()
            .map_err(|e| e.to_string())?
            .get()
            .map_err(|e| e.to_string())?;

        let mut target = None;
        if let Some(pref) = preferred_source {
            let pref_low = pref.trim().to_ascii_lowercase();
            if !pref_low.is_empty() {
                if let Ok(list) = manager.GetSessions() {
                    let n = list.Size().unwrap_or(0);
                    for i in 0..n {
                        if let Ok(s) = list.GetAt(i) {
                            let id = s.SourceAppUserModelId().map(|v| v.to_string_lossy()).unwrap_or_default();
                            let id_low = id.to_ascii_lowercase();
                            if id_low == pref_low || id_low.contains(&pref_low) {
                                target = Some(s);
                                break;
                            }
                        }
                    }
                }
            }
        }
        let session = match target {
            Some(s) => s,
            None => manager.GetCurrentSession().map_err(|e| e.to_string())?,
        };
        let ok = match action {
            "play_pause" => session
                .TryTogglePlayPauseAsync()
                .map_err(|e| e.to_string())?
                .get()
                .map_err(|e| e.to_string())?,
            "pause" => session
                .TryPauseAsync()
                .map_err(|e| e.to_string())?
                .get()
                .map_err(|e| e.to_string())?,
            "resume" | "play" => session
                .TryPlayAsync()
                .map_err(|e| e.to_string())?
                .get()
                .map_err(|e| e.to_string())?,
            "next" => session
                .TrySkipNextAsync()
                .map_err(|e| e.to_string())?
                .get()
                .map_err(|e| e.to_string())?,
            "previous" => session
                .TrySkipPreviousAsync()
                .map_err(|e| e.to_string())?
                .get()
                .map_err(|e| e.to_string())?,
            _ => return Err(format!("Unsupported media action: {action}")),
        };
        Ok(ok)
    }
    #[cfg(not(windows))]
    {
        let _ = (action, preferred_source);
        Ok(false)
    }
}

/// Seek the active Windows GSMTC session to `position_sec` seconds (if supported by the player).
pub fn seek_native_media(position_sec: f64, preferred_source: Option<&str>) -> Result<bool, String> {
    #[cfg(windows)]
    {
        use windows::Media::Control::GlobalSystemMediaTransportControlsSessionManager;
        let manager = GlobalSystemMediaTransportControlsSessionManager::RequestAsync()
            .map_err(|e| e.to_string())?
            .get()
            .map_err(|e| e.to_string())?;

        let mut target = None;
        if let Some(pref) = preferred_source {
            let pref_low = pref.to_ascii_lowercase();
            if !pref_low.is_empty() {
                if let Ok(list) = manager.GetSessions() {
                    let n = list.Size().unwrap_or(0);
                    for i in 0..n {
                        if let Ok(s) = list.GetAt(i) {
                            let id = s.SourceAppUserModelId().map(|v| v.to_string_lossy()).unwrap_or_default();
                            if id.to_ascii_lowercase().contains(&pref_low) {
                                target = Some(s);
                                break;
                            }
                        }
                    }
                }
            }
        }
        let session = if preferred_source.map(|p| !p.trim().is_empty()).unwrap_or(false) {
            target.ok_or_else(|| "preferred_media_session_not_found".to_string())?
        } else {
            match target {
                Some(s) => s,
                None => manager.GetCurrentSession().map_err(|e| e.to_string())?,
            }
        };
        let ticks = (position_sec.max(0.0) * 10_000_000.0) as i64;
        let ok = session
            .TryChangePlaybackPositionAsync(ticks)
            .map_err(|e| e.to_string())?
            .get()
            .map_err(|e| e.to_string())?;
        Ok(ok)
    }
    #[cfg(not(windows))]
    {
        let _ = (position_sec, preferred_source);
        Ok(false)
    }
}

/// Read UTF-16 text from the native Windows clipboard (safe, non-panicking).
pub fn read_clipboard_text() -> Option<String> {
    #[cfg(windows)]
    {
        use windows::Win32::Foundation::{HANDLE, HGLOBAL, HWND};
        use windows::Win32::System::DataExchange::{
            CloseClipboard, GetClipboardData, IsClipboardFormatAvailable, OpenClipboard,
        };
        use windows::Win32::System::Memory::{GlobalLock, GlobalUnlock};

        const CF_UNICODETEXT: u32 = 13;

        unsafe {
            if IsClipboardFormatAvailable(CF_UNICODETEXT).is_err() {
                return None;
            }
            if OpenClipboard(HWND(std::ptr::null_mut())).is_err() {
                return None;
            }
            let result = (|| {
                let handle: HANDLE = GetClipboardData(CF_UNICODETEXT).ok()?;
                if handle.0.is_null() {
                    return None;
                }
                let hglobal = HGLOBAL(handle.0);
                let ptr = GlobalLock(hglobal) as *const u16;
                if ptr.is_null() {
                    return None;
                }
                let mut len = 0usize;
                while *ptr.add(len) != 0 && len < 65_536 {
                    len += 1;
                }
                let slice = std::slice::from_raw_parts(ptr, len);
                let text = String::from_utf16_lossy(slice);
                let _ = GlobalUnlock(hglobal);
                Some(text)
            })();
            let _ = CloseClipboard();
            result
        }
    }
    #[cfg(not(windows))]
    {
        None
    }
}

/// Write UTF-16 text to the native Windows clipboard.
pub fn write_clipboard_text(text: &str) -> Result<(), String> {
    #[cfg(windows)]
    {
        use windows::Win32::Foundation::{HANDLE, HWND};
        use windows::Win32::System::DataExchange::{
            CloseClipboard, EmptyClipboard, OpenClipboard, SetClipboardData,
        };
        use windows::Win32::System::Memory::{GlobalAlloc, GlobalLock, GlobalUnlock, GMEM_MOVEABLE};

        const CF_UNICODETEXT: u32 = 13;

        let wide: Vec<u16> = text.encode_utf16().chain(std::iter::once(0)).collect();
        let byte_len = wide.len() * std::mem::size_of::<u16>();

        unsafe {
            OpenClipboard(HWND(std::ptr::null_mut())).map_err(|e| e.to_string())?;
            let res = (|| -> Result<(), String> {
                EmptyClipboard().map_err(|e| e.to_string())?;
                let hmem = GlobalAlloc(GMEM_MOVEABLE, byte_len).map_err(|e| e.to_string())?;
                let ptr = GlobalLock(hmem) as *mut u16;
                if ptr.is_null() {
                    return Err("GlobalLock failed".to_string());
                }
                std::ptr::copy_nonoverlapping(wide.as_ptr(), ptr, wide.len());
                let _ = GlobalUnlock(hmem);
                SetClipboardData(CF_UNICODETEXT, HANDLE(hmem.0)).map_err(|e| e.to_string())?;
                Ok(())
            })();
            let _ = CloseClipboard();
            res
        }
    }
    #[cfg(not(windows))]
    {
        let _ = text;
        Ok(())
    }
}

/// Read copied file paths (CF_HDROP) from the native Windows clipboard (works for ANY file type).
pub fn read_clipboard_files() -> Option<Vec<String>> {
    #[cfg(windows)]
    {
        use windows::Win32::Foundation::{HANDLE, HWND};
        use windows::Win32::System::DataExchange::{
            CloseClipboard, GetClipboardData, IsClipboardFormatAvailable, OpenClipboard,
        };
        use windows::Win32::UI::Shell::{DragQueryFileW, HDROP};

        const CF_HDROP: u32 = 15;

        unsafe {
            if IsClipboardFormatAvailable(CF_HDROP).is_err() {
                return None;
            }
            if OpenClipboard(HWND(std::ptr::null_mut())).is_err() {
                return None;
            }
            let result = (|| {
                let handle: HANDLE = GetClipboardData(CF_HDROP).ok()?;
                if handle.0.is_null() {
                    return None;
                }
                let hdrop = HDROP(handle.0);
                let count = DragQueryFileW(hdrop, 0xFFFF_FFFF, None);
                if count == 0 {
                    return None;
                }
                let mut paths = Vec::with_capacity(count.min(32) as usize);
                for i in 0..count.min(32) {
                    let len = DragQueryFileW(hdrop, i, None);
                    if len == 0 {
                        continue;
                    }
                    let mut buf = vec![0u16; (len + 1) as usize];
                    let written = DragQueryFileW(hdrop, i, Some(&mut buf));
                    if written > 0 {
                        let s = String::from_utf16_lossy(&buf[..written as usize]);
                        if !s.is_empty() {
                            paths.push(s);
                        }
                    }
                }
                if paths.is_empty() {
                    None
                } else {
                    Some(paths)
                }
            })();
            let _ = CloseClipboard();
            result
        }
    }
    #[cfg(not(windows))]
    {
        None
    }
}

/// Write file paths (CF_HDROP) to the native Windows clipboard so Ctrl+V pastes any file type anywhere.
pub fn write_clipboard_files(paths: &[String]) -> Result<(), String> {
    #[cfg(windows)]
    {
        use windows::Win32::Foundation::{BOOL, HANDLE, HWND, POINT};
        use windows::Win32::System::DataExchange::{
            CloseClipboard, EmptyClipboard, OpenClipboard, SetClipboardData,
        };
        use windows::Win32::System::Memory::{
            GlobalAlloc, GlobalLock, GlobalUnlock, GMEM_MOVEABLE, GMEM_ZEROINIT,
        };
        use windows::Win32::UI::Shell::DROPFILES;

        const CF_HDROP: u32 = 15;
        if paths.is_empty() {
            return Err("No file paths to copy".to_string());
        }

        let mut wide: Vec<u16> = Vec::new();
        for p in paths {
            wide.extend(p.encode_utf16());
            wide.push(0);
        }
        wide.push(0); // double null terminator

        let header_size = std::mem::size_of::<DROPFILES>();
        let data_bytes = wide.len() * std::mem::size_of::<u16>();
        let total_bytes = header_size + data_bytes;

        unsafe {
            OpenClipboard(HWND(std::ptr::null_mut())).map_err(|e| e.to_string())?;
            let res = (|| -> Result<(), String> {
                EmptyClipboard().map_err(|e| e.to_string())?;
                let hmem = GlobalAlloc(GMEM_MOVEABLE | GMEM_ZEROINIT, total_bytes)
                    .map_err(|e| e.to_string())?;
                let ptr = GlobalLock(hmem) as *mut u8;
                if ptr.is_null() {
                    return Err("GlobalLock failed".to_string());
                }
                let dropfiles = DROPFILES {
                    pFiles: header_size as u32,
                    pt: POINT { x: 0, y: 0 },
                    fNC: BOOL(0),
                    fWide: BOOL(1),
                };
                std::ptr::write(ptr as *mut DROPFILES, dropfiles);
                std::ptr::copy_nonoverlapping(
                    wide.as_ptr() as *const u8,
                    ptr.add(header_size),
                    data_bytes,
                );
                let _ = GlobalUnlock(hmem);
                SetClipboardData(CF_HDROP, HANDLE(hmem.0)).map_err(|e| e.to_string())?;
                Ok(())
            })();
            let _ = CloseClipboard();
            res
        }
    }
    #[cfg(not(windows))]
    {
        let _ = paths;
        Ok(())
    }
}

/// Return (mon_x, mon_y, mon_w, scale_factor) in physical pixels for the selected monitor.
pub fn get_monitor_top_metrics(window: &WebviewWindow, monitor_index: usize) -> (i32, i32, i32, f64) {
    let monitors = window.available_monitors().unwrap_or_default();
    let cur = window.current_monitor().ok().flatten();
    let target = monitors.get(monitor_index).or(cur.as_ref()).or_else(|| monitors.first());
    if let Some(m) = target {
        return (
            m.position().x,
            m.position().y,
            m.size().width as i32,
            m.scale_factor(),
        );
    }
    (0, 0, 1920, 1.0)
}

/// Enable or disable Windows startup via HKCU\...\Run (real Windows registry integration).
pub fn apply_start_with_windows(enabled: bool) {
    #[cfg(windows)]
    {
        use std::os::windows::process::CommandExt;
        use std::process::Command;
        const CREATE_NO_WINDOW: u32 = 0x0800_0000;

        let key = r"HKCU\Software\Microsoft\Windows\CurrentVersion\Run";
        if enabled {
            if let Ok(exe) = std::env::current_exe() {
                let exe_str = exe.to_string_lossy();
                // Avoid registering a debug binary that depends on Vite dev server (:1420)
                if exe_str.to_lowercase().contains("\\target\\debug\\") {
                    return;
                }
                let val = format!("\"{exe_str}\"");
                let _ = Command::new("reg.exe")
                    .args(["add", key, "/v", "FridayDesktop", "/t", "REG_SZ", "/d", &val, "/f"])
                    .creation_flags(CREATE_NO_WINDOW)
                    .output();
            }
        } else {
            let _ = Command::new("reg.exe")
                .args(["delete", key, "/v", "FridayDesktop", "/f"])
                .creation_flags(CREATE_NO_WINDOW)
                .output();
        }
    }
    #[cfg(not(windows))]
    {
        let _ = enabled;
    }
}

/// Query real Windows Caps Lock toggle state via GetKeyState(VK_CAPITAL).
pub fn is_caps_lock_on() -> bool {
    #[cfg(windows)]
    unsafe {
        use windows::Win32::UI::Input::KeyboardAndMouse::GetKeyState;
        (GetKeyState(0x14) & 1) != 0
    }
    #[cfg(not(windows))]
    {
        false
    }
}

/// Query real Windows AC/Battery status via GetSystemPowerStatus -> (ac_online, battery_percent).
pub fn get_power_hud_state() -> Option<(bool, Option<u8>)> {
    #[cfg(windows)]
    unsafe {
        use windows::Win32::System::Power::{GetSystemPowerStatus, SYSTEM_POWER_STATUS};
        let mut sps = SYSTEM_POWER_STATUS::default();
        if GetSystemPowerStatus(&mut sps).is_ok() {
            let ac_online = sps.ACLineStatus == 1;
            let pct = if sps.BatteryLifePercent <= 100 {
                Some(sps.BatteryLifePercent)
            } else {
                None
            };
            return Some((ac_online, pct));
        }
        None
    }
    #[cfg(not(windows))]
    {
        None
    }
}

/// Query real Windows master audio volume (0..=100) and mute state via CoreAudio IAudioEndpointVolume.
/// Uses a thread-local COM endpoint cache (dropped & refreshed on error) so 350ms HUD polling never
/// leaks or repeatedly constructs `MMDeviceEnumerator` COM proxies.
pub fn get_master_volume() -> Option<(u8, bool)> {
    #[cfg(windows)]
    unsafe {
        use std::cell::RefCell;
        use windows::Win32::Media::Audio::Endpoints::IAudioEndpointVolume;
        use windows::Win32::Media::Audio::{
            eConsole, eRender, IMMDeviceEnumerator, MMDeviceEnumerator,
        };
        use windows::Win32::System::Com::{
            CoCreateInstance, CoInitializeEx, CLSCTX_ALL, COINIT_MULTITHREADED,
        };

        thread_local! {
            static CACHED_COM: RefCell<Option<(IMMDeviceEnumerator, IAudioEndpointVolume)>> =
                const { RefCell::new(None) };
        }

        CACHED_COM.with(|cell| {
            let mut slot = cell.borrow_mut();
            if slot.is_none() {
                let _ = CoInitializeEx(None, COINIT_MULTITHREADED);
                let enumerator: IMMDeviceEnumerator =
                    CoCreateInstance(&MMDeviceEnumerator, None, CLSCTX_ALL).ok()?;
                let device = enumerator.GetDefaultAudioEndpoint(eRender, eConsole).ok()?;
                let endpoint: IAudioEndpointVolume = device.Activate(CLSCTX_ALL, None).ok()?;
                *slot = Some((enumerator, endpoint));
            }
            let (enumerator, endpoint) = slot.as_ref()?;
            let read_pair = (|| -> windows::core::Result<(u8, bool)> {
                let scalar = endpoint.GetMasterVolumeLevelScalar()?;
                let muted = endpoint.GetMute()?.as_bool();
                Ok(((scalar.clamp(0.0, 1.0) * 100.0).round() as u8, muted))
            })();
            if let Ok(val) = read_pair {
                return Some(val);
            }
            // Device likely changed — refresh endpoint once before giving up
            let device = enumerator.GetDefaultAudioEndpoint(eRender, eConsole).ok();
            if let Some(dev) = device {
                if let Ok(new_ep) = dev.Activate::<IAudioEndpointVolume>(CLSCTX_ALL, None) {
                    if let (Ok(scalar), Ok(muted)) = (new_ep.GetMasterVolumeLevelScalar(), new_ep.GetMute()) {
                        let res = ((scalar.clamp(0.0, 1.0) * 100.0).round() as u8, muted.as_bool());
                        slot.as_mut().unwrap().1 = new_ep;
                        return Some(res);
                    }
                }
            }
            *slot = None;
            None
        })
    }
    #[cfg(not(windows))]
    {
        None
    }
}

/// Set real Windows master audio volume (0..=100) via CoreAudio IAudioEndpointVolume.
pub fn set_master_volume(level: u8) -> Result<u8, String> {
    #[cfg(windows)]
    unsafe {
        use windows::Win32::Media::Audio::Endpoints::IAudioEndpointVolume;
        use windows::Win32::Media::Audio::{
            eConsole, eRender, IMMDeviceEnumerator, MMDeviceEnumerator,
        };
        use windows::Win32::System::Com::{
            CoCreateInstance, CoInitializeEx, CLSCTX_ALL, COINIT_MULTITHREADED,
        };

        let clamped = level.min(100);
        let _ = CoInitializeEx(None, COINIT_MULTITHREADED);
        let enumerator: IMMDeviceEnumerator =
            CoCreateInstance(&MMDeviceEnumerator, None, CLSCTX_ALL).map_err(|e| e.to_string())?;
        let device = enumerator
            .GetDefaultAudioEndpoint(eRender, eConsole)
            .map_err(|e| e.to_string())?;
        let endpoint: IAudioEndpointVolume =
            device.Activate(CLSCTX_ALL, None).map_err(|e| e.to_string())?;
        endpoint
            .SetMasterVolumeLevelScalar(clamped as f32 / 100.0, std::ptr::null())
            .map_err(|e| e.to_string())?;
        if clamped > 0 {
            let _ = endpoint.SetMute(false, std::ptr::null());
        }
        Ok(clamped)
    }
    #[cfg(not(windows))]
    {
        Ok(level.min(100))
    }
}

/// Toggle real Windows master audio mute via CoreAudio IAudioEndpointVolume.
pub fn toggle_master_mute() -> Result<bool, String> {
    #[cfg(windows)]
    unsafe {
        use windows::Win32::Media::Audio::Endpoints::IAudioEndpointVolume;
        use windows::Win32::Media::Audio::{
            eConsole, eRender, IMMDeviceEnumerator, MMDeviceEnumerator,
        };
        use windows::Win32::System::Com::{
            CoCreateInstance, CoInitializeEx, CLSCTX_ALL, COINIT_MULTITHREADED,
        };

        let _ = CoInitializeEx(None, COINIT_MULTITHREADED);
        let enumerator: IMMDeviceEnumerator =
            CoCreateInstance(&MMDeviceEnumerator, None, CLSCTX_ALL).map_err(|e| e.to_string())?;
        let device = enumerator
            .GetDefaultAudioEndpoint(eRender, eConsole)
            .map_err(|e| e.to_string())?;
        let endpoint: IAudioEndpointVolume =
            device.Activate(CLSCTX_ALL, None).map_err(|e| e.to_string())?;
        let next = !endpoint.GetMute().map_err(|e| e.to_string())?.as_bool();
        endpoint.SetMute(next, std::ptr::null()).map_err(|e| e.to_string())?;
        Ok(next)
    }
    #[cfg(not(windows))]
    {
        Ok(false)
    }
}

/// Explicitly set Windows CoreAudio master mute state (true = muted, false = unmuted).
pub fn set_master_mute(muted: bool) -> Result<bool, String> {
    #[cfg(windows)]
    unsafe {
        use windows::Win32::Media::Audio::Endpoints::IAudioEndpointVolume;
        use windows::Win32::Media::Audio::{eConsole, eRender, IMMDeviceEnumerator, MMDeviceEnumerator};
        use windows::Win32::System::Com::{
            CoCreateInstance, CoInitializeEx, CLSCTX_ALL, COINIT_MULTITHREADED,
        };

        let _ = CoInitializeEx(None, COINIT_MULTITHREADED);
        let enumerator: IMMDeviceEnumerator =
            CoCreateInstance(&MMDeviceEnumerator, None, CLSCTX_ALL).map_err(|e| e.to_string())?;
        let device = enumerator
            .GetDefaultAudioEndpoint(eRender, eConsole)
            .map_err(|e| e.to_string())?;
        let endpoint: IAudioEndpointVolume =
            device.Activate(CLSCTX_ALL, None).map_err(|e| e.to_string())?;
        endpoint
            .SetMute(muted, std::ptr::null())
            .map_err(|e| e.to_string())?;
        Ok(muted)
    }
    #[cfg(not(windows))]
    {
        Ok(muted)
    }
}

/// Lock the Windows workstation immediately via native user32.dll.
pub fn lock_workstation() -> Result<(), String> {
    #[cfg(windows)]
    {
        use std::os::windows::process::CommandExt;
        const CREATE_NO_WINDOW: u32 = 0x0800_0000;
        std::process::Command::new("rundll32.exe")
            .args(["user32.dll,LockWorkStation"])
            .creation_flags(CREATE_NO_WINDOW)
            .spawn()
            .map(|_| ())
            .map_err(|e| e.to_string())
    }
    #[cfg(not(windows))]
    {
        Err("Lock workstation is only supported on Windows".to_string())
    }
}

/// Capture the primary Windows display via native Win32 GDI BitBlt and save to Pictures\Screenshots.
pub fn capture_screen_to_file() -> Result<String, String> {
    #[cfg(windows)]
    unsafe {
        use windows::Win32::Graphics::Gdi::{
            BitBlt, CreateCompatibleBitmap, CreateCompatibleDC, DeleteDC, DeleteObject, GetDC,
            GetDIBits, ReleaseDC, SelectObject, BITMAPINFO, BITMAPINFOHEADER, BI_RGB,
            DIB_RGB_COLORS, SRCCOPY,
        };
        use windows::Win32::UI::WindowsAndMessaging::{GetSystemMetrics, SM_CXSCREEN, SM_CYSCREEN};

        let w = GetSystemMetrics(SM_CXSCREEN);
        let h = GetSystemMetrics(SM_CYSCREEN);
        if w <= 0 || h <= 0 {
            return Err("Could not read primary screen dimensions".to_string());
        }

        let hdc_screen = GetDC(None);
        if hdc_screen.0.is_null() {
            return Err("GetDC failed".to_string());
        }
        let hdc_mem = CreateCompatibleDC(hdc_screen);
        let hbm = CreateCompatibleBitmap(hdc_screen, w, h);
        let old = SelectObject(hdc_mem, hbm);
        let blt_ok = BitBlt(hdc_mem, 0, 0, w, h, hdc_screen, 0, 0, SRCCOPY).is_ok();

        let mut bmi = BITMAPINFO {
            bmiHeader: BITMAPINFOHEADER {
                biSize: std::mem::size_of::<BITMAPINFOHEADER>() as u32,
                biWidth: w,
                biHeight: h,
                biPlanes: 1,
                biBitCount: 24,
                biCompression: BI_RGB.0,
                ..Default::default()
            },
            ..Default::default()
        };

        let row_stride = ((w as usize * 3 + 3) / 4) * 4;
        let img_bytes = row_stride * (h as usize);
        let mut pixels = vec![0u8; img_bytes];
        let lines = if blt_ok {
            GetDIBits(
                hdc_mem,
                hbm,
                0,
                h as u32,
                Some(pixels.as_mut_ptr() as *mut _),
                &mut bmi,
                DIB_RGB_COLORS,
            )
        } else {
            0
        };

        SelectObject(hdc_mem, old);
        let _ = DeleteObject(hbm);
        let _ = DeleteDC(hdc_mem);
        ReleaseDC(None, hdc_screen);

        if lines <= 0 {
            return Err("Screen capture failed".to_string());
        }

        let file_size = 54 + img_bytes as u32;
        let mut bmp = Vec::with_capacity(file_size as usize);
        bmp.extend_from_slice(b"BM");
        bmp.extend_from_slice(&file_size.to_le_bytes());
        bmp.extend_from_slice(&0u32.to_le_bytes());
        bmp.extend_from_slice(&54u32.to_le_bytes());
        bmp.extend_from_slice(&40u32.to_le_bytes());
        bmp.extend_from_slice(&w.to_le_bytes());
        bmp.extend_from_slice(&h.to_le_bytes());
        bmp.extend_from_slice(&1u16.to_le_bytes());
        bmp.extend_from_slice(&24u16.to_le_bytes());
        bmp.extend_from_slice(&0u32.to_le_bytes());
        bmp.extend_from_slice(&(img_bytes as u32).to_le_bytes());
        bmp.extend_from_slice(&0i32.to_le_bytes());
        bmp.extend_from_slice(&0i32.to_le_bytes());
        bmp.extend_from_slice(&0u32.to_le_bytes());
        bmp.extend_from_slice(&0u32.to_le_bytes());
        bmp.extend_from_slice(&pixels);

        let user_profile = std::env::var("USERPROFILE").unwrap_or_else(|_| ".".to_string());
        let dir = std::path::PathBuf::from(user_profile)
            .join("Pictures")
            .join("Screenshots");
        let _ = std::fs::create_dir_all(&dir);
        let ts = std::time::SystemTime::now()
            .duration_since(std::time::UNIX_EPOCH)
            .map(|d| d.as_secs())
            .unwrap_or(0);
        let out_path = dir.join(format!("Friday_Screenshot_{ts}.bmp"));
        std::fs::write(&out_path, &bmp).map_err(|e| e.to_string())?;
        Ok(out_path.to_string_lossy().to_string())
    }
    #[cfg(not(windows))]
    {
        Err("Screen capture is only supported on Windows".to_string())
    }
}

/// Query real foreground window title on Windows (opt-in via permissions.activeWindowMetadata).
pub fn get_foreground_window_title() -> Option<String> {
    #[cfg(windows)]
    unsafe {
        use windows::Win32::UI::WindowsAndMessaging::{GetForegroundWindow, GetWindowTextW};
        let hwnd = GetForegroundWindow();
        if hwnd.0.is_null() {
            return None;
        }
        let mut buf = [0u16; 256];
        let len = GetWindowTextW(hwnd, &mut buf);
        if len <= 0 {
            return None;
        }
        let title = String::from_utf16_lossy(&buf[..len as usize]).trim().to_string();
        if title.is_empty() || title.contains("Friday Island") || title.contains("Friday Companion") {
            return None;
        }
        Some(title)
    }
    #[cfg(not(windows))]
    {
        None
    }
}

/// Native global hotkey actions registered in one lightweight Win32 WM_HOTKEY thread.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum GlobalHotkeyAction {
    QuickLaunch,    // Alt+Space
    VoicePushTalk,  // Alt+V (works even during Game Mode!)
    ToggleGameMode, // Ctrl+Alt+G
    QuickCapture,   // Alt+Shift+C
}

/// Spawn a dedicated native Win32 thread listening for global hotkeys (`Alt+Space`, `Alt+V`, `Ctrl+Alt+G`, `Alt+Shift+C`).
pub fn spawn_global_hotkey_listener<F>(on_trigger: F)
where
    F: Fn(GlobalHotkeyAction) + Send + 'static,
{
    #[cfg(windows)]
    std::thread::spawn(move || unsafe {
        use windows::Win32::Foundation::HWND;
        use windows::Win32::UI::Input::KeyboardAndMouse::{
            RegisterHotKey, MOD_ALT, MOD_CONTROL, MOD_NOREPEAT, MOD_SHIFT,
        };
        use windows::Win32::UI::WindowsAndMessaging::{GetMessageW, MSG, WM_HOTKEY};

        const HK_QUICK_LAUNCH: i32 = 0xF41D;
        const HK_VOICE_PTT: i32 = 0xF41E;
        const HK_GAME_MODE: i32 = 0xF41F;
        const HK_QUICK_CAPTURE: i32 = 0xF420;
        const VK_SPACE: u32 = 0x20;
        const VK_V: u32 = 0x56;
        const VK_G: u32 = 0x47;
        const VK_C: u32 = 0x43;

        let _ = RegisterHotKey(
            HWND(std::ptr::null_mut()),
            HK_QUICK_LAUNCH,
            MOD_ALT | MOD_NOREPEAT,
            VK_SPACE,
        );
        let _ = RegisterHotKey(
            HWND(std::ptr::null_mut()),
            HK_VOICE_PTT,
            MOD_ALT | MOD_NOREPEAT,
            VK_V,
        );
        let _ = RegisterHotKey(
            HWND(std::ptr::null_mut()),
            HK_GAME_MODE,
            MOD_CONTROL | MOD_ALT | MOD_NOREPEAT,
            VK_G,
        );
        let _ = RegisterHotKey(
            HWND(std::ptr::null_mut()),
            HK_QUICK_CAPTURE,
            MOD_ALT | MOD_SHIFT | MOD_NOREPEAT,
            VK_C,
        );

        let mut msg = MSG::default();
        while GetMessageW(&mut msg, HWND(std::ptr::null_mut()), 0, 0).as_bool() {
            if msg.message == WM_HOTKEY {
                match msg.wParam.0 as i32 {
                    HK_QUICK_LAUNCH => on_trigger(GlobalHotkeyAction::QuickLaunch),
                    HK_VOICE_PTT => on_trigger(GlobalHotkeyAction::VoicePushTalk),
                    HK_GAME_MODE => on_trigger(GlobalHotkeyAction::ToggleGameMode),
                    HK_QUICK_CAPTURE => on_trigger(GlobalHotkeyAction::QuickCapture),
                    _ => {}
                }
            }
        }
    });
    #[cfg(not(windows))]
    {
        let _ = on_trigger;
    }
}

/// Spawn a lightweight native Windows listener combining:
/// 1. CoreAudio `IMMNotificationClient` (default capture device change, device state/add/remove, format change)
/// 2. Hidden top-level Win32 message window for `WM_POWERBROADCAST` (sleep/resume/display-off/on)
///    and `WM_WTSSESSION_CHANGE` (`WTS_SESSION_LOCK` / `WTS_SESSION_UNLOCK`).
pub fn spawn_windows_audio_power_watcher() -> Receiver<SystemLifecycleEvent> {
    let (tx, rx) = mpsc::sync_channel::<SystemLifecycleEvent>(64);

    #[cfg(windows)]
    {
        std::thread::Builder::new()
            .name("friday-win-audio-power".to_string())
            .spawn(move || unsafe {
                use std::ffi::c_void;
                use std::sync::OnceLock;
                use windows::core::{implement, w, GUID, PCWSTR};
                use windows::Win32::Foundation::{HANDLE, HWND, LPARAM, LRESULT, WPARAM};
                use windows::Win32::Media::Audio::{
                    eCapture, eCommunications, eConsole, EDataFlow, ERole, IMMDeviceEnumerator,
                    IMMEndpoint, IMMNotificationClient, IMMNotificationClient_Impl,
                    MMDeviceEnumerator, DEVICE_STATE, DEVICE_STATE_ACTIVE, DEVICE_STATE_DISABLED,
                    DEVICE_STATE_NOTPRESENT, DEVICE_STATE_UNPLUGGED,
                };
                use windows::Win32::System::Com::{
                    CoCreateInstance, CoInitializeEx, CLSCTX_ALL, COINIT_APARTMENTTHREADED,
                    STGM_READ,
                };
                use windows::Win32::System::LibraryLoader::GetModuleHandleW;
                use windows::Win32::System::Power::{
                    RegisterPowerSettingNotification, POWERBROADCAST_SETTING,
                };
                use windows::Win32::UI::Shell::PropertiesSystem::{IPropertyStore, PROPERTYKEY};
                use windows::Win32::UI::WindowsAndMessaging::{
                    CreateWindowExW, DefWindowProcW, DispatchMessageW, GetMessageW,
                    RegisterClassW, TranslateMessage, DEVICE_NOTIFY_WINDOW_HANDLE, MSG,
                    WM_POWERBROADCAST, WNDCLASSW, WS_OVERLAPPED,
                };

                #[link(name = "wtsapi32")]
                extern "system" {
                    fn WTSRegisterSessionNotification(hwnd: *mut c_void, dw_flags: u32) -> i32;
                }

                const WM_WTSSESSION_CHANGE: u32 = 0x02B1;
                const WTS_SESSION_LOCK: usize = 0x7;
                const WTS_SESSION_UNLOCK: usize = 0x8;
                const PBT_APMSUSPEND: usize = 0x0004;
                const PBT_APMRESUMESUSPEND: usize = 0x0007;
                const PBT_APMRESUMEAUTOMATIC: usize = 0x0012;
                const PBT_POWERSETTINGCHANGE: usize = 0x8013;

                // GUID_CONSOLE_DISPLAY_STATE {6FE69556-704A-47A0-8F24-C28D936FDA47}
                const GUID_CONSOLE_DISPLAY_STATE: GUID =
                    GUID::from_u128(0x6fe69556_704a_47a0_8f24_c28d936fda47);

                // PKEY_Device_FriendlyName {A45C254E-DF1C-4EFD-8020-67D146A850E0}, 14
                const PKEY_DEVICE_FRIENDLY_NAME: PROPERTYKEY = PROPERTYKEY {
                    fmtid: GUID::from_u128(0xa45c254e_df1c_4efd_8020_67d146a850e0),
                    pid: 14,
                };
                // PKEY_AudioEngine_DeviceFormat {F19F064D-082C-4E27-BC73-6882A1BB8E4C}, 0
                const PKEY_AUDIO_DEVICE_FORMAT: PROPERTYKEY = PROPERTYKEY {
                    fmtid: GUID::from_u128(0xf19f064d_082c_4e27_bc73_6882a1bb8e4c),
                    pid: 0,
                };

                static POWER_TX: OnceLock<SyncSender<SystemLifecycleEvent>> = OnceLock::new();
                let _ = POWER_TX.set(tx.clone());

                fn resolve_capture_device_info(
                    enumerator: &IMMDeviceEnumerator,
                    dev_id: PCWSTR,
                ) -> (bool, String, String) {
                    unsafe {
                        let id_str = if dev_id.is_null() {
                            String::new()
                        } else {
                            dev_id.to_string().unwrap_or_default()
                        };
                        if id_str.is_empty() {
                            return (false, id_str, String::new());
                        }
                        let Ok(dev) = enumerator.GetDevice(dev_id) else {
                            return (false, id_str, String::new());
                        };
                        let is_capture = windows::core::Interface::cast::<IMMEndpoint>(&dev)
                            .and_then(|ep| ep.GetDataFlow())
                            .map(|flow| flow == eCapture)
                            .unwrap_or(false);
                        let friendly = dev
                            .OpenPropertyStore(STGM_READ)
                            .ok()
                            .and_then(|store: IPropertyStore| {
                                store.GetValue(&PKEY_DEVICE_FRIENDLY_NAME).ok()
                            })
                            .map(|pv| pv.to_string())
                            .unwrap_or_default();
                        (is_capture, id_str, friendly)
                    }
                }

                #[implement(IMMNotificationClient)]
                struct AudioNotificationSink {
                    tx: SyncSender<SystemLifecycleEvent>,
                    enumerator: IMMDeviceEnumerator,
                }

                impl IMMNotificationClient_Impl for AudioNotificationSink_Impl {
                    fn OnDeviceStateChanged(
                        &self,
                        pwstrdeviceid: &PCWSTR,
                        dwnewstate: DEVICE_STATE,
                    ) -> windows::core::Result<()> {
                        let (is_cap, dev_id, dev_name) =
                            resolve_capture_device_info(&self.enumerator, *pwstrdeviceid);
                        if !is_cap && !dev_id.is_empty() {
                            return Ok(());
                        }
                        let state = if dwnewstate == DEVICE_STATE_ACTIVE {
                            "active"
                        } else if dwnewstate == DEVICE_STATE_DISABLED {
                            "disabled"
                        } else if dwnewstate == DEVICE_STATE_NOTPRESENT {
                            "not_present"
                        } else if dwnewstate == DEVICE_STATE_UNPLUGGED {
                            "unplugged"
                        } else {
                            "changed"
                        };
                        let _ = self.tx.try_send(SystemLifecycleEvent {
                            event_type: "device_state_changed".to_string(),
                            device_id: dev_id,
                            device_name: dev_name,
                            role: String::new(),
                            state: state.to_string(),
                        });
                        Ok(())
                    }

                    fn OnDeviceAdded(&self, pwstrdeviceid: &PCWSTR) -> windows::core::Result<()> {
                        let (is_cap, dev_id, dev_name) =
                            resolve_capture_device_info(&self.enumerator, *pwstrdeviceid);
                        if !is_cap {
                            return Ok(());
                        }
                        let _ = self.tx.try_send(SystemLifecycleEvent {
                            event_type: "device_added".to_string(),
                            device_id: dev_id,
                            device_name: dev_name,
                            role: String::new(),
                            state: "active".to_string(),
                        });
                        Ok(())
                    }

                    fn OnDeviceRemoved(&self, pwstrdeviceid: &PCWSTR) -> windows::core::Result<()> {
                        let id_str = if pwstrdeviceid.is_null() {
                            String::new()
                        } else {
                            unsafe { pwstrdeviceid.to_string().unwrap_or_default() }
                        };
                        let _ = self.tx.try_send(SystemLifecycleEvent {
                            event_type: "device_removed".to_string(),
                            device_id: id_str,
                            device_name: String::new(),
                            role: String::new(),
                            state: "removed".to_string(),
                        });
                        Ok(())
                    }

                    fn OnDefaultDeviceChanged(
                        &self,
                        flow: EDataFlow,
                        role: ERole,
                        pwstrdefaultdeviceid: &PCWSTR,
                    ) -> windows::core::Result<()> {
                        if flow != eCapture || (role != eConsole && role != eCommunications) {
                            return Ok(());
                        }
                        let (_is_cap, dev_id, dev_name) =
                            resolve_capture_device_info(&self.enumerator, *pwstrdefaultdeviceid);
                        let role_s = if role == eConsole {
                            "console"
                        } else {
                            "communications"
                        };
                        let _ = self.tx.try_send(SystemLifecycleEvent {
                            event_type: "default_device_changed".to_string(),
                            device_id: dev_id,
                            device_name: dev_name,
                            role: role_s.to_string(),
                            state: "active".to_string(),
                        });
                        Ok(())
                    }

                    fn OnPropertyValueChanged(
                        &self,
                        pwstrdeviceid: &PCWSTR,
                        key: &PROPERTYKEY,
                    ) -> windows::core::Result<()> {
                        if key.fmtid != PKEY_AUDIO_DEVICE_FORMAT.fmtid
                            || key.pid != PKEY_AUDIO_DEVICE_FORMAT.pid
                        {
                            return Ok(());
                        }
                        let (is_cap, dev_id, dev_name) =
                            resolve_capture_device_info(&self.enumerator, *pwstrdeviceid);
                        if !is_cap {
                            return Ok(());
                        }
                        let _ = self.tx.try_send(SystemLifecycleEvent {
                            event_type: "device_format_changed".to_string(),
                            device_id: dev_id,
                            device_name: dev_name,
                            role: String::new(),
                            state: "format_changed".to_string(),
                        });
                        Ok(())
                    }
                }

                unsafe extern "system" fn power_wnd_proc(
                    hwnd: HWND,
                    msg: u32,
                    wparam: WPARAM,
                    lparam: LPARAM,
                ) -> LRESULT {
                    if msg == WM_WTSSESSION_CHANGE {
                        if wparam.0 == WTS_SESSION_LOCK {
                            WORKSTATION_LOCKED.store(true, Ordering::SeqCst);
                        } else if wparam.0 == WTS_SESSION_UNLOCK {
                            WORKSTATION_LOCKED.store(false, Ordering::SeqCst);
                        }
                    } else if msg == WM_POWERBROADCAST {
                        if let Some(sender) = POWER_TX.get() {
                            match wparam.0 {
                                PBT_APMSUSPEND => {
                                    let _ = sender.try_send(SystemLifecycleEvent {
                                        event_type: "system_suspend".to_string(),
                                        device_id: String::new(),
                                        device_name: String::new(),
                                        role: String::new(),
                                        state: "suspended".to_string(),
                                    });
                                }
                                PBT_APMRESUMEAUTOMATIC | PBT_APMRESUMESUSPEND => {
                                    let _ = sender.try_send(SystemLifecycleEvent {
                                        event_type: "system_resume".to_string(),
                                        device_id: String::new(),
                                        device_name: String::new(),
                                        role: String::new(),
                                        state: "resumed".to_string(),
                                    });
                                }
                                PBT_POWERSETTINGCHANGE => {
                                    let pbs = lparam.0 as *const POWERBROADCAST_SETTING;
                                    if !pbs.is_null()
                                        && (*pbs).PowerSetting == GUID_CONSOLE_DISPLAY_STATE
                                        && (*pbs).DataLength >= 4
                                    {
                                        let val = *((*pbs).Data.as_ptr() as *const u32);
                                        let etype = if val == 0 {
                                            "display_off"
                                        } else {
                                            "display_on"
                                        };
                                        let _ = sender.try_send(SystemLifecycleEvent {
                                            event_type: etype.to_string(),
                                            device_id: String::new(),
                                            device_name: String::new(),
                                            role: String::new(),
                                            state: etype.to_string(),
                                        });
                                    }
                                }
                                _ => {}
                            }
                        }
                    }
                    DefWindowProcW(hwnd, msg, wparam, lparam)
                }

                let _ = CoInitializeEx(None, COINIT_APARTMENTTHREADED);

                // Keep COM enumerator & notification client alive for the lifetime of this thread!
                let _audio_reg: Option<(IMMDeviceEnumerator, IMMNotificationClient)> =
                    CoCreateInstance::<_, IMMDeviceEnumerator>(
                        &MMDeviceEnumerator,
                        None,
                        CLSCTX_ALL,
                    )
                    .ok()
                    .and_then(|enumerator| {
                        let client: IMMNotificationClient = AudioNotificationSink {
                            tx: tx.clone(),
                            enumerator: enumerator.clone(),
                        }
                        .into();
                        if enumerator
                            .RegisterEndpointNotificationCallback(&client)
                            .is_ok()
                        {
                            Some((enumerator, client))
                        } else {
                            None
                        }
                    });

                let hinst = GetModuleHandleW(None).unwrap_or_default();
                let class_name = w!("FridayAudioPowerWatcherClass");
                let wc = WNDCLASSW {
                    lpfnWndProc: Some(power_wnd_proc),
                    hInstance: hinst.into(),
                    lpszClassName: class_name,
                    ..Default::default()
                };
                let _ = RegisterClassW(&wc);

                if let Ok(hwnd) = CreateWindowExW(
                    Default::default(),
                    class_name,
                    w!("FridayAudioPowerWatcher"),
                    WS_OVERLAPPED,
                    0,
                    0,
                    0,
                    0,
                    HWND(std::ptr::null_mut()),
                    None,
                    hinst,
                    None,
                ) {
                    let _ = WTSRegisterSessionNotification(hwnd.0, 0);
                    let _pwr_reg = RegisterPowerSettingNotification(
                        HANDLE(hwnd.0),
                        &GUID_CONSOLE_DISPLAY_STATE,
                        DEVICE_NOTIFY_WINDOW_HANDLE,
                    );
                    let mut msg = MSG::default();
                    while GetMessageW(&mut msg, HWND(std::ptr::null_mut()), 0, 0).as_bool() {
                        let _ = TranslateMessage(&msg);
                        DispatchMessageW(&msg);
                    }
                }
            })
            .ok();
    }

    rx
}

#[cfg(test)]
mod geometry_tests {
    use super::{compute_island_hitbox_rect, compute_island_window_bounds};

    #[test]
    fn centers_canvas_across_resolutions_and_dpi_scales() {
        // 1920x1080 @ 100%
        let (x, y, w, h) = compute_island_window_bounds(0, 0, 1920, 1.0, 740.0, 360.0);
        assert_eq!((x, y, w, h), (590, 0, 740, 360));

        // 1920x1080 @ 125% (740*1.25 = 925, 360*1.25 = 450)
        let (x, y, w, h) = compute_island_window_bounds(0, 0, 1920, 1.25, 740.0, 360.0);
        assert_eq!((x, y, w, h), (497, 0, 925, 450));

        // 2560x1440 @ 100%
        let (x, y, w, h) = compute_island_window_bounds(0, 0, 2560, 1.0, 740.0, 360.0);
        assert_eq!((x, y, w, h), (910, 0, 740, 360));

        // 2560x1440 @ 150% (740*1.5 = 1110, 360*1.5 = 540)
        let (x, y, w, h) = compute_island_window_bounds(0, 0, 2560, 1.5, 740.0, 360.0);
        assert_eq!((x, y, w, h), (725, 0, 1110, 540));

        // 3840x2160 @ 150%
        let (x, y, w, h) = compute_island_window_bounds(0, 0, 3840, 1.5, 740.0, 360.0);
        assert_eq!((x, y, w, h), (1365, 0, 1110, 540));
    }

    #[test]
    fn handles_negative_origins_and_mixed_dpi_secondary_monitors() {
        // Left-of-primary monitor at (-1920, 0) @ 100%
        let (x, y, w, h) = compute_island_window_bounds(-1920, 0, 1920, 1.0, 740.0, 360.0);
        assert_eq!((x, y, w, h), (-1330, 0, 740, 360));
        assert_eq!(x + (w as i32) / 2, -960);

        // Above-primary monitor at (0, -1080) @ 125%
        let (x, y, w, h) = compute_island_window_bounds(0, -1080, 1920, 1.25, 740.0, 360.0);
        assert_eq!((x, y, w, h), (497, -1080, 925, 450));

        // Mixed-DPI secondary monitor to the right at (1920, 0), 2560px wide @ 150%
        let (x, y, w, h) = compute_island_window_bounds(1920, 0, 2560, 1.5, 740.0, 360.0);
        assert_eq!((x, y, w, h), (2645, 0, 1110, 540));
        assert_eq!(x + (w as i32) / 2, 1920 + 1280);
    }

    #[test]
    fn floating_hitbox_keeps_top_gap_click_through_and_centers_pill() {
        // Floating compact 158x30 with 10px top offset on 1920x1080 @ 100%
        let (l, t, r, b) = compute_island_hitbox_rect(0, 0, 1920, 1.0, 158.0, 30.0, 10.0);
        assert_eq!((l, t, r, b), (881, 10, 1039, 40));

        // Same pill on 2560x1440 @ 150% (phys 237x45, top gap 15px)
        let (l, t, r, b) = compute_island_hitbox_rect(1920, 0, 2560, 1.5, 158.0, 30.0, 10.0);
        assert_eq!((l, t, r, b), (3081, 15, 3318, 60));

        // Narrow locked floating pill 98x28 stays centered without width blowup
        let (l, t, r, b) = compute_island_hitbox_rect(0, 0, 1920, 1.0, 98.0, 28.0, 10.0);
        assert_eq!((l, t, r, b), (911, 10, 1009, 38));

        // Classic mode (top_offset = 0) stays flush with top edge
        let (l, t, r, b) = compute_island_hitbox_rect(0, 0, 1920, 1.25, 110.0, 10.0, 0.0);
        assert_eq!((l, t, r, b), (891, 0, 1029, 13));
    }
}
