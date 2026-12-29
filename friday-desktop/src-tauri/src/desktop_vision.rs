//! Native Windows Multi-Monitor Live Desktop Capture Service.
//!
//! Design goals:
//! - Zero external crates & zero C: drive dependencies (uses Win32 GDI `BitBlt` / `PrintWindow`
//!   + OS-native Windows Imaging Component JPEG encoding via `IWICImagingFactory`).
//! - Independent of Notch visibility (`AppState` owns lifecycle; closing Notch never cancels
//!   authorized execution).
//! - Privacy-first by default: `authorized` starts `false`, zero disk writes, zero permanent
//!   screenshot history, zero automatic external LLM upload, respects Windows lock screen /
//!   secure desktop, and `stop_capture()` immediately clears all buffered state.
//! - Adaptive resolution, frame-interval recommendation, and sampled change detection so
//!   unchanged desktops skip re-encoding/transmission cleanly.
//! - Exact DPI- and negative-origin-safe coordinate transforms between preview space and
//!   physical virtual-desktop coordinates.

use crate::window_manager::{list_monitors_detailed, list_windows_detailed, make_rect_fingerprint, resolve_monitor_selector};
use serde::{Deserialize, Serialize};
use std::sync::atomic::{AtomicU64, Ordering};
use std::sync::Mutex;
use std::time::{Instant, SystemTime, UNIX_EPOCH};

fn now_epoch_ms() -> u64 {
    SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map(|d| d.as_millis() as u64)
        .unwrap_or(0)
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct CaptureSessionStatus {
    pub authorized: bool,
    pub mode: String, // "idle" | "observe" | "assist" | "direct_control"
    pub target_kind: String, // "monitor" | "all" | "window"
    pub target_id: String,
    pub target_label: String,
    pub max_width: u32,
    pub recommended_interval_ms: u64,
    pub capture_backend: String,
    pub wgc_available: bool,
    pub last_frame_id: u64,
    pub last_capture_ms: u64,
    pub last_encode_ms: u64,
    pub last_change_ratio: f32,
    pub blocked_reason: Option<String>,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct DesktopFrameResponse {
    pub ok: bool,
    pub frame_id: u64,
    pub target_kind: String,
    pub target_id: String,
    pub target_label: String,
    pub src_x: i32,
    pub src_y: i32,
    pub src_w: i32,
    pub src_h: i32,
    pub width: u32,
    pub height: u32,
    pub scale_factor: f64,
    pub changed: bool,
    pub change_ratio: f32,
    pub capture_ms: u64,
    pub encode_ms: u64,
    pub format: String, // "image/jpeg" | "none"
    pub byte_len: usize,
    pub data_base64: Option<String>,
    pub cursor_x: i32,
    pub cursor_y: i32,
    pub recommended_interval_ms: u64,
    pub blocked_reason: Option<String>,
    pub error: Option<String>,
    #[serde(default)]
    pub captured_at_ms: u64,
    #[serde(default)]
    pub window_hwnd: Option<isize>,
    #[serde(default)]
    pub rect_fingerprint: Option<String>,
    #[serde(default)]
    pub monitor_id: Option<String>,
}

impl DesktopFrameResponse {
    fn error_response(
        frame_id: u64,
        target_kind: String,
        target_id: String,
        target_label: String,
        recommended_interval_ms: u64,
        blocked_reason: &str,
        error: String,
    ) -> Self {
        Self {
            ok: false,
            frame_id,
            target_kind,
            target_id,
            target_label,
            src_x: 0,
            src_y: 0,
            src_w: 0,
            src_h: 0,
            width: 0,
            height: 0,
            scale_factor: 1.0,
            changed: false,
            change_ratio: 0.0,
            capture_ms: 0,
            encode_ms: 0,
            format: "none".to_string(),
            byte_len: 0,
            data_base64: None,
            cursor_x: 0,
            cursor_y: 0,
            recommended_interval_ms,
            blocked_reason: Some(blocked_reason.to_string()),
            error: Some(error),
            captured_at_ms: now_epoch_ms(),
            window_hwnd: None,
            rect_fingerprint: None,
            monitor_id: None,
        }
    }
}

struct VisionInner {
    authorized: bool,
    mode: String,
    target_kind: String,
    target_id: String,
    max_width: u32,
    last_grid: Vec<u8>,
    last_target_key: String,
    last_capture_ms: u64,
    last_encode_ms: u64,
    last_change_ratio: f32,
    blocked_reason: Option<String>,
}

impl Default for VisionInner {
    fn default() -> Self {
        Self {
            authorized: false,
            mode: "idle".to_string(),
            target_kind: "monitor".to_string(),
            target_id: "primary".to_string(),
            max_width: 960,
            last_grid: Vec::new(),
            last_target_key: String::new(),
            last_capture_ms: 0,
            last_encode_ms: 0,
            last_change_ratio: 0.0,
            blocked_reason: None,
        }
    }
}

pub struct DesktopVisionService {
    inner: Mutex<VisionInner>,
    frame_seq: AtomicU64,
}

impl Default for DesktopVisionService {
    fn default() -> Self {
        Self::new()
    }
}

impl DesktopVisionService {
    pub fn new() -> Self {
        Self {
            inner: Mutex::new(VisionInner::default()),
            frame_seq: AtomicU64::new(0),
        }
    }

    pub fn configure(
        &self,
        authorized: bool,
        mode: &str,
        target_kind: &str,
        target_id: &str,
        max_width: Option<u32>,
    ) -> CaptureSessionStatus {
        let mut st = self.inner.lock().unwrap();
        let norm_mode = match mode.trim().to_ascii_lowercase().as_str() {
            "observe" => "observe",
            "assist" => "assist",
            "direct_control" | "control" => "direct_control",
            _ => "idle",
        };
        let norm_kind = match target_kind.trim().to_ascii_lowercase().as_str() {
            "all" | "desktop" | "virtual" => "all",
            "window" | "hwnd" => "window",
            _ => "monitor",
        };
        let new_target_key = format!("{norm_kind}:{target_id}");
        if st.last_target_key != new_target_key {
            st.last_grid.clear();
            st.last_target_key = new_target_key;
        }
        st.authorized = authorized && norm_mode != "idle";
        st.mode = if st.authorized { norm_mode.to_string() } else { "idle".to_string() };
        st.target_kind = norm_kind.to_string();
        st.target_id = if target_id.trim().is_empty() { "primary".to_string() } else { target_id.trim().to_string() };
        st.max_width = max_width.unwrap_or_else(|| default_max_width_for_mode(&st.mode)).clamp(320, 1920);
        if !st.authorized {
            st.last_grid.clear();
            st.blocked_reason = None;
        }
        self.status_from_inner(&st)
    }

    pub fn stop(&self) -> CaptureSessionStatus {
        let mut st = self.inner.lock().unwrap();
        st.authorized = false;
        st.mode = "idle".to_string();
        st.last_grid.clear();
        st.last_change_ratio = 0.0;
        st.blocked_reason = None;
        self.status_from_inner(&st)
    }

    pub fn status(&self) -> CaptureSessionStatus {
        let st = self.inner.lock().unwrap();
        self.status_from_inner(&st)
    }

    fn status_from_inner(&self, st: &VisionInner) -> CaptureSessionStatus {
        let interval = recommended_interval_ms(&st.mode, st.last_change_ratio);
        CaptureSessionStatus {
            authorized: st.authorized,
            mode: st.mode.clone(),
            target_kind: st.target_kind.clone(),
            target_id: st.target_id.clone(),
            target_label: st.target_id.clone(),
            max_width: st.max_width,
            recommended_interval_ms: interval,
            capture_backend: "win32_gdi_wic".to_string(),
            wgc_available: cfg!(windows),
            last_frame_id: self.frame_seq.load(Ordering::Relaxed),
            last_capture_ms: st.last_capture_ms,
            last_encode_ms: st.last_encode_ms,
            last_change_ratio: st.last_change_ratio,
            blocked_reason: st.blocked_reason.clone(),
        }
    }

    /// Capture one adaptive desktop frame. Skips JPEG re-encoding when the desktop has not
    /// changed materially and `force` is `false`.
    pub fn capture_frame(
        &self,
        override_kind: Option<&str>,
        override_target: Option<&str>,
        max_width_override: Option<u32>,
        force: bool,
    ) -> DesktopFrameResponse {
        let (authorized, mode, target_kind, target_id, max_width, prev_grid) = {
            let st = self.inner.lock().unwrap();
            let tk = override_kind
                .map(|s| s.trim().to_ascii_lowercase())
                .unwrap_or_else(|| st.target_kind.clone());
            let tid = override_target
                .map(|s| s.trim().to_string())
                .unwrap_or_else(|| st.target_id.clone());
            let mw = max_width_override.unwrap_or(st.max_width).clamp(320, 1920);
            let same_key = st.last_target_key == format!("{tk}:{tid}");
            (
                st.authorized,
                st.mode.clone(),
                tk,
                tid,
                mw,
                if same_key { st.last_grid.clone() } else { Vec::new() },
            )
        };

        if !authorized {
            return DesktopFrameResponse::error_response(
                self.frame_seq.load(Ordering::Relaxed),
                target_kind,
                target_id,
                "Capture Off".to_string(),
                0,
                "not_authorized",
                "Screen capture is off. Enable Observe, Assist, or Direct Control to preview.".to_string(),
            );
        }

        if crate::win_native::is_workstation_locked() {
            let mut st = self.inner.lock().unwrap();
            st.blocked_reason = Some("secure_desktop".to_string());
            return DesktopFrameResponse::error_response(
                self.frame_seq.load(Ordering::Relaxed),
                target_kind,
                target_id,
                "Secure Desktop".to_string(),
                900,
                "secure_desktop",
                "Capture paused while Windows lock screen or secure desktop is active.".to_string(),
            );
        }

        let mon_summary = list_monitors_detailed();
        let (src_x, src_y, src_w, src_h, target_label, scale_factor, window_hwnd): (i32, i32, i32, i32, String, f64, Option<isize>) =
            match target_kind.as_str() {
                "all" | "desktop" | "virtual" => {
                    let vd = &mon_summary.virtual_desktop;
                    (vd.x, vd.y, vd.width, vd.height, "All Displays".to_string(), 1.0, None)
                }
                "window" | "hwnd" => {
                    let wins = list_windows_detailed();
                    let parsed_hwnd = target_id.parse::<isize>().ok();
                    let found = parsed_hwnd
                        .and_then(|h| wins.iter().find(|w| w.hwnd == h))
                        .or_else(|| {
                            let ql = target_id.to_ascii_lowercase();
                            wins.iter().find(|w| w.exe_name.eq_ignore_ascii_case(&ql) || w.title.to_ascii_lowercase().contains(&ql))
                        })
                        .or_else(|| wins.iter().find(|w| w.foreground));
                    if let Some(w) = found {
                        if w.width > 16 && w.height > 16 && !w.minimized {
                            (w.x, w.y, w.width, w.height, w.title.clone(), 1.0, Some(w.hwnd))
                        } else {
                            let cursor = crate::win_native::get_cursor_position();
                            return DesktopFrameResponse {
                                ok: false,
                                frame_id: self.frame_seq.load(Ordering::Relaxed),
                                target_kind,
                                target_id,
                                target_label: format!("{} (minimized)", w.title),
                                src_x: w.x,
                                src_y: w.y,
                                src_w: w.width,
                                src_h: w.height,
                                width: 0,
                                height: 0,
                                scale_factor: 1.0,
                                changed: false,
                                change_ratio: 0.0,
                                capture_ms: 0,
                                encode_ms: 0,
                                format: "none".to_string(),
                                byte_len: 0,
                                data_base64: None,
                                cursor_x: cursor.x,
                                cursor_y: cursor.y,
                                recommended_interval_ms: 1000,
                                blocked_reason: Some("blocked_minimized".to_string()),
                                error: Some(format!("Window '{}' is minimized.", w.title)),
                                captured_at_ms: now_epoch_ms(),
                                window_hwnd: Some(w.hwnd),
                                rect_fingerprint: None,
                                monitor_id: None,
                            };
                        }
                    } else {
                        let cursor = crate::win_native::get_cursor_position();
                        return DesktopFrameResponse {
                            ok: false,
                            frame_id: self.frame_seq.load(Ordering::Relaxed),
                            target_kind,
                            target_id: target_id.clone(),
                            target_label: target_id.clone(),
                            src_x: 0,
                            src_y: 0,
                            src_w: 0,
                            src_h: 0,
                            width: 0,
                            height: 0,
                            scale_factor: 1.0,
                            changed: false,
                            change_ratio: 0.0,
                            capture_ms: 0,
                            encode_ms: 0,
                            format: "none".to_string(),
                            byte_len: 0,
                            data_base64: None,
                            cursor_x: cursor.x,
                            cursor_y: cursor.y,
                            recommended_interval_ms: 1000,
                            blocked_reason: Some("window_not_found".to_string()),
                            error: Some(format!("Target window '{}' not found.", target_id)),
                            captured_at_ms: now_epoch_ms(),
                            window_hwnd: None,
                            rect_fingerprint: None,
                            monitor_id: None,
                        };
                    }
                }
                _ => {
                    if let Some(mon) = resolve_monitor_selector(&mon_summary.monitors, &target_id) {
                        (mon.x, mon.y, mon.width, mon.height, mon.label.clone(), mon.scale_factor, None)
                    } else {
                        let vd = &mon_summary.virtual_desktop;
                        (vd.x, vd.y, vd.width, vd.height, "All Displays".to_string(), 1.0, None)
                    }
                }
            };

        // Bound the longest edge so portrait monitors (e.g. 1080×1920) don't emit 960×1707 frames.
        let src_uw = src_w.max(1) as u32;
        let src_uh = src_h.max(1) as u32;
        let (dst_w, dst_h) = if src_uh > src_uw {
            let dh = src_uh.min(max_width).max(160);
            let dw = ((dh as f64) * (src_uw as f64 / src_uh as f64)).round().max(90.0) as u32;
            (dw, dh)
        } else {
            let dw = src_uw.min(max_width).max(160);
            let dh = ((dw as f64) * (src_uh as f64 / src_uw as f64)).round().max(90.0) as u32;
            (dw, dh)
        };
        let cursor = crate::win_native::get_cursor_position();

        let cap_t0 = Instant::now();
        let cap_res = capture_region_bgr24(src_x, src_y, src_w, src_h, dst_w, dst_h, window_hwnd);
        let capture_ms = cap_t0.elapsed().as_millis() as u64;

        match cap_res {
            Ok((pixels, stride)) => {
                let grid = build_change_grid(&pixels, dst_w, dst_h, stride);
                let change_ratio = compute_change_ratio(&prev_grid, &grid);
                let changed = force || prev_grid.is_empty() || change_ratio >= 0.004;

                let (encode_ms, data_base64, byte_len, format) = if changed {
                    let enc_t0 = Instant::now();
                    match encode_bgr24_to_jpeg_base64(&pixels, dst_w, dst_h, stride) {
                        Ok((b64, blen)) => (enc_t0.elapsed().as_millis() as u64, Some(b64), blen, "image/jpeg".to_string()),
                        Err(e) => {
                            let enc_mon_id = if target_kind == "monitor" { Some(target_id.clone()) } else { None };
                            return DesktopFrameResponse {
                                ok: false,
                                frame_id: self.frame_seq.load(Ordering::Relaxed),
                                target_kind,
                                target_id,
                                target_label,
                                src_x,
                                src_y,
                                src_w,
                                src_h,
                                width: dst_w,
                                height: dst_h,
                                scale_factor,
                                changed: false,
                                change_ratio,
                                capture_ms,
                                encode_ms: enc_t0.elapsed().as_millis() as u64,
                                format: "none".to_string(),
                                byte_len: 0,
                                data_base64: None,
                                cursor_x: cursor.x,
                                cursor_y: cursor.y,
                                recommended_interval_ms: 500,
                                blocked_reason: Some("encode_error".to_string()),
                                error: Some(e),
                                captured_at_ms: now_epoch_ms(),
                                window_hwnd,
                                rect_fingerprint: window_hwnd.map(|h| make_rect_fingerprint(h, src_x, src_y, src_w, src_h)),
                                monitor_id: enc_mon_id,
                            };
                        }
                    }
                } else {
                    (0, None, 0, "none".to_string())
                };

                let frame_id = self.frame_seq.fetch_add(1, Ordering::Relaxed) + 1;
                {
                    let mut st = self.inner.lock().unwrap();
                    st.last_target_key = format!("{target_kind}:{target_id}");
                    st.last_grid = grid;
                    st.last_capture_ms = capture_ms;
                    st.last_encode_ms = encode_ms;
                    st.last_change_ratio = change_ratio;
                    st.blocked_reason = None;
                }

                let interval = recommended_interval_ms(&mode, change_ratio);
                let fp = window_hwnd.map(|h| make_rect_fingerprint(h, src_x, src_y, src_w, src_h));
                let mon_id = if target_kind == "monitor" { Some(target_id.clone()) } else { None };
                DesktopFrameResponse {
                    ok: true,
                    frame_id,
                    target_kind,
                    target_id,
                    target_label,
                    src_x,
                    src_y,
                    src_w,
                    src_h,
                    width: dst_w,
                    height: dst_h,
                    scale_factor,
                    changed,
                    change_ratio,
                    capture_ms,
                    encode_ms,
                    format,
                    byte_len,
                    data_base64,
                    cursor_x: cursor.x,
                    cursor_y: cursor.y,
                    recommended_interval_ms: interval,
                    blocked_reason: None,
                    error: None,
                    captured_at_ms: now_epoch_ms(),
                    window_hwnd,
                    rect_fingerprint: fp,
                    monitor_id: mon_id,
                }
            }
            Err(err) => {
                let mut st = self.inner.lock().unwrap();
                st.blocked_reason = Some("capture_error".to_string());
                DesktopFrameResponse {
                    ok: false,
                    frame_id: self.frame_seq.load(Ordering::Relaxed),
                    target_kind,
                    target_id,
                    target_label,
                    src_x,
                    src_y,
                    src_w,
                    src_h,
                    width: 0,
                    height: 0,
                    scale_factor,
                    changed: false,
                    change_ratio: 0.0,
                    capture_ms,
                    encode_ms: 0,
                    format: "none".to_string(),
                    byte_len: 0,
                    data_base64: None,
                    cursor_x: cursor.x,
                    cursor_y: cursor.y,
                    recommended_interval_ms: 700,
                    blocked_reason: Some("capture_error".to_string()),
                    error: Some(err),
                    captured_at_ms: now_epoch_ms(),
                    window_hwnd,
                    rect_fingerprint: None,
                    monitor_id: None,
                }
            }
        }
    }

    /// Capture a strictly bounded normalized ROI `[x0, y0, x1, y1]` inside a named/HWND window
    /// for fast on-demand ROI OCR without full-screen capture or primary-monitor fallback.
    pub fn capture_window_roi(
        &self,
        target_id: &str,
        roi: [f32; 4],
        max_width_override: Option<u32>,
    ) -> DesktopFrameResponse {
        let (authorized, default_max_w) = {
            let st = self.inner.lock().unwrap();
            (st.authorized, st.max_width)
        };
        if !authorized {
            return DesktopFrameResponse::error_response(
                self.frame_seq.load(Ordering::Relaxed),
                "window_roi".to_string(),
                target_id.to_string(),
                "Capture Off".to_string(),
                0,
                "not_authorized",
                "Screen capture is off. Enable Observe, Assist, or Direct Control for ROI capture.".to_string(),
            );
        }
        if crate::win_native::is_workstation_locked() {
            return DesktopFrameResponse::error_response(
                self.frame_seq.load(Ordering::Relaxed),
                "window_roi".to_string(),
                target_id.to_string(),
                "Secure Desktop".to_string(),
                900,
                "secure_desktop",
                "ROI capture paused while Windows lock screen or secure desktop is active.".to_string(),
            );
        }
        let x0 = roi[0].clamp(0.0, 1.0);
        let y0 = roi[1].clamp(0.0, 1.0);
        let x1 = roi[2].clamp(0.0, 1.0);
        let y1 = roi[3].clamp(0.0, 1.0);
        if x1 <= x0 + 0.01 || y1 <= y0 + 0.01 {
            return DesktopFrameResponse::error_response(
                self.frame_seq.load(Ordering::Relaxed),
                "window_roi".to_string(),
                target_id.to_string(),
                target_id.to_string(),
                0,
                "invalid_roi",
                "ROI bounds must satisfy 0 <= x0 < x1 <= 1 and 0 <= y0 < y1 <= 1.".to_string(),
            );
        }
        let wins = list_windows_detailed();
        let parsed_hwnd = target_id.parse::<isize>().ok();
        let found = parsed_hwnd
            .and_then(|h| wins.iter().find(|w| w.hwnd == h))
            .or_else(|| {
                let ql = target_id.to_ascii_lowercase();
                wins.iter().find(|w| w.exe_name.eq_ignore_ascii_case(&ql) || w.title.to_ascii_lowercase().contains(&ql))
            });
        let Some(w) = found else {
            return DesktopFrameResponse::error_response(
                self.frame_seq.load(Ordering::Relaxed),
                "window_roi".to_string(),
                target_id.to_string(),
                target_id.to_string(),
                1000,
                "window_not_found",
                format!("Target window '{}' not found.", target_id),
            );
        };
        if w.minimized || w.width <= 16 || w.height <= 16 {
            return DesktopFrameResponse::error_response(
                self.frame_seq.load(Ordering::Relaxed),
                "window_roi".to_string(),
                target_id.to_string(),
                format!("{} (minimized)", w.title),
                1000,
                "blocked_minimized",
                format!("Window '{}' is minimized.", w.title),
            );
        }
        let rx = w.x + ((w.width as f32) * x0).round() as i32;
        let ry = w.y + ((w.height as f32) * y0).round() as i32;
        let rw = (((w.width as f32) * (x1 - x0)).round() as i32).max(16).min(w.width);
        let rh = (((w.height as f32) * (y1 - y0)).round() as i32).max(16).min(w.height);
        let max_w = max_width_override.unwrap_or(default_max_w).clamp(160, 1280);
        let dst_w = (rw as u32).min(max_w).max(64);
        let dst_h = ((dst_w as f64) * (rh as f64 / rw as f64)).round().max(32.0) as u32;
        let cursor = crate::win_native::get_cursor_position();
        let cap_t0 = Instant::now();
        // Capture physical screen ROI rect directly (works across negative-origin / portrait monitors)
        match capture_region_bgr24(rx, ry, rw, rh, dst_w, dst_h, None) {
            Ok((pixels, stride)) => {
                let capture_ms = cap_t0.elapsed().as_millis() as u64;
                let enc_t0 = Instant::now();
                match encode_bgr24_to_jpeg_base64(&pixels, dst_w, dst_h, stride) {
                    Ok((b64, blen)) => {
                        let frame_id = self.frame_seq.fetch_add(1, Ordering::Relaxed) + 1;
                        DesktopFrameResponse {
                            ok: true,
                            frame_id,
                            target_kind: "window_roi".to_string(),
                            target_id: target_id.to_string(),
                            target_label: format!("{} [ROI]", w.title),
                            src_x: rx,
                            src_y: ry,
                            src_w: rw,
                            src_h: rh,
                            width: dst_w,
                            height: dst_h,
                            scale_factor: 1.0,
                            changed: true,
                            change_ratio: 1.0,
                            capture_ms,
                            encode_ms: enc_t0.elapsed().as_millis() as u64,
                            format: "image/jpeg".to_string(),
                            byte_len: blen,
                            data_base64: Some(b64),
                            cursor_x: cursor.x,
                            cursor_y: cursor.y,
                            recommended_interval_ms: 0,
                            blocked_reason: None,
                            error: None,
                            captured_at_ms: now_epoch_ms(),
                            window_hwnd: Some(w.hwnd),
                            rect_fingerprint: Some(make_rect_fingerprint(w.hwnd, w.x, w.y, w.width, w.height)),
                            monitor_id: None,
                        }
                    }
                    Err(e) => DesktopFrameResponse::error_response(
                        self.frame_seq.load(Ordering::Relaxed),
                        "window_roi".to_string(),
                        target_id.to_string(),
                        w.title.clone(),
                        0,
                        "encode_error",
                        e,
                    ),
                }
            }
            Err(e) => DesktopFrameResponse::error_response(
                self.frame_seq.load(Ordering::Relaxed),
                "window_roi".to_string(),
                target_id.to_string(),
                w.title.clone(),
                0,
                "capture_error",
                e,
            ),
        }
    }
}

pub fn default_max_width_for_mode(mode: &str) -> u32 {
    match mode {
        "direct_control" => 1280,
        "assist" => 960,
        "observe" => 1120,
        _ => 640,
    }
}

pub fn recommended_interval_ms(mode: &str, change_ratio: f32) -> u64 {
    match mode {
        "direct_control" => {
            if change_ratio > 0.05 { 140 } else { 240 }
        }
        "assist" => {
            if change_ratio > 0.04 { 220 } else { 420 }
        }
        "observe" => {
            if change_ratio > 0.05 { 260 } else { 520 }
        }
        _ => 0,
    }
}

/// Map normalized `[0..1]` preview coordinates inside the actual frame content area
/// to exact physical Windows virtual-desktop coordinates (supports negative origins & portrait displays).
#[allow(dead_code)]
pub fn preview_to_desktop_physical(
    norm_x: f64,
    norm_y: f64,
    src_x: i32,
    src_y: i32,
    src_w: i32,
    src_h: i32,
) -> (i32, i32) {
    let nx = norm_x.clamp(0.0, 1.0);
    let ny = norm_y.clamp(0.0, 1.0);
    let px = src_x + (nx * (src_w.max(1) - 1) as f64).round() as i32;
    let py = src_y + (ny * (src_h.max(1) - 1) as f64).round() as i32;
    (px, py)
}

/// Inverse mapping for live overlay annotations (target highlight, cursor dot).
#[allow(dead_code)]
pub fn desktop_physical_to_preview(
    phys_x: i32,
    phys_y: i32,
    src_x: i32,
    src_y: i32,
    src_w: i32,
    src_h: i32,
) -> (f64, f64) {
    let nx = (phys_x - src_x) as f64 / (src_w.max(1) as f64);
    let ny = (phys_y - src_y) as f64 / (src_h.max(1) as f64);
    (nx, ny)
}

pub fn is_likely_black_frame(bgr: &[u8], w: u32, h: u32, stride: usize) -> bool {
    if bgr.is_empty() || w == 0 || h == 0 {
        return true;
    }
    let grid = build_change_grid(bgr, w, h, stride);
    if grid.is_empty() {
        return true;
    }
    let max_lum = grid.iter().copied().max().unwrap_or(0);
    // Catch both all-zero and near-black (#010101/#020202) CEF/Electron PrintWindow failures
    // without falsely triggering on dark-mode apps like Spotify (#121212, lum=18).
    max_lum <= 2
}

fn build_change_grid(bgr: &[u8], w: u32, h: u32, stride: usize) -> Vec<u8> {
    let gw = 32usize;
    let gh = 18usize;
    let mut grid = Vec::with_capacity(gw * gh);
    if w == 0 || h == 0 || bgr.is_empty() {
        return grid;
    }
    for gy in 0..gh {
        let py = ((gy * h as usize) / gh).min(h as usize - 1);
        for gx in 0..gw {
            let px = ((gx * w as usize) / gw).min(w as usize - 1);
            let idx = py * stride + px * 3;
            if idx + 2 < bgr.len() {
                let lum = ((bgr[idx] as u32) + (bgr[idx + 1] as u32) * 2 + (bgr[idx + 2] as u32)) / 4;
                grid.push(lum as u8);
            } else {
                grid.push(0);
            }
        }
    }
    grid
}

fn compute_change_ratio(prev: &[u8], curr: &[u8]) -> f32 {
    if prev.is_empty() || prev.len() != curr.len() {
        return 1.0;
    }
    let mut diff_cells = 0usize;
    for (&a, &b) in prev.iter().zip(curr.iter()) {
        if a.abs_diff(b) > 6 {
            diff_cells += 1;
        }
    }
    (diff_cells as f32) / (curr.len() as f32)
}

#[cfg(windows)]
fn capture_region_bgr24(
    src_x: i32,
    src_y: i32,
    src_w: i32,
    src_h: i32,
    dst_w: u32,
    dst_h: u32,
    window_hwnd: Option<isize>,
) -> Result<(Vec<u8>, usize), String> {
    use windows::Win32::Foundation::HWND;
    use windows::Win32::Graphics::Gdi::{
        CreateCompatibleBitmap, CreateCompatibleDC, DeleteDC, DeleteObject, GetDC, GetDIBits,
        ReleaseDC, SelectObject, SetBrushOrgEx, SetStretchBltMode, StretchBlt, BITMAPINFO,
        BITMAPINFOHEADER, BI_RGB, DIB_RGB_COLORS, HALFTONE, SRCCOPY,
    };
    use windows::Win32::Storage::Xps::{PrintWindow, PRINT_WINDOW_FLAGS};

    const CAPTUREBLT: u32 = 0x4000_0000;
    const PW_RENDERFULLCONTENT: u32 = 0x0000_0002;

    if src_w <= 0 || src_h <= 0 || dst_w == 0 || dst_h == 0 {
        return Err("Invalid capture dimensions.".to_string());
    }

    unsafe {
        let hdc_screen = GetDC(None);
        if hdc_screen.0.is_null() {
            return Err("GetDC(screen) failed.".to_string());
        }

        let hdc_dst = CreateCompatibleDC(hdc_screen);
        if hdc_dst.0.is_null() {
            let _ = ReleaseDC(None, hdc_screen);
            return Err("CreateCompatibleDC failed.".to_string());
        }
        let hbm_dst = CreateCompatibleBitmap(hdc_screen, dst_w as i32, dst_h as i32);
        if hbm_dst.0.is_null() {
            let _ = DeleteDC(hdc_dst);
            let _ = ReleaseDC(None, hdc_screen);
            return Err("CreateCompatibleBitmap failed.".to_string());
        }
        let old_dst = SelectObject(hdc_dst, hbm_dst);
        let _ = SetStretchBltMode(hdc_dst, HALFTONE);
        let _ = SetBrushOrgEx(hdc_dst, 0, 0, None);

        let mut captured_window = false;
        if let Some(hw_raw) = window_hwnd {
            let hw = HWND(hw_raw as *mut _);
            let hdc_win = CreateCompatibleDC(hdc_screen);
            let hbm_win = CreateCompatibleBitmap(hdc_screen, src_w, src_h);
            let old_win = SelectObject(hdc_win, hbm_win);
            let pw_ok = PrintWindow(hw, hdc_win, PRINT_WINDOW_FLAGS(PW_RENDERFULLCONTENT)).as_bool();
            if pw_ok {
                captured_window = StretchBlt(
                    hdc_dst,
                    0,
                    0,
                    dst_w as i32,
                    dst_h as i32,
                    hdc_win,
                    0,
                    0,
                    src_w,
                    src_h,
                    SRCCOPY,
                )
                .as_bool();
            }
            SelectObject(hdc_win, old_win);
            let _ = DeleteObject(hbm_win);
            let _ = DeleteDC(hdc_win);
        }

        let blt_ok = if captured_window {
            true
        } else {
            let rop = windows::Win32::Graphics::Gdi::ROP_CODE(SRCCOPY.0 | CAPTUREBLT);
            StretchBlt(
                hdc_dst,
                0,
                0,
                dst_w as i32,
                dst_h as i32,
                hdc_screen,
                src_x,
                src_y,
                src_w,
                src_h,
                rop,
            )
            .as_bool()
        };

        let mut bmi = BITMAPINFO {
            bmiHeader: BITMAPINFOHEADER {
                biSize: std::mem::size_of::<BITMAPINFOHEADER>() as u32,
                biWidth: dst_w as i32,
                biHeight: -(dst_h as i32), // top-down BGR24 for zero-copy WIC WritePixels!
                biPlanes: 1,
                biBitCount: 24,
                biCompression: BI_RGB.0,
                ..Default::default()
            },
            ..Default::default()
        };

        let stride = (((dst_w as usize) * 3 + 3) / 4) * 4;
        let mut pixels = vec![0u8; stride * (dst_h as usize)];
        let mut lines = if blt_ok {
            GetDIBits(
                hdc_dst,
                hbm_dst,
                0,
                dst_h,
                Some(pixels.as_mut_ptr() as *mut _),
                &mut bmi,
                DIB_RGB_COLORS,
            )
        } else {
            0
        };

        // Hardware-accelerated apps (Chrome/Spotify/Discord/Electron) can return an all-black frame
        // from PrintWindow; transparently fall back to BitBlt from the screen rectangle.
        if captured_window && lines > 0 && is_likely_black_frame(&pixels, dst_w, dst_h, stride) {
            let rop = windows::Win32::Graphics::Gdi::ROP_CODE(SRCCOPY.0 | CAPTUREBLT);
            if StretchBlt(
                hdc_dst,
                0,
                0,
                dst_w as i32,
                dst_h as i32,
                hdc_screen,
                src_x,
                src_y,
                src_w,
                src_h,
                rop,
            )
            .as_bool()
            {
                lines = GetDIBits(
                    hdc_dst,
                    hbm_dst,
                    0,
                    dst_h,
                    Some(pixels.as_mut_ptr() as *mut _),
                    &mut bmi,
                    DIB_RGB_COLORS,
                );
            }
        }

        SelectObject(hdc_dst, old_dst);
        let _ = DeleteObject(hbm_dst);
        let _ = DeleteDC(hdc_dst);
        ReleaseDC(None, hdc_screen);

        if lines <= 0 {
            return Err("GDI screen capture returned 0 scanlines.".to_string());
        }
        Ok((pixels, stride))
    }
}

#[cfg(not(windows))]
fn capture_region_bgr24(
    _src_x: i32,
    _src_y: i32,
    _src_w: i32,
    _src_h: i32,
    _dst_w: u32,
    _dst_h: u32,
    _window_hwnd: Option<isize>,
) -> Result<(Vec<u8>, usize), String> {
    Err("Native desktop capture is only supported on Windows.".to_string())
}

#[cfg(windows)]
fn encode_bgr24_to_jpeg_base64(pixels: &[u8], w: u32, h: u32, stride: usize) -> Result<(String, usize), String> {
    use base64::Engine;
    use windows::Win32::Foundation::HGLOBAL;
    use windows::Win32::System::Memory::{GlobalLock, GlobalSize, GlobalUnlock};
    use windows::Win32::Graphics::Imaging::{
        CLSID_WICImagingFactory, GUID_ContainerFormatJpeg, GUID_WICPixelFormat24bppBGR,
        IWICImagingFactory, WICBitmapEncoderNoCache,
    };
    use windows::Win32::System::Com::StructuredStorage::{
        CreateStreamOnHGlobal, GetHGlobalFromStream,
    };
    use windows::Win32::System::Com::{
        CoCreateInstance, CoInitializeEx, CoUninitialize, CLSCTX_INPROC_SERVER, COINIT_MULTITHREADED,
    };

    unsafe {
        let com_hr = CoInitializeEx(None, COINIT_MULTITHREADED);
        let should_uninit = com_hr.is_ok();

        let res = (|| -> Result<(String, usize), String> {
            let factory: IWICImagingFactory = CoCreateInstance(&CLSID_WICImagingFactory, None, CLSCTX_INPROC_SERVER)
                .map_err(|e| format!("WIC factory failed: {e}"))?;
            let stream = CreateStreamOnHGlobal(HGLOBAL::default(), true)
                .map_err(|e| format!("CreateStreamOnHGlobal failed: {e}"))?;
            let encoder = factory
                .CreateEncoder(&GUID_ContainerFormatJpeg, std::ptr::null())
                .map_err(|e| format!("WIC CreateEncoder(JPEG) failed: {e}"))?;
            encoder
                .Initialize(&stream, WICBitmapEncoderNoCache)
                .map_err(|e| format!("WIC encoder init failed: {e}"))?;

            let mut frame_opt = None;
            let mut props_opt = None;
            encoder
                .CreateNewFrame(&mut frame_opt, &mut props_opt)
                .map_err(|e| format!("WIC CreateNewFrame failed: {e}"))?;
            let frame = frame_opt.ok_or_else(|| "WIC returned null frame.".to_string())?;
            frame
                .Initialize(props_opt.as_ref())
                .map_err(|e| format!("WIC frame init failed: {e}"))?;
            frame.SetSize(w, h).map_err(|e| format!("WIC SetSize failed: {e}"))?;
            let mut pf = GUID_WICPixelFormat24bppBGR;
            frame
                .SetPixelFormat(&mut pf)
                .map_err(|e| format!("WIC SetPixelFormat failed: {e}"))?;
            frame
                .WritePixels(h, stride as u32, pixels)
                .map_err(|e| format!("WIC WritePixels failed: {e}"))?;
            frame.Commit().map_err(|e| format!("WIC frame Commit failed: {e}"))?;
            encoder.Commit().map_err(|e| format!("WIC encoder Commit failed: {e}"))?;

            let hglobal = GetHGlobalFromStream(&stream)
                .map_err(|e| format!("GetHGlobalFromStream failed: {e}"))?;
            let size = GlobalSize(hglobal);
            if size == 0 {
                return Err("WIC JPEG output stream was empty.".to_string());
            }
            let ptr = GlobalLock(hglobal) as *const u8;
            if ptr.is_null() {
                return Err("GlobalLock failed on JPEG stream.".to_string());
            }
            let slice = std::slice::from_raw_parts(ptr, size);
            let b64 = base64::engine::general_purpose::STANDARD.encode(slice);
            let _ = GlobalUnlock(hglobal);
            Ok((b64, size))
        })();

        if should_uninit {
            CoUninitialize();
        }
        res
    }
}

#[cfg(not(windows))]
fn encode_bgr24_to_jpeg_base64(_pixels: &[u8], _w: u32, _h: u32, _stride: usize) -> Result<(String, usize), String> {
    Err("WIC JPEG encoding is only supported on Windows.".to_string())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn coordinate_mapping_handles_negative_origin_and_portrait_display() {
        // Bleu's DISPLAY2: 1080x1920 at (1920, -150)
        let (x0, y0) = preview_to_desktop_physical(0.0, 0.0, 1920, -150, 1080, 1920);
        assert_eq!((x0, y0), (1920, -150));
        let (x1, y1) = preview_to_desktop_physical(1.0, 1.0, 1920, -150, 1080, 1920);
        assert_eq!((x1, y1), (2999, 1769));
        let (cx, cy) = preview_to_desktop_physical(0.5, 0.5, 1920, -150, 1080, 1920);
        assert_eq!((cx, cy), (2460, 810));
        let (nx, ny) = desktop_physical_to_preview(cx, cy, 1920, -150, 1080, 1920);
        assert!((nx - 0.5).abs() < 0.002 && (ny - 0.5).abs() < 0.002);
    }

    #[test]
    fn change_ratio_detects_static_vs_changed_frames() {
        let a = vec![100u8; 32 * 18];
        let mut b = a.clone();
        assert_eq!(compute_change_ratio(&a, &a), 0.0);
        for item in b.iter_mut().take(58) {
            *item = 200;
        }
        assert!(compute_change_ratio(&a, &b) > 0.09);
    }

    #[test]
    fn privacy_defaults_off_and_refuses_capture_when_unauthorized() {
        let svc = DesktopVisionService::new();
        assert!(!svc.status().authorized);
        let frame = svc.capture_frame(None, None, None, true);
        assert!(!frame.ok);
        assert_eq!(frame.blocked_reason.as_deref(), Some("not_authorized"));
    }

    #[test]
    fn black_frame_detector_flags_empty_and_zero_frames() {
        let black = vec![0u8; 64 * 36 * 3];
        assert!(is_likely_black_frame(&black, 64, 36, 64 * 3));
        let near_black = vec![2u8; 64 * 36 * 3];
        assert!(is_likely_black_frame(&near_black, 64, 36, 64 * 3));
        let spotify_dark = vec![18u8; 64 * 36 * 3];
        assert!(!is_likely_black_frame(&spotify_dark, 64, 36, 64 * 3));
        let bright = vec![120u8; 64 * 36 * 3];
        assert!(!is_likely_black_frame(&bright, 64, 36, 64 * 3));
    }

    #[test]
    #[ignore]
    fn live_real_desktop_capture_all_targets() {
        use base64::Engine;
        let svc = DesktopVisionService::new();
        svc.configure(true, "observe", "monitor", "primary", Some(960));
        for (kind, target) in [
            ("monitor", "primary"),
            ("monitor", "second"),
            ("all", "all"),
            ("window", "chrome"),
            ("window", "spotify"),
        ] {
            let f = svc.capture_frame(Some(kind), Some(target), Some(960), true);
            println!(
                "LIVE_CAP kind={kind} target={target} ok={} label={} src=({},{},{}x{}) out={}x{} cap={}ms enc={}ms bytes={} chg={} err={:?}",
                f.ok, f.target_label, f.src_x, f.src_y, f.src_w, f.src_h, f.width, f.height, f.capture_ms, f.encode_ms, f.byte_len, f.change_ratio, f.error
            );
            assert!(f.ok, "Capture failed for {kind}:{target}: {:?}", f.error);
            let b64 = f.data_base64.expect("expected JPEG payload on forced capture");
            let raw = base64::engine::general_purpose::STANDARD.decode(b64).expect("valid base64");
            assert!(raw.len() > 200 && raw[0] == 0xFF && raw[1] == 0xD8 && raw[2] == 0xFF, "invalid JPEG header");
        }
        // Delta skip check
        let f1 = svc.capture_frame(Some("monitor"), Some("second"), Some(960), true);
        let f2 = svc.capture_frame(Some("monitor"), Some("second"), Some(960), false);
        println!("LIVE_DELTA f1_bytes={} f2_changed={} f2_bytes={} f2_chg={}", f1.byte_len, f2.changed, f2.byte_len, f2.change_ratio);
        // Immediate stop clears state
        let stopped = svc.stop();
        assert!(!stopped.authorized);
        assert_eq!(stopped.mode, "idle");
        let after = svc.capture_frame(Some("monitor"), Some("primary"), None, true);
        assert!(!after.ok && after.blocked_reason.as_deref() == Some("not_authorized"));
    }

    #[test]
    #[ignore]
    fn live_sustained_capture_soak() {
        let svc = DesktopVisionService::new();
        svc.configure(true, "observe", "monitor", "primary", Some(960));
        let targets = [
            ("monitor", "primary"),
            ("monitor", "second"),
            ("all", "all"),
            ("window", "chrome"),
            ("window", "spotify"),
        ];
        let mut total_ms = 0u64;
        let mut max_frame_ms = 0u64;
        let mut delta_skips = 0u32;
        let mut ok_frames = 0u32;
        for cycle in 0..4u32 {
            for (kind, target) in targets {
                let force = cycle == 0;
                let f = svc.capture_frame(Some(kind), Some(target), Some(960), force);
                assert!(f.ok, "Soak frame failed on cycle {cycle} {kind}:{target}: {:?}", f.error);
                let frame_ms = f.capture_ms + f.encode_ms;
                total_ms += frame_ms;
                if frame_ms > max_frame_ms { max_frame_ms = frame_ms; }
                if !f.changed { delta_skips += 1; }
                ok_frames += 1;
            }
        }
        // Stop + restart cycle
        let stopped = svc.stop();
        assert!(!stopped.authorized && stopped.mode == "idle");
        let restarted = svc.configure(true, "observe", "monitor", "primary", Some(960));
        assert!(restarted.authorized);
        let after_restart = svc.capture_frame(Some("monitor"), Some("primary"), Some(960), true);
        assert!(after_restart.ok && after_restart.data_base64.is_some());
        let _ = svc.stop();
        println!(
            "SOAK_DONE frames={ok_frames} avg_ms={:.1} max_ms={max_frame_ms} delta_skips={delta_skips} restart_ok={}",
            (total_ms as f64) / (ok_frames.max(1) as f64),
            after_restart.ok
        );
    }

    #[test]
    fn capture_window_roi_enforces_auth_and_roi_bounds() {
        let svc = DesktopVisionService::new();
        let unauth = svc.capture_window_roi("Spotify", [0.1, 0.0, 0.6, 0.2], Some(640));
        assert!(!unauth.ok);
        assert_eq!(unauth.blocked_reason.as_deref(), Some("not_authorized"));
        assert!(unauth.captured_at_ms > 0);

        svc.configure(true, "observe", "window", "Spotify", Some(960));
        let bad_roi = svc.capture_window_roi("Spotify", [0.5, 0.5, 0.4, 0.6], Some(640));
        assert!(!bad_roi.ok);
        assert_eq!(bad_roi.blocked_reason.as_deref(), Some("invalid_roi"));
        let _ = svc.stop();
    }
}
