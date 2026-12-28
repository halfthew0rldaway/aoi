mod activity_classifier;
mod activity_tracker;
mod aoi_client;
mod app_identity;
mod canonical_state;
mod clipboard;
mod desktop_automation;
mod desktop_vision;
mod device_monitor;
mod window_manager;
mod gpu_resource_manager;
mod local_actions;
mod local_stt;
mod lyrics;
mod network_health;
mod overlay_controller;
mod quick_capture;
mod quick_controls;
mod settings;
mod voice_daemon;
mod win_native;
mod workspace_monitor;

use activity_tracker::{
    ActivityLiveStatus, ActivitySession, ActivityTracker, DailyActivitySummary, DailyJournalEntry,
    JournalAnnotation, LauncherIntelligenceSnapshot, ProactiveSuggestion, RangeActivitySummary,
    WorkflowRecord,
};
use aoi_client::{
    cancel_aoi_tts_remote, delete_aoi_json, download_aoi_file, fetch_aoi_json, fetch_aoi_tts,
    post_aoi_json, post_aoi_stt, run_conversation_sync_stream, run_desktop_command_stream,
    run_reminder_sync_stream, stream_aoi_chat, stream_aoi_tts_pcm, upload_aoi_bytes,
    AoiChatAttachment, AoiChatMessage,
};
use app_identity::AppIdentityMapping;
use canonical_state::{
    current_epoch_sec, derive_tray_projection, normalize_canonical_invariants,
    CanonicalDesktopSnapshot,
};
use clipboard::{ClipboardEntry, ClipboardHistory, ClipboardPolicy};
use device_monitor::{
    sample_process_diagnostics, sample_startup_apps, DeviceMonitor, GamingSessionSummary,
    GamingSessionTracker, LocalDeviceMetrics, ProcessDiagnosticsSnapshot, StartupAppsSnapshot,
};
use gpu_resource_manager::{GpuResourceManager, GpuResourceStatus};
use local_actions::{
    ActionExecutionResult, AppEntry, ExecutionAuditEntry, LocalActionEngine, RegistryStatus,
    RunningWindow,
};
use local_stt::{LocalSttSupervisor, SttHealthStatus, SttTranscribeResult};
use lyrics::{fetch_lyrics, LyricsResult};
use network_health::{
    sample_friday_footprint, NetworkHealthMonitor, NetworkHealthSnapshot, SystemHealthDiagnostics,
};
use overlay_controller::{OverlayController, OverlayPolicyState};
use quick_capture::{QuickCaptureItem, QuickCaptureStore};
use quick_controls::{
    open_windows_settings_uri, query_quick_controls_state, set_display_brightness, set_power_plan,
    QuickControlsState,
};
use serde::Serialize;
use serde_json::Value;
use settings::{load_settings, save_settings, DesktopSettings};
use voice_daemon::{
    is_daemon_health_current, probe_windows_active_mic_sessions, resolve_wake_policy,
    VoiceDaemonBridge, VoiceDaemonDevice, VoiceDaemonHealth, VoicePrivacySignal,
};
use std::sync::atomic::{AtomicU64, Ordering};
use std::sync::Mutex;
use std::time::Instant;
use tauri::{
    menu::{CheckMenuItem, Menu, MenuItem, PredefinedMenuItem},
    tray::{TrayIcon, TrayIconBuilder},
    AppHandle, Emitter, Manager, State, Wry,
};
use win_native::{
    acquire_single_instance_lock, apply_settings_window_chrome, apply_start_with_windows, apply_true_transparency,
    capture_screen_to_file, control_native_media, ensure_topmost_no_activate, get_cursor_position,
    get_foreground_window_title, get_master_volume, get_monitor_top_metrics, get_power_hud_state,
    inspect_foreground_activity, inspect_foreground_environment, is_caps_lock_on, is_fullscreen_app_active, list_monitors,
    lock_workstation,
    position_island_top_center, position_mascot_clamped, query_native_media_state,
    compute_island_hitbox_rect,
    seek_native_media, set_master_mute, set_master_volume, set_window_no_activate,
    spawn_global_hotkey_listener, toggle_master_mute, write_clipboard_files, CursorPoint,
    GlobalHotkeyAction, MonitorInfo, NativeMediaState,
};
use workspace_monitor::{
    spawn_workspace_event_listener, PublicWorkspaceSnapshot, WorkspaceLifecycleEvent,
    WorkspaceMonitor, WorkspaceTrigger,
};

const ISLAND_CANVAS_W: f64 = 840.0;
const ISLAND_CANVAS_H: f64 = 420.0;

#[derive(Clone)]
struct TrayMenuHandles {
    tray: TrayIcon<Wry>,
    show_island: CheckMenuItem<Wry>,
    lock_notch: CheckMenuItem<Wry>,
    mode_auto: CheckMenuItem<Wry>,
    mode_focus: CheckMenuItem<Wry>,
    mode_game: CheckMenuItem<Wry>,
    mode_media: CheckMenuItem<Wry>,
    activity_pause: CheckMenuItem<Wry>,
    activity_private: CheckMenuItem<Wry>,
    voice_mic: CheckMenuItem<Wry>,
    wake_word: CheckMenuItem<Wry>,
}

struct AppState {
    settings: Mutex<DesktopSettings>,
    pinned_open: Mutex<bool>,
    active_island_hitbox: Mutex<(f64, f64)>,
    active_island_top_offset: Mutex<f64>,
    revision: AtomicU64,
    welcome_claimed: std::sync::atomic::AtomicBool,
    state_lock: Mutex<()>,
    tray_handles: Mutex<Option<TrayMenuHandles>>,
    device_monitor: DeviceMonitor,
    gaming_sessions: GamingSessionTracker,
    gpu_manager: GpuResourceManager,
    local_actions: LocalActionEngine,
    local_stt: LocalSttSupervisor,
    voice_daemon: VoiceDaemonBridge,
    tts_stream_gen: std::sync::Arc<AtomicU64>,
    network_health: NetworkHealthMonitor,
    overlay: OverlayController,
    clipboard: ClipboardHistory,
    quick_captures: QuickCaptureStore,
    activity: ActivityTracker,
    workspace_monitor: WorkspaceMonitor,
    desktop_vision: std::sync::Arc<desktop_vision::DesktopVisionService>,
}

fn build_canonical_snapshot(state: &AppState) -> CanonicalDesktopSnapshot {
    CanonicalDesktopSnapshot {
        revision: state.revision.load(Ordering::SeqCst),
        settings: state.settings.lock().unwrap().clone(),
        overlay: state.overlay.get_state(),
        user_hidden: state.overlay.is_user_hidden(),
        pinned_open: *state.pinned_open.lock().unwrap(),
    }
}

fn sync_tray_menu_from_snapshot(state: &AppState, snapshot: &CanonicalDesktopSnapshot) {
    let proj = derive_tray_projection(snapshot);
    if let Some(h) = state.tray_handles.lock().unwrap().clone() {
        let _ = h.show_island.set_checked(proj.show_island);
        let _ = h.lock_notch.set_checked(proj.lock_notch);
        let _ = h.mode_auto.set_checked(proj.mode_auto);
        let _ = h.mode_focus.set_checked(proj.mode_focus);
        let _ = h.mode_game.set_checked(proj.mode_game);
        let _ = h.mode_media.set_checked(proj.mode_media);
        let _ = h.activity_pause.set_checked(proj.activity_pause);
        let _ = h.activity_private.set_checked(proj.activity_private);
        let _ = h.voice_mic.set_checked(proj.voice_mic);
        let _ = h.wake_word.set_checked(proj.wake_word);
        let _ = h.tray.set_tooltip(Some(proj.tooltip.as_str()));
    }
}

fn commit_canonical_state<F>(app: &AppHandle, mutate: F) -> Result<CanonicalDesktopSnapshot, String>
where
    F: FnOnce(&mut DesktopSettings, &mut bool, &mut bool),
{
    let Some(state) = app.try_state::<AppState>() else {
        return Err("AppState unavailable".to_string());
    };
    let _guard = state.state_lock.lock().unwrap();

    let prev_cfg = state.settings.lock().unwrap().clone();
    let prev_monitor = prev_cfg.monitor_index;
    let prev_startup = prev_cfg.start_with_windows;
    let mut cfg = prev_cfg;
    let mut user_hidden = state.overlay.is_user_hidden();
    let mut pinned = *state.pinned_open.lock().unwrap();

    mutate(&mut cfg, &mut user_hidden, &mut pinned);
    normalize_canonical_invariants(&mut cfg, &mut pinned, current_epoch_sec());

    // Persist BEFORE updating live memory or emitting events so UI never lies on write error!
    save_settings(&cfg)?;

    if cfg.notch_locked {
        state.overlay.set_explicitly_summoned(false);
    }
    state.overlay.set_user_hidden(user_hidden);
    *state.pinned_open.lock().unwrap() = pinned;
    *state.settings.lock().unwrap() = cfg.clone();

    if prev_startup != cfg.start_with_windows {
        apply_start_with_windows(cfg.start_with_windows);
    }

    let env = inspect_foreground_environment();
    let (policy, _) = state.overlay.evaluate_and_update(&env, &cfg, pinned);

    if let Some(island) = app.get_webview_window("island") {
        if prev_monitor != cfg.monitor_index {
            let _ = position_island_top_center(
                &island,
                cfg.monitor_index,
                ISLAND_CANVAS_W,
                ISLAND_CANVAS_H,
            );
        }
        let target_vis = policy.island_visible && !user_hidden;
        if target_vis {
            let _ = island.show();
            ensure_topmost_no_activate(&island);
        } else {
            let _ = island.hide();
        }
        if policy.click_through_locked {
            let _ = island.set_ignore_cursor_events(true);
        }
    }

    let rev = state.revision.fetch_add(1, Ordering::SeqCst) + 1;
    let snapshot = CanonicalDesktopSnapshot {
        revision: rev,
        settings: cfg.clone(),
        overlay: policy.clone(),
        user_hidden,
        pinned_open: pinned,
    };

    sync_tray_menu_from_snapshot(&state, &snapshot);

    let _ = app.emit("canonical-state-changed", &snapshot);
    let _ = app.emit("settings-updated", &cfg);
    let _ = app.emit("overlay-state-changed", &policy);
    Ok(snapshot)
}

#[tauri::command]
fn get_canonical_state(state: State<'_, AppState>) -> CanonicalDesktopSnapshot {
    build_canonical_snapshot(&state)
}

#[derive(Debug, Clone, Serialize)]
#[serde(rename_all = "camelCase")]
struct VpsHealthPing {
    online: bool,
    latency_ms: u64,
    error: Option<String>,
}

#[tauri::command]
fn get_settings(state: State<'_, AppState>) -> DesktopSettings {
    state.settings.lock().unwrap().clone()
}

#[tauri::command]
fn claim_startup_welcome(state: State<'_, AppState>) -> bool {
    !state
        .welcome_claimed
        .swap(true, std::sync::atomic::Ordering::SeqCst)
}

#[tauri::command]
fn trigger_mascot_preview(app: AppHandle, pose: String, text: Option<String>) {
    let _ = app.emit(
        "mascot-preview",
        serde_json::json!({ "pose": pose, "text": text }),
    );
}

#[tauri::command]
fn update_settings(
    app: AppHandle,
    patch: DesktopSettings,
) -> Result<DesktopSettings, String> {
    let snap = commit_canonical_state(&app, |cfg, _hidden, _pinned| {
        *cfg = patch;
    })?;
    Ok(snap.settings)
}

#[tauri::command]
fn set_island_geometry(
    state: State<'_, AppState>,
    width: f64,
    height: f64,
    pinned: bool,
    top_offset: Option<f64>,
) -> Result<(), String> {
    *state.pinned_open.lock().unwrap() = pinned;
    // Update ONLY the logical interactive hitbox — NEVER resize the Win32 HWND!
    // This completely eliminates Win32 frame flashes, blinking, and WebView2 swapchain stutter.
    *state.active_island_hitbox.lock().unwrap() = (width.max(86.0), height.max(10.0));
    *state.active_island_top_offset.lock().unwrap() = top_offset.unwrap_or(0.0).clamp(0.0, 48.0);
    Ok(())
}

#[tauri::command]
fn detach_mascot(
    app: AppHandle,
    state: State<'_, AppState>,
    x: Option<i32>,
    y: Option<i32>,
) -> Result<(i32, i32), String> {
    let cursor = get_cursor_position();
    let target_x = x.unwrap_or(cursor.x - 68);
    let target_y = y.unwrap_or(cursor.y - 60);

    let mut cfg = state.settings.lock().unwrap().clone();
    let mut final_pos = (target_x, target_y);
    if let Some(mascot) = app.get_webview_window("mascot") {
        apply_true_transparency(&mascot);
        final_pos = position_mascot_clamped(&mascot, target_x, target_y, 136.0, 146.0)?;
        mascot.show().map_err(|e| e.to_string())?;
        let _ = mascot.set_focus();
    }
    cfg.mascot_detached = true;
    cfg.mascot_x = final_pos.0;
    cfg.mascot_y = final_pos.1;
    let _ = save_settings(&cfg);
    *state.settings.lock().unwrap() = cfg.clone();
    let _ = app.emit("mascot-state-changed", &cfg);
    Ok(final_pos)
}

#[tauri::command]
fn return_mascot_to_notch(app: AppHandle, state: State<'_, AppState>) -> Result<(), String> {
    if let Some(mascot) = app.get_webview_window("mascot") {
        let _ = mascot.hide();
    }
    let mut cfg = state.settings.lock().unwrap().clone();
    cfg.mascot_detached = false;
    let _ = save_settings(&cfg);
    *state.settings.lock().unwrap() = cfg.clone();
    let _ = app.emit("mascot-state-changed", &cfg);
    Ok(())
}

#[tauri::command]
fn resize_mascot_window(app: AppHandle, width: f64, height: f64) -> Result<(), String> {
    if let Some(mascot) = app.get_webview_window("mascot") {
        mascot
            .set_size(tauri::LogicalSize::new(width, height))
            .map_err(|e| e.to_string())?;
    }
    Ok(())
}

#[tauri::command]
fn save_mascot_position(state: State<'_, AppState>, x: i32, y: i32) -> Result<(), String> {
    let mut cfg = state.settings.lock().unwrap().clone();
    cfg.mascot_x = x;
    cfg.mascot_y = y;
    save_settings(&cfg)?;
    *state.settings.lock().unwrap() = cfg;
    Ok(())
}

#[tauri::command]
fn move_mascot_window(app: AppHandle, x: f64, y: f64) -> Result<(), String> {
    if let Some(mascot) = app.get_webview_window("mascot") {
        mascot
            .set_position(tauri::LogicalPosition::new(x, y))
            .map_err(|e| e.to_string())?;
    }
    Ok(())
}

#[tauri::command]
fn set_dock_proximity(app: AppHandle, near: bool) {
    let _ = app.emit("mascot-dock-proximity", near);
}

#[tauri::command]
fn open_settings_window(app: AppHandle, section: Option<String>) -> Result<(), String> {
    if let Some(w) = app.get_webview_window("settings") {
        let _ = w.unminimize();
        let _ = w.center();
        w.show().map_err(|e| e.to_string())?;
        let _ = w.set_focus();
    }
    if let Some(sec) = section.filter(|s| !s.trim().is_empty()) {
        let _ = app.emit("settings-navigate", sec);
    }
    Ok(())
}

#[tauri::command]
fn close_settings_window(app: AppHandle) -> Result<(), String> {
    if let Some(w) = app.get_webview_window("settings") {
        let _ = w.hide();
    }
    Ok(())
}

#[tauri::command]
fn get_clipboard_history(state: State<'_, AppState>) -> Vec<ClipboardEntry> {
    state.clipboard.list()
}

#[tauri::command]
fn copy_clipboard_item(
    app: AppHandle,
    state: State<'_, AppState>,
    id: String,
) -> Result<Vec<ClipboardEntry>, String> {
    let remember = state.settings.lock().unwrap().clipboard_remember_restart;
    let updated = state.clipboard.copy_item(&id, remember)?;
    let _ = app.emit("clipboard-updated", &updated);
    Ok(updated)
}

#[tauri::command]
fn remove_clipboard_item(
    app: AppHandle,
    state: State<'_, AppState>,
    id: String,
) -> Vec<ClipboardEntry> {
    let remember = state.settings.lock().unwrap().clipboard_remember_restart;
    let updated = state.clipboard.remove_item(&id, remember);
    let _ = app.emit("clipboard-updated", &updated);
    updated
}

#[tauri::command]
fn clear_clipboard_history(
    app: AppHandle,
    state: State<'_, AppState>,
    keep_pinned: Option<bool>,
) -> Vec<ClipboardEntry> {
    let remember = state.settings.lock().unwrap().clipboard_remember_restart;
    let updated = state.clipboard.clear(remember, keep_pinned.unwrap_or(false));
    let _ = app.emit("clipboard-updated", &updated);
    updated
}

#[tauri::command]
fn toggle_clipboard_pin(
    app: AppHandle,
    state: State<'_, AppState>,
    id: String,
) -> Result<Vec<ClipboardEntry>, String> {
    let remember = state.settings.lock().unwrap().clipboard_remember_restart;
    let updated = state.clipboard.toggle_pin(&id, remember)?;
    let _ = app.emit("clipboard-updated", &updated);
    Ok(updated)
}

#[derive(serde::Serialize)]
#[serde(rename_all = "camelCase")]
struct LocalFilePreview {
    size_bytes: u64,
    data_url: Option<String>,
}

/// Strictly scoped metadata/thumbnail helper: only reads files currently present
/// in the user's local clipboard history (never an arbitrary path reader).
#[tauri::command]
fn get_local_file_preview(
    state: State<'_, AppState>,
    path: String,
) -> Result<Option<LocalFilePreview>, String> {
    let trimmed = path.trim();
    if trimmed.is_empty() {
        return Ok(None);
    }
    let allowed = state
        .clipboard
        .list()
        .iter()
        .any(|e| e.file_paths.iter().any(|p| p == trimmed));
    if !allowed {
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
            std::fs::read(p)
                .ok()
                .map(|bytes| format!("data:{m};base64,{}", base64::engine::general_purpose::STANDARD.encode(bytes)))
        } else {
            None
        }
    } else {
        None
    };
    Ok(Some(LocalFilePreview { size_bytes, data_url }))
}

#[derive(Debug, Clone, Serialize)]
#[serde(rename_all = "camelCase")]
struct ShelfMediaPreview {
    ok: bool,
    kind: String, // "image" | "video" | "audio" | "text" | "other"
    mime_type: String,
    size_bytes: u64,
    data_url: Option<String>,
    text_snippet: Option<String>,
    too_large: bool,
    error: Option<String>,
}

/// Strictly scoped on-demand media preview loader for items currently on Shelf.
/// Never reads arbitrary paths outside `state.clipboard.list()`.
#[tauri::command]
fn get_shelf_media_preview(
    state: State<'_, AppState>,
    path: String,
) -> ShelfMediaPreview {
    let trimmed = path.trim();
    let allowed = !trimmed.is_empty()
        && state
            .clipboard
            .list()
            .iter()
            .any(|e| e.file_paths.iter().any(|p| p == trimmed));
    if !allowed {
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
        let data_url = std::fs::read(p)
            .ok()
            .map(|bytes| format!("data:{mime};base64,{}", base64::engine::general_purpose::STANDARD.encode(bytes)));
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
#[tauri::command]
fn open_shelf_path(state: State<'_, AppState>, path: String) -> Result<bool, String> {
    let trimmed = path.trim();
    let allowed = !trimmed.is_empty()
        && state
            .clipboard
            .list()
            .iter()
            .any(|e| e.file_paths.iter().any(|p| p == trimmed));
    if !allowed {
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

fn open_meteo_wmo_label(code: i64) -> &'static str {
    match code {
        0 => "Clear sky",
        1 => "Mainly clear",
        2 => "Partly cloudy",
        3 => "Overcast",
        45 | 48 => "Foggy",
        51 | 53 | 55 | 56 | 57 => "Drizzle",
        61 | 63 | 66 => "Rain",
        65 | 67 | 82 => "Heavy rain",
        71 | 73 | 75 | 77 | 85 | 86 => "Snow",
        80 | 81 => "Rain showers",
        95 | 96 | 99 => "Thunderstorm",
        _ => "Cloudy",
    }
}

/// Free, no-key Open-Meteo 7-day daily forecast enrichment when the VPS payload omits `daily`.
#[tauri::command]
async fn fetch_open_meteo_daily(lat: f64, lon: f64) -> Result<Value, String> {
    if !lat.is_finite() || !lon.is_finite() || lat.abs() > 90.0 || lon.abs() > 180.0 {
        return Err("Invalid coordinates".to_string());
    }
    let url = format!(
        "https://api.open-meteo.com/v1/forecast?latitude={lat:.4}&longitude={lon:.4}&daily=weather_code,temperature_2m_max,temperature_2m_min,precipitation_probability_max,precipitation_sum,sunrise,sunset,wind_speed_10m_max&timezone=auto&forecast_days=7&wind_speed_unit=kmh"
    );
    let client = reqwest::Client::builder()
        .timeout(std::time::Duration::from_secs(6))
        .build()
        .map_err(|e| e.to_string())?;
    let resp = client.get(&url).send().await.map_err(|e| e.to_string())?;
    if !resp.status().is_success() {
        return Err(format!("Open-Meteo HTTP {}", resp.status()));
    }
    let raw: Value = resp.json().await.map_err(|e| e.to_string())?;
    let d = raw.get("daily").ok_or_else(|| "Missing daily field".to_string())?;
    let times = d.get("time").and_then(|v| v.as_array()).cloned().unwrap_or_default();
    let get_arr = |k: &str| d.get(k).and_then(|v| v.as_array()).cloned().unwrap_or_default();
    let codes = get_arr("weather_code");
    let tmax = get_arr("temperature_2m_max");
    let tmin = get_arr("temperature_2m_min");
    let pop = get_arr("precipitation_probability_max");
    let psum = get_arr("precipitation_sum");
    let wmax = get_arr("wind_speed_10m_max");
    let rises = get_arr("sunrise");
    let sets = get_arr("sunset");
    let mut rows: Vec<Value> = Vec::new();
    for (i, t) in times.iter().take(7).enumerate() {
        let Some(date_str) = t.as_str() else { continue };
        let code = codes.get(i).and_then(|v| v.as_i64()).unwrap_or(3);
        rows.push(serde_json::json!({
            "date": date_str,
            "weather_code": code,
            "condition": open_meteo_wmo_label(code),
            "temp_max_c": tmax.get(i).cloned().unwrap_or(Value::Null),
            "temp_min_c": tmin.get(i).cloned().unwrap_or(Value::Null),
            "precipitation_probability_max_pct": pop.get(i).cloned().unwrap_or(Value::Null),
            "precipitation_sum_mm": psum.get(i).cloned().unwrap_or(Value::Null),
            "wind_speed_max_kmh": wmax.get(i).cloned().unwrap_or(Value::Null),
            "sunrise": rises.get(i).cloned().unwrap_or(Value::Null),
            "sunset": sets.get(i).cloned().unwrap_or(Value::Null),
        }));
    }
    Ok(serde_json::json!({
        "ok": true,
        "timezone": raw.get("timezone").cloned().unwrap_or(Value::Null),
        "daily": rows
    }))
}

/// Complete coordinate-accurate Open-Meteo current + 24h hourly + 7-day daily forecast.
/// Used directly when AOI VPS is unreachable so multi-location Weather stays reliable offline from VPS.
#[tauri::command]
async fn fetch_open_meteo_forecast(lat: f64, lon: f64, label: Option<String>) -> Result<Value, String> {
    if !lat.is_finite() || !lon.is_finite() || lat.abs() > 90.0 || lon.abs() > 180.0 {
        return Err("Invalid coordinates".to_string());
    }
    let url = format!(
        "https://api.open-meteo.com/v1/forecast?latitude={lat:.4}&longitude={lon:.4}&current=temperature_2m,relative_humidity_2m,apparent_temperature,precipitation,weather_code,wind_speed_10m,wind_direction_10m&hourly=temperature_2m,precipitation_probability,precipitation,weather_code,wind_speed_10m,visibility,uv_index&daily=weather_code,temperature_2m_max,temperature_2m_min,precipitation_probability_max,precipitation_sum,sunrise,sunset,wind_speed_10m_max&timezone=auto&forecast_days=7&wind_speed_unit=kmh"
    );
    let client = reqwest::Client::builder()
        .timeout(std::time::Duration::from_secs(7))
        .build()
        .map_err(|e| e.to_string())?;
    let resp = client.get(&url).send().await.map_err(|e| e.to_string())?;
    if !resp.status().is_success() {
        return Err(format!("Open-Meteo HTTP {}", resp.status()));
    }
    let raw: Value = resp.json().await.map_err(|e| e.to_string())?;
    let tz = raw
        .get("timezone")
        .and_then(|v| v.as_str())
        .unwrap_or("UTC")
        .to_string();
    let utc_offset_sec = raw
        .get("utc_offset_seconds")
        .and_then(|v| v.as_i64())
        .unwrap_or(0);
    let offset_sign = if utc_offset_sec >= 0 { '+' } else { '-' };
    let abs_off = utc_offset_sec.unsigned_abs();
    let offset_str = format!("{offset_sign}{:02}:{:02}", abs_off / 3600, (abs_off % 3600) / 60);

    let c = raw.get("current").cloned().unwrap_or(Value::Null);
    let c_code = c.get("weather_code").and_then(|v| v.as_i64()).unwrap_or(3);
    let h = raw.get("hourly").cloned().unwrap_or(Value::Null);
    let h_times = h.get("time").and_then(|v| v.as_array()).cloned().unwrap_or_default();
    let h_arr = |k: &str| h.get(k).and_then(|v| v.as_array()).cloned().unwrap_or_default();
    let h_temps = h_arr("temperature_2m");
    let h_pops = h_arr("precipitation_probability");
    let h_precs = h_arr("precipitation");
    let h_codes = h_arr("weather_code");
    let h_winds = h_arr("wind_speed_10m");
    let h_vis = h_arr("visibility");
    let h_uv = h_arr("uv_index");

    let mut hourly_rows: Vec<Value> = Vec::new();
    for (i, t) in h_times.iter().take(48).enumerate() {
        let Some(ts) = t.as_str() else { continue };
        let code = h_codes.get(i).and_then(|v| v.as_i64()).unwrap_or(c_code);
        let iso = if ts.contains('+') || ts.ends_with('Z') {
            ts.to_string()
        } else {
            format!("{ts}:00{offset_str}")
        };
        hourly_rows.push(serde_json::json!({
            "valid_at": iso,
            "temperature_c": h_temps.get(i).cloned().unwrap_or(Value::Null),
            "precipitation_probability_pct": h_pops.get(i).cloned().unwrap_or(Value::Null),
            "precipitation_mm": h_precs.get(i).cloned().unwrap_or(Value::Null),
            "weather_code": code,
            "condition": open_meteo_wmo_label(code),
            "wind_speed_kmh": h_winds.get(i).cloned().unwrap_or(Value::Null),
            "visibility_m": h_vis.get(i).cloned().unwrap_or(Value::Null),
            "uv_index": h_uv.get(i).cloned().unwrap_or(Value::Null),
        }));
    }

    let d = raw.get("daily").cloned().unwrap_or(Value::Null);
    let d_times = d.get("time").and_then(|v| v.as_array()).cloned().unwrap_or_default();
    let d_arr = |k: &str| d.get(k).and_then(|v| v.as_array()).cloned().unwrap_or_default();
    let d_codes = d_arr("weather_code");
    let d_tmax = d_arr("temperature_2m_max");
    let d_tmin = d_arr("temperature_2m_min");
    let d_pop = d_arr("precipitation_probability_max");
    let d_psum = d_arr("precipitation_sum");
    let d_wmax = d_arr("wind_speed_10m_max");
    let d_rise = d_arr("sunrise");
    let d_set = d_arr("sunset");

    let mut daily_rows: Vec<Value> = Vec::new();
    for (i, t) in d_times.iter().take(7).enumerate() {
        let Some(date_str) = t.as_str() else { continue };
        let code = d_codes.get(i).and_then(|v| v.as_i64()).unwrap_or(3);
        daily_rows.push(serde_json::json!({
            "date": date_str,
            "weather_code": code,
            "condition": open_meteo_wmo_label(code),
            "temp_max_c": d_tmax.get(i).cloned().unwrap_or(Value::Null),
            "temp_min_c": d_tmin.get(i).cloned().unwrap_or(Value::Null),
            "precipitation_probability_max_pct": d_pop.get(i).cloned().unwrap_or(Value::Null),
            "precipitation_sum_mm": d_psum.get(i).cloned().unwrap_or(Value::Null),
            "wind_speed_max_kmh": d_wmax.get(i).cloned().unwrap_or(Value::Null),
            "sunrise": d_rise.get(i).cloned().unwrap_or(Value::Null),
            "sunset": d_set.get(i).cloned().unwrap_or(Value::Null),
        }));
    }

    // Grab current hour's UV / visibility if present
    let cur_time_str = c.get("time").and_then(|v| v.as_str()).unwrap_or("");
    let cur_hour_prefix = if cur_time_str.len() >= 13 { &cur_time_str[..13] } else { "" };
    let cur_h_idx = if !cur_hour_prefix.is_empty() {
        h_times.iter().position(|t| t.as_str().map(|s| s.starts_with(cur_hour_prefix)).unwrap_or(false))
    } else {
        None
    };
    let cur_uv = cur_h_idx.and_then(|i| h_uv.get(i)).cloned().unwrap_or(Value::Null);
    let cur_vis = cur_h_idx.and_then(|i| h_vis.get(i)).cloned().unwrap_or(Value::Null);
    let cur_pop = cur_h_idx.and_then(|i| h_pops.get(i)).cloned().unwrap_or(Value::Null);

    let safe_label = label
        .unwrap_or_else(|| format!("{lat:.3}, {lon:.3}"))
        .trim()
        .to_string();

    Ok(serde_json::json!({
        "ok": true,
        "provider_source": "Open-Meteo",
        "location": {
            "name": safe_label,
            "display": safe_label,
            "latitude": lat,
            "longitude": lon,
            "timezone": tz,
        },
        "current": {
            "temperature_c": c.get("temperature_2m").cloned().unwrap_or(Value::Null),
            "apparent_temperature_c": c.get("apparent_temperature").cloned().unwrap_or(Value::Null),
            "humidity_pct": c.get("relative_humidity_2m").cloned().unwrap_or(Value::Null),
            "wind_speed_kmh": c.get("wind_speed_10m").cloned().unwrap_or(Value::Null),
            "wind_direction_deg": c.get("wind_direction_10m").cloned().unwrap_or(Value::Null),
            "precipitation_mm": c.get("precipitation").cloned().unwrap_or(Value::Null),
            "precipitation_probability_pct": cur_pop,
            "uv_index": cur_uv,
            "visibility_m": cur_vis,
            "weather_code": c_code,
            "condition": open_meteo_wmo_label(c_code),
        },
        "providers": {
            "open_meteo": {
                "ok": true,
                "timezone": tz,
                "utc_offset_seconds": utc_offset_sec,
            }
        },
        "hourly": hourly_rows,
        "daily": daily_rows,
        "warnings": { "ok": false, "alerts": [] }
    }))
}

/// Geocode cities, districts, neighborhoods, or addresses into validated coordinates.
/// Combines Open-Meteo Geocoding (fast cities/timezones) with OSM Nominatim (districts/streets/estates).
#[tauri::command]
async fn geocode_weather_location(query: String) -> Result<Vec<Value>, String> {
    let clean = query.trim();
    if clean.is_empty() || clean.len() > 160 {
        return Ok(Vec::new());
    }
    // Support direct "lat, lon" input
    let parts: Vec<&str> = clean.split(',').map(|s| s.trim()).collect();
    if parts.len() == 2 {
        if let (Ok(lat), Ok(lon)) = (parts[0].parse::<f64>(), parts[1].parse::<f64>()) {
            if lat.is_finite() && lon.is_finite() && lat.abs() <= 90.0 && lon.abs() <= 180.0 {
                return Ok(vec![serde_json::json!({
                    "name": format!("{lat:.4}, {lon:.4}"),
                    "subtitle": format!("{lat:.4}°, {lon:.4}°"),
                    "display": format!("Coordinates ({lat:.4}°, {lon:.4}°)"),
                    "latitude": lat,
                    "longitude": lon,
                    "source": "coordinates"
                })]);
            }
        }
    }

    let client = reqwest::Client::builder()
        .timeout(std::time::Duration::from_secs(6))
        .user_agent("FridayDesktop/0.1 (weather-location-search)")
        .build()
        .map_err(|e| e.to_string())?;

    let mut out: Vec<Value> = Vec::new();
    let mut seen: std::collections::HashSet<(i64, i64)> = std::collections::HashSet::new();

    // 1. Open-Meteo Geocoding (great for cities, regions, and accurate IANA timezone)
    let om_res = client
        .get("https://geocoding-api.open-meteo.com/v1/search")
        .query(&[("name", clean), ("count", "6"), ("language", "en"), ("format", "json")])
        .send()
        .await;
    if let Ok(resp) = om_res {
        if resp.status().is_success() {
            if let Ok(json) = resp.json::<Value>().await {
                if let Some(items) = json.get("results").and_then(|v| v.as_array()) {
                    for it in items {
                        let Some(lat) = it.get("latitude").and_then(|v| v.as_f64()) else { continue };
                        let Some(lon) = it.get("longitude").and_then(|v| v.as_f64()) else { continue };
                        if !lat.is_finite() || !lon.is_finite() { continue; }
                        let key = ((lat * 50.0).round() as i64, (lon * 50.0).round() as i64);
                        if !seen.insert(key) { continue; }
                        let name = it.get("name").and_then(|v| v.as_str()).unwrap_or(clean);
                        let admin1 = it.get("admin1").and_then(|v| v.as_str()).unwrap_or("");
                        let admin2 = it.get("admin2").and_then(|v| v.as_str()).unwrap_or("");
                        let country = it.get("country").and_then(|v| v.as_str()).unwrap_or("");
                        let tz = it.get("timezone").and_then(|v| v.as_str());
                        let sub_parts: Vec<&str> = [admin2, admin1, country]
                            .into_iter()
                            .filter(|s| !s.is_empty() && !s.eq_ignore_ascii_case(name))
                            .collect();
                        let subtitle = if sub_parts.is_empty() {
                            name.to_string()
                        } else {
                            format!("{name}, {}", sub_parts.iter().take(2).copied().collect::<Vec<_>>().join(", "))
                        };
                        let display = if sub_parts.is_empty() {
                            name.to_string()
                        } else {
                            format!("{name}, {}", sub_parts.join(", "))
                        };
                        out.push(serde_json::json!({
                            "name": name,
                            "subtitle": subtitle,
                            "display": display,
                            "country": country,
                            "admin1": admin1,
                            "latitude": (lat * 10000.0).round() / 10000.0,
                            "longitude": (lon * 10000.0).round() / 10000.0,
                            "timezone": tz,
                            "source": "open_meteo"
                        }));
                    }
                }
            }
        }
    }

    // 2. OSM Nominatim (essential for Indonesian kelurahan, kecamatan, streets, & residential estates)
    if out.len() < 5 || clean.contains(',') || clean.split_whitespace().count() >= 2 {
        let nom_res = client
            .get("https://nominatim.openstreetmap.org/search")
            .query(&[("q", clean), ("format", "jsonv2"), ("addressdetails", "1"), ("limit", "5")])
            .send()
            .await;
        if let Ok(resp) = nom_res {
            if resp.status().is_success() {
                if let Ok(items) = resp.json::<Vec<Value>>().await {
                    for it in items {
                        let lat = it.get("lat").and_then(|v| v.as_str()).and_then(|s| s.parse::<f64>().ok());
                        let lon = it.get("lon").and_then(|v| v.as_str()).and_then(|s| s.parse::<f64>().ok());
                        let (Some(lat), Some(lon)) = (lat, lon) else { continue };
                        if !lat.is_finite() || !lon.is_finite() { continue; }
                        let key = ((lat * 50.0).round() as i64, (lon * 50.0).round() as i64);
                        if !seen.insert(key) { continue; }
                        let disp = it.get("display_name").and_then(|v| v.as_str()).unwrap_or(clean);
                        let addr = it.get("address").cloned().unwrap_or(Value::Null);
                        let pick = |keys: &[&str]| -> String {
                            for k in keys {
                                if let Some(s) = addr.get(*k).and_then(|v| v.as_str()) {
                                    if !s.trim().is_empty() { return s.trim().to_string(); }
                                }
                            }
                            String::new()
                        };
                        let name = {
                            let n = it.get("name").and_then(|v| v.as_str()).unwrap_or("").trim();
                            if !n.is_empty() {
                                n.to_string()
                            } else {
                                let p = pick(&["suburb", "village", "neighbourhood", "city_district", "town", "city"]);
                                if !p.is_empty() { p } else { disp.split(',').next().unwrap_or(clean).trim().to_string() }
                            }
                        };
                        let district = pick(&["city_district", "suburb", "village", "town", "city", "county"]);
                        let state = pick(&["state", "region"]);
                        let country = pick(&["country"]);
                        let sub_parts: Vec<String> = [name.clone(), district.clone(), state.clone()]
                            .into_iter()
                            .filter(|s| !s.is_empty())
                            .fold(Vec::new(), |mut acc, s| {
                                if !acc.iter().any(|x: &String| x.eq_ignore_ascii_case(&s)) {
                                    acc.push(s);
                                }
                                acc
                            });
                        let subtitle = sub_parts.into_iter().take(2).collect::<Vec<_>>().join(", ");
                        out.push(serde_json::json!({
                            "name": name,
                            "subtitle": if subtitle.is_empty() { name.clone() } else { subtitle },
                            "display": disp,
                            "country": country,
                            "admin1": state,
                            "latitude": (lat * 10000.0).round() / 10000.0,
                            "longitude": (lon * 10000.0).round() / 10000.0,
                            "source": "nominatim"
                        }));
                    }
                }
            }
        }
    }

    out.truncate(8);
    Ok(out)
}

#[tauri::command]
fn shelf_collect_paths(
    app: AppHandle,
    state: State<'_, AppState>,
    paths: Vec<String>,
) -> clipboard::ShelfCollectResult {
    let (enabled, remember, max_items) = {
        let cfg = state.settings.lock().unwrap();
        (cfg.shelf_native_dnd_enabled, cfg.clipboard_remember_restart, cfg.clipboard_max_items)
    };
    if !enabled {
        return clipboard::ShelfCollectResult {
            entries: state.clipboard.list(),
            added_count: 0,
            duplicate_count: 0,
            rejected_count: paths.len(),
            rejected_reasons: vec!["shelf_native_dnd_disabled".to_string()],
        };
    }
    let src_app = state.overlay.get_state().app_display_name;
    let res = state.clipboard.collect_paths(&paths, remember, max_items, &src_app);
    if res.added_count > 0 {
        let _ = app.emit("clipboard-updated", &res.entries);
    }
    res
}

#[tauri::command]
fn shelf_collect_text(
    app: AppHandle,
    state: State<'_, AppState>,
    text: String,
) -> clipboard::ShelfCollectResult {
    let policy = {
        let cfg = state.settings.lock().unwrap();
        let overlay = state.overlay.get_state();
        clipboard::ClipboardPolicy {
            private_mode: cfg.clipboard_private_mode,
            max_items: cfg.clipboard_max_items,
            remember_restart: cfg.clipboard_remember_restart,
            retention_days: cfg.clipboard_retention_days,
            skip_sensitive: cfg.clipboard_skip_sensitive,
            excluded_apps: cfg.clipboard_excluded_apps.clone(),
            foreground_exe: overlay.foreground_exe,
        }
    };
    let enabled = state.settings.lock().unwrap().shelf_native_dnd_enabled;
    if !enabled {
        return clipboard::ShelfCollectResult {
            entries: state.clipboard.list(),
            added_count: 0,
            duplicate_count: 0,
            rejected_count: 1,
            rejected_reasons: vec!["shelf_native_dnd_disabled".to_string()],
        };
    }
    let res = state.clipboard.collect_text(&text, &policy);
    if res.added_count > 0 {
        let _ = app.emit("clipboard-updated", &res.entries);
    }
    res
}

#[tauri::command]
fn check_shelf_availability(state: State<'_, AppState>) -> Vec<ClipboardEntry> {
    state.clipboard.refresh_availability()
}

#[tauri::command]
fn toggle_clipboard_favorite(
    app: AppHandle,
    state: State<'_, AppState>,
    id: String,
) -> Result<Vec<ClipboardEntry>, String> {
    let remember = state.settings.lock().unwrap().clipboard_remember_restart;
    let updated = state.clipboard.toggle_favorite(&id, remember)?;
    let _ = app.emit("clipboard-updated", &updated);
    Ok(updated)
}

#[tauri::command]
fn list_quick_captures(state: State<'_, AppState>) -> Vec<QuickCaptureItem> {
    state.quick_captures.list()
}

#[tauri::command]
fn get_pending_capture_count(state: State<'_, AppState>) -> usize {
    state.quick_captures.pending_count()
}

#[tauri::command]
fn upsert_quick_capture(
    app: AppHandle,
    state: State<'_, AppState>,
    id: String,
    capture_type: String,
    text: String,
    project: String,
    scheduled_at: Option<String>,
) -> Result<QuickCaptureItem, String> {
    let item = state
        .quick_captures
        .upsert(id, capture_type, text, project, scheduled_at)?;
    let _ = app.emit("quick-captures-updated", state.quick_captures.list());
    Ok(item)
}

#[tauri::command]
fn update_quick_capture(
    app: AppHandle,
    state: State<'_, AppState>,
    id: String,
    capture_type: String,
    text: String,
    project: String,
    scheduled_at: Option<String>,
) -> Result<QuickCaptureItem, String> {
    let item = state
        .quick_captures
        .update_item(&id, capture_type, text, project, scheduled_at)?;
    let _ = app.emit("quick-captures-updated", state.quick_captures.list());
    Ok(item)
}

#[tauri::command]
fn mark_quick_capture_sync(
    app: AppHandle,
    state: State<'_, AppState>,
    id: String,
    ok: bool,
    remote_id: Option<String>,
    error: Option<String>,
) -> Result<Vec<QuickCaptureItem>, String> {
    let list = state
        .quick_captures
        .mark_sync(&id, ok, remote_id, error)?;
    let _ = app.emit("quick-captures-updated", &list);
    Ok(list)
}

#[tauri::command]
fn remove_quick_capture(app: AppHandle, state: State<'_, AppState>, id: String) -> Vec<QuickCaptureItem> {
    let list = state.quick_captures.remove(&id);
    let _ = app.emit("quick-captures-updated", &list);
    list
}

#[tauri::command]
fn list_gaming_sessions(state: State<'_, AppState>) -> Vec<GamingSessionSummary> {
    state.gaming_sessions.list()
}

#[tauri::command]
fn clear_gaming_sessions(state: State<'_, AppState>) -> Vec<GamingSessionSummary> {
    state.gaming_sessions.clear()
}

#[tauri::command]
fn get_cursor_point() -> CursorPoint {
    get_cursor_position()
}

#[tauri::command]
fn get_monitors(app: AppHandle) -> Vec<MonitorInfo> {
    app.get_webview_window("island")
        .map(|w| list_monitors(&w))
        .unwrap_or_default()
}

#[tauri::command]
async fn get_native_media(
    state: State<'_, AppState>,
    preferred_source: Option<String>,
) -> Result<NativeMediaState, String> {
    if !state.settings.lock().unwrap().permissions.media_sessions {
        return Ok(NativeMediaState::default());
    }
    let res = tauri::async_runtime::spawn_blocking(move || {
        std::panic::catch_unwind(std::panic::AssertUnwindSafe(|| {
            query_native_media_state(preferred_source.as_deref())
        }))
        .unwrap_or_default()
    })
    .await
    .unwrap_or_default();
    Ok(res)
}

#[tauri::command]
async fn send_media_command(
    state: State<'_, AppState>,
    action: String,
    preferred_source: Option<String>,
) -> Result<bool, String> {
    if !state.settings.lock().unwrap().permissions.media_sessions {
        return Err("Media session permission is disabled in Settings".to_string());
    }
    tauri::async_runtime::spawn_blocking(move || {
        std::panic::catch_unwind(std::panic::AssertUnwindSafe(|| {
            control_native_media(&action, preferred_source.as_deref())
        }))
        .unwrap_or_else(|_| Err("Media session panicked safely".to_string()))
    })
    .await
    .map_err(|e| e.to_string())?
}

#[tauri::command]
async fn seek_media(
    state: State<'_, AppState>,
    position_sec: f64,
    preferred_source: Option<String>,
) -> Result<bool, String> {
    if !state.settings.lock().unwrap().permissions.media_sessions {
        return Err("Media session permission is disabled in Settings".to_string());
    }
    tauri::async_runtime::spawn_blocking(move || {
        std::panic::catch_unwind(std::panic::AssertUnwindSafe(|| {
            seek_native_media(position_sec, preferred_source.as_deref())
        }))
        .unwrap_or_else(|_| Err("Media seek panicked safely".to_string()))
    })
    .await
    .map_err(|e| e.to_string())?
}

#[tauri::command]
fn get_system_volume() -> (u8, bool) {
    std::panic::catch_unwind(get_master_volume)
        .ok()
        .flatten()
        .unwrap_or((50, false))
}

#[tauri::command]
fn set_system_volume(level: u8) -> Result<u8, String> {
    std::panic::catch_unwind(move || set_master_volume(level))
        .unwrap_or_else(|_| Err("Volume control recovered safely".to_string()))
}

#[tauri::command]
fn toggle_system_mute() -> Result<bool, String> {
    std::panic::catch_unwind(toggle_master_mute)
        .unwrap_or_else(|_| Err("Mute toggle recovered safely".to_string()))
}

#[tauri::command]
fn set_system_mute(muted: bool) -> Result<bool, String> {
    std::panic::catch_unwind(move || set_master_mute(muted))
        .unwrap_or_else(|_| Err("Mute set recovered safely".to_string()))
}

#[tauri::command]
fn local_lock_pc() -> Result<(), String> {
    lock_workstation()
}

#[tauri::command]
async fn local_take_screenshot() -> Result<String, String> {
    tauri::async_runtime::spawn_blocking(capture_screen_to_file)
        .await
        .map_err(|e| e.to_string())?
}

#[tauri::command]
async fn aoi_voice_tts(
    state: State<'_, AppState>,
    text: String,
    lang: Option<String>,
    voice_id: Option<String>,
    rate: Option<f32>,
    response_id: Option<String>,
    client_id: Option<String>,
    conversation_id: Option<String>,
) -> Result<String, String> {
    let (base, token, def_rate) = {
        let cfg = state.settings.lock().unwrap();
        (
            cfg.aoi_base_url.clone(),
            cfg.aoi_bearer_token.clone(),
            cfg.voice_rate,
        )
    };
    let eff_rate = rate.unwrap_or(def_rate);
    let health = state.voice_daemon.health().await;
    if health.reachable && health.voice_provider == "deepgram" {
        return state
            .voice_daemon
            .tts_data_url(&text, voice_id.as_deref(), Some(eff_rate))
            .await;
    }
    fetch_aoi_tts(
        &base,
        &token,
        &text,
        lang.as_deref().unwrap_or(""),
        voice_id.as_deref(),
        eff_rate,
        response_id.as_deref(),
        client_id.as_deref(),
        conversation_id.as_deref(),
    )
    .await
}

#[tauri::command]
async fn aoi_voice_tts_stream(
    app: AppHandle,
    state: State<'_, AppState>,
    stream_id: String,
    text: String,
    rate: Option<f32>,
    response_id: Option<String>,
    client_id: Option<String>,
    conversation_id: Option<String>,
) -> Result<(), String> {
    let (base, token, def_rate) = {
        let cfg = state.settings.lock().unwrap();
        (
            cfg.aoi_base_url.clone(),
            cfg.aoi_bearer_token.clone(),
            cfg.voice_rate,
        )
    };
    let cancel_gen = state.tts_stream_gen.clone();
    // Load (do NOT bump) cancel_gen here so 1-sentence lookahead prefetch can overlap with
    // the currently playing stream; `aoi_voice_tts_cancel` bumps cancel_gen to abort all streams.
    let my_gen = cancel_gen.load(Ordering::SeqCst);
    let eff_rate = rate.unwrap_or(def_rate);
    let rid = response_id.unwrap_or_default();
    let cid = client_id.unwrap_or_else(|| "desktop-notch".to_string());
    let conv_id = conversation_id.unwrap_or_default();
    let daemon = state.voice_daemon.clone();
    tauri::async_runtime::spawn(async move {
        // When local daemon is actively running Deepgram voice migration, stream Deepgram Flux Jess/Sienna
        // directly over loopback so ZERO Gemini requests occur even before remote VPS deployment.
        let health = daemon.health().await;
        if health.reachable && health.voice_provider == "deepgram" {
            let _ = daemon
                .stream_tts_pcm(app, stream_id, text, rid, cid, conv_id, cancel_gen, my_gen)
                .await;
            return;
        }
        let _ = stream_aoi_tts_pcm(
            app,
            base,
            token,
            stream_id,
            text,
            eff_rate,
            rid,
            cid,
            conv_id,
            cancel_gen,
            my_gen,
        )
        .await;
    });
    Ok(())
}

#[tauri::command]
fn aoi_voice_tts_cancel(
    state: State<'_, AppState>,
    request_id: Option<String>,
    response_id: Option<String>,
    client_id: Option<String>,
    reason: Option<String>,
    played_audio_duration_ms: Option<u64>,
) {
    state.tts_stream_gen.fetch_add(1, Ordering::SeqCst);
    let (base, token) = {
        let cfg = state.settings.lock().unwrap();
        (cfg.aoi_base_url.clone(), cfg.aoi_bearer_token.clone())
    };
    let req_id = request_id.unwrap_or_default();
    let resp_id = response_id.unwrap_or_default();
    let cid = client_id.unwrap_or_else(|| "desktop-notch".to_string());
    let rsn = reason.unwrap_or_else(|| "user_stopped".to_string());
    let daemon = state.voice_daemon.clone();
    let d_req = req_id.clone();
    let d_resp = resp_id.clone();
    let d_rsn = rsn.clone();
    tauri::async_runtime::spawn(async move {
        let _ = daemon
            .post_json(
                "/control/cancel-tts",
                serde_json::json!({
                    "request_id": d_req,
                    "response_id": d_resp,
                    "reason": d_rsn,
                    "played_audio_duration_ms": played_audio_duration_ms,
                }),
            )
            .await;
    });
    if !base.trim().is_empty() {
        tauri::async_runtime::spawn(async move {
            cancel_aoi_tts_remote(
                &base,
                &token,
                &req_id,
                &resp_id,
                &cid,
                &rsn,
                played_audio_duration_ms,
            )
            .await;
        });
    }
}

#[tauri::command]
async fn aoi_voice_stt(
    state: State<'_, AppState>,
    audio_bytes: Vec<u8>,
    lang: Option<String>,
) -> Result<String, String> {
    let (base, token, def_lang, mic_allowed) = {
        let cfg = state.settings.lock().unwrap();
        (
            cfg.aoi_base_url.clone(),
            cfg.aoi_bearer_token.clone(),
            cfg.voice_lang.clone(),
            cfg.permissions.microphone,
        )
    };
    if !mic_allowed {
        return Err("Microphone permission is disabled in Friday Settings.".to_string());
    }
    let eff_lang = lang.unwrap_or(def_lang);
    let (text, _, _, _) = post_aoi_stt(&base, &token, audio_bytes, &eff_lang, "").await?;
    Ok(text)
}

#[tauri::command]
fn get_overlay_state(state: State<'_, AppState>) -> OverlayPolicyState {
    state.overlay.get_state()
}

#[tauri::command]
fn set_game_mode_manual(
    app: AppHandle,
    enabled: bool,
) -> Result<OverlayPolicyState, String> {
    let snap = commit_canonical_state(&app, |cfg, _hidden, _pinned| {
        cfg.game_mode_manual = enabled;
        if enabled {
            cfg.adaptive_mode_override = "gaming".to_string();
            cfg.adaptive_override_expires_sec = 0;
        } else if cfg.adaptive_mode_override == "gaming" {
            cfg.adaptive_mode_override = "auto".to_string();
            cfg.adaptive_override_expires_sec = 0;
        }
    })?;
    Ok(snap.overlay)
}

#[tauri::command]
fn set_notch_locked(app: AppHandle, locked: bool) -> Result<CanonicalDesktopSnapshot, String> {
    commit_canonical_state(&app, |cfg, _hidden, pinned| {
        cfg.notch_locked = locked;
        if locked {
            *pinned = false;
        }
    })
}

#[tauri::command]
fn set_island_user_hidden(app: AppHandle, hidden: bool) -> Result<CanonicalDesktopSnapshot, String> {
    commit_canonical_state(&app, |_cfg, user_hidden, _pinned| {
        *user_hidden = hidden;
    })
}

#[tauri::command]
fn set_adaptive_mode_override(
    app: AppHandle,
    mode: String,
    duration_min: u32,
) -> Result<OverlayPolicyState, String> {
    let normalized = match mode.trim().to_lowercase().as_str() {
        "gaming" => "gaming",
        "focus" => "focus",
        "media" => "media",
        "idle" => "idle",
        _ => "auto",
    };
    let snap = commit_canonical_state(&app, |cfg, _hidden, _pinned| {
        cfg.adaptive_mode_override = normalized.to_string();
        cfg.game_mode_manual = normalized == "gaming";
        cfg.adaptive_override_expires_sec = if normalized == "auto" || duration_min == 0 {
            0
        } else {
            current_epoch_sec().saturating_add((duration_min as u64) * 60)
        };
    })?;
    Ok(snap.overlay)
}

#[tauri::command]
fn get_activity_live_status(state: State<'_, AppState>) -> ActivityLiveStatus {
    let cfg = state.settings.lock().unwrap().clone();
    state.activity.get_live_status(&cfg)
}

#[tauri::command]
fn get_workspace_snapshot(state: State<'_, AppState>) -> PublicWorkspaceSnapshot {
    let snap = state.workspace_monitor.cached_snapshot();
    if snap.captured_at_ms > 0 {
        return snap;
    }
    let mappings = state.activity.list_mappings();
    let custom_rules = state.settings.lock().unwrap().activity_custom_rules.clone();
    state
        .workspace_monitor
        .snapshot_now(&mappings, &custom_rules, WorkspaceTrigger::PollRecovery)
        .0
}

#[tauri::command]
fn get_workspace_events(
    state: State<'_, AppState>,
    limit: Option<usize>,
) -> Vec<WorkspaceLifecycleEvent> {
    state
        .workspace_monitor
        .recent_events(limit.unwrap_or(40).clamp(1, 200))
}

#[tauri::command]
fn get_activity_daily_summary(
    state: State<'_, AppState>,
    date: Option<String>,
) -> DailyActivitySummary {
    state.activity.get_daily_summary(date)
}

#[tauri::command]
fn get_activity_timeline(
    state: State<'_, AppState>,
    date: Option<String>,
) -> Vec<ActivitySession> {
    state.activity.get_timeline(date)
}

#[tauri::command]
fn list_activity_mappings(state: State<'_, AppState>) -> Vec<AppIdentityMapping> {
    state.activity.list_mappings()
}

#[tauri::command]
fn upsert_activity_mapping(
    state: State<'_, AppState>,
    mapping: AppIdentityMapping,
) -> Result<Vec<AppIdentityMapping>, String> {
    state.activity.upsert_mapping(mapping)
}

#[tauri::command]
fn clear_activity_history(state: State<'_, AppState>) -> Result<(), String> {
    state.activity.clear_history()
}

#[tauri::command]
fn export_activity_json(state: State<'_, AppState>) -> Result<String, String> {
    state.activity.export_json()
}

async fn run_activity_sync(state: &AppState) -> Value {
    let (base, token, enabled) = {
        let cfg = state.settings.lock().unwrap();
        (
            cfg.aoi_base_url.clone(),
            cfg.aoi_bearer_token.clone(),
            cfg.activity_sync_enabled,
        )
    };
    if !enabled || base.trim().is_empty() {
        return serde_json::json!({
            "ok": false,
            "insertedEvents": 0,
            "upsertedSessions": 0,
            "error": if !enabled { "Sync disabled (local-only mode)" } else { "AOI URL not configured" }
        });
    }
    let device_id = std::env::var("COMPUTERNAME").unwrap_or_else(|_| "windows-desktop".to_string());
    let batch = state.activity.build_sync_batch(&device_id);
    if batch.events.is_empty() && batch.sessions.is_empty() {
        return serde_json::json!({
            "ok": true,
            "insertedEvents": 0,
            "upsertedSessions": 0,
            "error": Value::Null
        });
    }
    let payload = match serde_json::to_value(&batch) {
        Ok(v) => v,
        Err(e) => {
            state.activity.mark_sync_result(false, 0, Some(e.to_string()));
            return serde_json::json!({ "ok": false, "insertedEvents": 0, "upsertedSessions": 0, "error": e.to_string() });
        }
    };
    match post_aoi_json(&base, &token, "/api/desktop/activity/ingest", payload).await {
        Ok(resp) => {
            let cursor = resp.get("cursorMs").and_then(|v| v.as_i64()).unwrap_or(0);
            state.activity.mark_sync_result(true, cursor, None);
            resp
        }
        Err(err) => {
            state.activity.mark_sync_result(false, 0, Some(err.clone()));
            serde_json::json!({ "ok": false, "insertedEvents": 0, "upsertedSessions": 0, "error": err })
        }
    }
}

#[tauri::command]
async fn sync_activity_now(state: State<'_, AppState>) -> Result<Value, String> {
    Ok(run_activity_sync(&state).await)
}

#[tauri::command]
fn get_activity_range_summary(
    state: State<'_, AppState>,
    date: Option<String>,
    range_kind: String,
) -> RangeActivitySummary {
    state.activity.get_range_summary(date, &range_kind)
}

#[tauri::command]
fn get_activity_app_icon(state: State<'_, AppState>, app_id: String) -> Option<String> {
    let path = state.activity.get_app_exe_path(&app_id)?;
    local_actions::extract_and_cache_icon_bmp(&path, &format!("act_{app_id}"))
}

#[tauri::command]
fn list_activity_workflows(state: State<'_, AppState>) -> Vec<WorkflowRecord> {
    state.activity.list_workflows()
}

#[tauri::command]
fn update_activity_workflow(
    state: State<'_, AppState>,
    workflow_id: String,
    status: String,
    name: Option<String>,
    project_name: Option<String>,
) -> Result<Vec<WorkflowRecord>, String> {
    state.activity.update_workflow(&workflow_id, &status, name, project_name)
}

#[tauri::command]
fn get_activity_journal(state: State<'_, AppState>, date: Option<String>) -> DailyJournalEntry {
    state.activity.get_journal_entry(date)
}

#[tauri::command]
fn save_activity_journal_note(
    state: State<'_, AppState>,
    date: String,
    note: String,
    project_tags: Vec<String>,
) -> Result<JournalAnnotation, String> {
    state.activity.save_journal_note(&date, &note, project_tags)
}

#[tauri::command]
fn get_activity_proactive_suggestion(state: State<'_, AppState>) -> Option<ProactiveSuggestion> {
    state.activity.get_proactive_suggestion(None)
}

#[tauri::command]
fn get_launcher_intelligence(state: State<'_, AppState>) -> LauncherIntelligenceSnapshot {
    state.activity.get_launcher_intelligence()
}

#[tauri::command]
fn set_island_focusable(app: AppHandle, focusable: bool) {
    if let Some(island) = app.get_webview_window("island") {
        set_window_no_activate(&island, !focusable);
        if focusable {
            let _ = island.set_focus();
        }
    }
}

#[tauri::command]
fn set_overlay_transient_activity(app: AppHandle, state: State<'_, AppState>, active: bool) {
    state.overlay.set_transient_activity(active);
    let cfg = state.settings.lock().unwrap().clone();
    let pinned = *state.pinned_open.lock().unwrap();
    let env = inspect_foreground_environment();
    let (policy, changed) = state.overlay.evaluate_and_update(&env, &cfg, pinned);
    if !state.overlay.is_user_hidden() {
        if let Some(island) = app.get_webview_window("island") {
            let currently_visible = island.is_visible().unwrap_or(false);
            if policy.island_visible && !currently_visible {
                let _ = island.show();
                ensure_topmost_no_activate(&island);
            } else if !policy.island_visible && currently_visible {
                let _ = island.hide();
            }
        }
    }
    if changed {
        let _ = app.emit("overlay-state-changed", &policy);
    }
}

#[tauri::command]
fn clear_explicit_summon(app: AppHandle, state: State<'_, AppState>) {
    state.overlay.set_explicitly_summoned(false);
    let cfg = state.settings.lock().unwrap().clone();
    let pinned = *state.pinned_open.lock().unwrap();
    let env = inspect_foreground_environment();
    let (policy, changed) = state.overlay.evaluate_and_update(&env, &cfg, pinned);
    if let Some(island) = app.get_webview_window("island") {
        set_window_no_activate(&island, true);
        if policy.click_through_locked {
            let _ = island.set_ignore_cursor_events(true);
        }
        if !policy.island_visible && !state.overlay.is_user_hidden() {
            let _ = island.hide();
        }
    }
    if changed {
        let _ = app.emit("overlay-state-changed", &policy);
    }
}

#[tauri::command]
async fn get_gpu_resource_status(state: State<'_, AppState>) -> Result<GpuResourceStatus, String> {
    let cfg = state.settings.lock().unwrap().clone();
    let overlay = state.overlay.get_state();
    let metrics = state.device_monitor.sample(overlay.game_mode_active);
    let stt_health = state.local_stt.peek_health(&cfg.voice_stt_profile).await;
    let resident = stt_health.ready && stt_health.device == "cuda";
    Ok(state.gpu_manager.update(&metrics, &overlay, &cfg, resident))
}

#[tauri::command]
async fn unload_stt_gpu_vram(state: State<'_, AppState>, reason: Option<String>) -> Result<bool, String> {
    Ok(state
        .local_stt
        .unload_gpu(reason.as_deref().unwrap_or("user_requested"))
        .await)
}

#[tauri::command]
async fn voice_stt_health(state: State<'_, AppState>) -> Result<SttHealthStatus, String> {
    let (profile, needs_local) = {
        let cfg = state.settings.lock().unwrap();
        let local_only = cfg.voice_stt_provider == "local"
            || cfg.voice_privacy_mode == "local_only"
            || cfg.voice_privacy_mode == "offline_only";
        (cfg.voice_stt_profile.clone(), local_only)
    };
    if needs_local {
        Ok(state.local_stt.health(&profile).await)
    } else {
        Ok(state.local_stt.peek_health(&profile).await)
    }
}

#[tauri::command]
async fn voice_stt_set_profile(state: State<'_, AppState>, profile: String) -> Result<(), String> {
    state.local_stt.set_profile(&profile).await
}

#[tauri::command]
async fn voice_daemon_health(state: State<'_, AppState>) -> Result<VoiceDaemonHealth, String> {
    Ok(state.voice_daemon.health().await)
}

#[tauri::command]
async fn voice_daemon_status(state: State<'_, AppState>) -> Result<Value, String> {
    state.voice_daemon.status().await
}

#[tauri::command]
async fn voice_daemon_diagnostic_test(
    state: State<'_, AppState>,
    duration_s: Option<f32>,
) -> Result<Value, String> {
    let dur = duration_s.unwrap_or(2.5).clamp(0.5, 5.0);
    state
        .voice_daemon
        .post_json(
            "/control/diagnostic-test",
            serde_json::json!({ "duration_s": dur }),
        )
        .await
}

#[tauri::command]
async fn voice_daemon_ensure_started(state: State<'_, AppState>) -> Result<bool, String> {
    let (phrase, timeout_s) = {
        let cfg = state.settings.lock().unwrap();
        (cfg.wake_phrase.clone(), cfg.voice_silence_timeout_sec)
    };
    Ok(state
        .voice_daemon
        .ensure_started_and_fresh(&phrase, timeout_s)
        .await)
}

#[tauri::command]
fn voice_daemon_stop(state: State<'_, AppState>) {
    state.voice_daemon.shutdown();
}

#[tauri::command]
fn voice_privacy_probe(state: State<'_, AppState>) -> VoicePrivacySignal {
    let overlay = state.overlay.get_state();
    probe_windows_active_mic_sessions(overlay.game_mode_active || overlay.active_mode == "gaming")
}

#[tauri::command]
async fn voice_daemon_devices(state: State<'_, AppState>) -> Result<Vec<VoiceDaemonDevice>, String> {
    state.voice_daemon.devices().await
}

#[tauri::command]
async fn voice_daemon_command(
    state: State<'_, AppState>,
    path: String,
    body: Option<Value>,
) -> Result<Value, String> {
    state
        .voice_daemon
        .post_json(&path, body.unwrap_or_else(|| serde_json::json!({})))
        .await
}

#[tauri::command]
async fn voice_daemon_tts(
    state: State<'_, AppState>,
    text: String,
    voice_id: Option<String>,
    rate: Option<f32>,
) -> Result<String, String> {
    // Unified Voice Identity: route all TTS strictly through canonical AOI Gemini Aoede service
    let _ = voice_id;
    let (base, token, def_rate) = {
        let cfg = state.settings.lock().unwrap();
        (
            cfg.aoi_base_url.clone(),
            cfg.aoi_bearer_token.clone(),
            cfg.voice_rate,
        )
    };
    fetch_aoi_tts(
        &base,
        &token,
        &text,
        "en-GB",
        Some("gemini:Aoede"),
        rate.unwrap_or(def_rate),
        None,
        Some("desktop-daemon"),
        None,
    )
    .await
}

#[tauri::command]
fn voice_daemon_set_stream(app: AppHandle, state: State<'_, AppState>, enabled: bool) {
    if enabled {
        state.voice_daemon.start_event_stream(app);
    } else {
        // Phase 4: Never let a UI surface unmount tear down the persistent Rust SSE stream
        // while canonical desktop policy still wants wake/voice active!
        let cfg = state.settings.lock().unwrap().clone();
        let overlay = state.overlay.get_state();
        let game_active = overlay.game_mode_active || overlay.active_mode == "gaming";
        let policy = resolve_wake_policy(
            &cfg,
            &overlay.mode,
            game_active,
            &VoicePrivacySignal::default(),
        );
        if !policy.wants_daemon {
            state.voice_daemon.stop_event_stream();
        }
    }
}

#[tauri::command]
async fn voice_daemon_trigger_recovery(
    state: State<'_, AppState>,
    target: Option<String>,
    reason: Option<String>,
) -> Result<Value, String> {
    state
        .voice_daemon
        .post_json(
            "/control/recover",
            serde_json::json!({
                "target": target.unwrap_or_else(|| "auto".to_string()),
                "reason": reason.unwrap_or_else(|| "manual_trigger".to_string()),
            }),
        )
        .await
}

/// Phase 7 Adaptive STT Router:
/// - "local": 100% local faster-whisper (CUDA/CPU), zero cloud calls, works offline.
/// - "remote": Direct AOI Bridge /api/voice/stt.
/// - "auto": Local faster-whisper first (fast partials + finals); falls back to AOI Cloud
///   ONLY when local is unavailable or final confidence < 0.50 on speech-bearing audio.
#[tauri::command]
async fn voice_stt_transcribe(
    state: State<'_, AppState>,
    audio_bytes: Option<Vec<u8>>,
    audio_b64: Option<String>,
    lang: Option<String>,
    hotwords: Option<String>,
    prompt: Option<String>,
    is_partial: Option<bool>,
) -> Result<SttTranscribeResult, String> {
    let audio_bytes: Vec<u8> = if let Some(b64) = audio_b64 {
        use base64::Engine as _;
        base64::engine::general_purpose::STANDARD
            .decode(b64.as_bytes())
            .map_err(|e| format!("Invalid base64 audio: {e}"))?
    } else {
        audio_bytes.unwrap_or_default()
    };
    let (base, token, def_lang, mic_allowed, provider, profile, privacy_mode, allow_local_gpu) = {
        let cfg = state.settings.lock().unwrap();
        (
            cfg.aoi_base_url.clone(),
            cfg.aoi_bearer_token.clone(),
            cfg.voice_lang.clone(),
            cfg.permissions.microphone,
            cfg.voice_stt_provider.clone(),
            cfg.voice_stt_profile.clone(),
            cfg.voice_privacy_mode.clone(),
            cfg.voice_allow_local_gpu,
        )
    };
    if !mic_allowed {
        return Err("Microphone permission is disabled in Friday Settings.".to_string());
    }

    let eff_lang = lang.unwrap_or(def_lang);
    let eff_hotwords = hotwords.unwrap_or_default();
    let eff_prompt = prompt.unwrap_or_default();
    let partial = is_partial.unwrap_or(false);

    // Cloud-First, GPU-Independent Routing Policy:
    // 1. cloud_first / hybrid: try AOI Bridge Cloud (Deepgram -> Groq -> Gemini) FIRST with 0% GPU wait!
    // 2. local_only / offline_only: NEVER upload audio to cloud; use local CPU (or GPU only if allow_local_gpu).
    let is_local_only = privacy_mode == "local_only" || privacy_mode == "offline_only" || provider == "local";
    let is_cloud_first = !is_local_only
        && (privacy_mode == "cloud_first" || privacy_mode == "hybrid" || provider == "remote");

    if is_cloud_first {
        if partial {
            return Ok(SttTranscribeResult {
                ok: false,
                text: String::new(),
                error: None,
                language: eff_lang,
                confidence: 0.0,
                engine: "aoi_cloud".to_string(),
                device: "cloud".to_string(),
                latency_ms: 0,
                is_partial: true,
                used_fallback: false,
                audio_diagnostics: None,
            });
        }
        let t0 = Instant::now();
        let cloud_err = match post_aoi_stt(&base, &token, audio_bytes.clone(), &eff_lang, &eff_hotwords).await {
            Ok((text, det_lang, conf, engine)) => {
                if !text.trim().is_empty() {
                    return Ok(SttTranscribeResult {
                        ok: true,
                        text,
                        error: None,
                        language: det_lang,
                        confidence: conf,
                        engine,
                        device: "cloud".to_string(),
                        latency_ms: t0.elapsed().as_millis() as u64,
                        is_partial: false,
                        used_fallback: false,
                        audio_diagnostics: None,
                    });
                }
                "Speech captured, but recognition returned an empty transcript.".to_string()
            }
            Err(err) => err,
        };
        // Cloud failed or returned empty -> try local CPU fallback ONLY if installed
        let fb_hint = if allow_local_gpu { None } else { Some("cpu") };
        if let Ok(mut local_fb) = state
            .local_stt
            .transcribe_local(audio_bytes, &eff_lang, &eff_hotwords, &eff_prompt, false, &profile, fb_hint)
            .await
        {
            if local_fb.ok && !local_fb.text.trim().is_empty() {
                local_fb.used_fallback = true;
                return Ok(local_fb);
            }
        }
        return Err(if cloud_err.contains("empty transcript") {
            cloud_err
        } else {
            format!("Voice provider unavailable ({cloud_err})")
        });
    }

    // Local-only / Offline-only path: NEVER touch cloud; honor allow_local_gpu + GPU Resource Coordinator
    let gpu_status = state.gpu_manager.get_status();
    let device_hint = if !allow_local_gpu || gpu_status.recommended_stt_device == "cpu" {
        Some("cpu")
    } else {
        None
    };
    let local_res = state
        .local_stt
        .transcribe_local(
            audio_bytes,
            &eff_lang,
            &eff_hotwords,
            &eff_prompt,
            partial,
            &profile,
            device_hint,
        )
        .await;

    match local_res {
        Ok(res) => Ok(res),
        Err(local_err) => Err(local_err),
    }
}

#[tauri::command]
async fn get_quick_controls() -> Result<QuickControlsState, String> {
    tauri::async_runtime::spawn_blocking(|| {
        std::panic::catch_unwind(query_quick_controls_state)
            .map_err(|_| "Quick controls sample recovered safely".to_string())
    })
    .await
    .map_err(|e| e.to_string())?
}

#[tauri::command]
async fn set_brightness(level: u8) -> Result<u8, String> {
    tauri::async_runtime::spawn_blocking(move || set_display_brightness(level))
        .await
        .map_err(|e| e.to_string())?
}

#[tauri::command]
async fn set_windows_power_plan(plan: String) -> Result<String, String> {
    tauri::async_runtime::spawn_blocking(move || set_power_plan(&plan))
        .await
        .map_err(|e| e.to_string())?
}

#[tauri::command]
fn open_windows_settings(uri: String) -> Result<(), String> {
    open_windows_settings_uri(&uri)
}

#[tauri::command]
async fn get_lyrics(
    state: State<'_, AppState>,
    title: String,
    artist: String,
    album: Option<String>,
    duration_sec: Option<u32>,
) -> Result<LyricsResult, String> {
    if !state.settings.lock().unwrap().lyrics_enabled {
        return Err("Lyrics lookup is disabled in Settings".to_string());
    }
    fetch_lyrics(title, artist, album, duration_sec).await
}

#[tauri::command]
async fn get_local_device_metrics(state: State<'_, AppState>) -> Result<LocalDeviceMetrics, String> {
    if !state.settings.lock().unwrap().permissions.system_telemetry {
        return Err("Local device monitoring permission is disabled in Settings".to_string());
    }
    let fs_active = is_fullscreen_app_active();
    std::panic::catch_unwind(std::panic::AssertUnwindSafe(|| {
        state.device_monitor.sample_adaptive(fs_active, true)
    }))
    .map_err(|_| "Hardware monitor sample recovered safely".to_string())
}

#[tauri::command]
async fn get_process_diagnostics(
    state: State<'_, AppState>,
    filter: Option<String>,
    limit: Option<usize>,
) -> Result<ProcessDiagnosticsSnapshot, String> {
    if !state.settings.lock().unwrap().permissions.system_telemetry {
        return Err("Local device monitoring permission is disabled in Settings".to_string());
    }
    let lim = limit.unwrap_or(10);
    tokio::task::spawn_blocking(move || sample_process_diagnostics(filter.as_deref(), lim))
        .await
        .map_err(|e| format!("Process diagnostics task failed: {e}"))
}

#[tauri::command]
async fn get_startup_apps(state: State<'_, AppState>) -> Result<StartupAppsSnapshot, String> {
    if !state.settings.lock().unwrap().permissions.system_telemetry {
        return Err("Local device monitoring permission is disabled in Settings".to_string());
    }
    tokio::task::spawn_blocking(sample_startup_apps)
        .await
        .map_err(|e| format!("Startup apps inspection failed: {e}"))
}

#[tauri::command]
fn get_network_health_snapshot(state: State<'_, AppState>) -> NetworkHealthSnapshot {
    state.network_health.snapshot()
}

#[tauri::command]
fn get_system_health_diagnostics(state: State<'_, AppState>) -> SystemHealthDiagnostics {
    state.network_health.diagnostics()
}

#[tauri::command]
async fn run_network_probe_now(
    app: AppHandle,
    state: State<'_, AppState>,
) -> Result<NetworkHealthSnapshot, String> {
    let events = state.network_health.run_probe_cycle(true, true, true).await;
    let snap = state.network_health.snapshot();
    let _ = app.emit("network-health-changed", &snap);
    for ev in events {
        let _ = app.emit("system-health-event", &ev);
    }
    Ok(snap)
}

#[tauri::command]
fn local_launch_app(
    state: State<'_, AppState>,
    query: String,
    folder_arg: Option<String>,
) -> ActionExecutionResult {
    state
        .local_actions
        .launch_app(&query, folder_arg.as_deref())
}

#[tauri::command]
fn local_launch_app_by_id(state: State<'_, AppState>, app_id: String) -> ActionExecutionResult {
    state.local_actions.launch_app_by_id(&app_id)
}

#[tauri::command]
fn local_list_pinned_apps(state: State<'_, AppState>) -> Vec<String> {
    state.local_actions.list_pinned_apps()
}

#[tauri::command]
fn local_toggle_pin_app(state: State<'_, AppState>, app_id: String) -> Result<Vec<String>, String> {
    state.local_actions.toggle_pin_app(&app_id)
}

#[tauri::command]
fn local_open_url(state: State<'_, AppState>, url: String) -> ActionExecutionResult {
    state.local_actions.open_url(&url)
}

#[tauri::command]
fn local_open_app_uri(state: State<'_, AppState>, uri: String) -> ActionExecutionResult {
    state.local_actions.open_app_uri(&uri)
}

#[tauri::command]
fn local_list_registered_protocols(state: State<'_, AppState>) -> Vec<String> {
    state.local_actions.registered_app_protocols()
}

#[tauri::command]
async fn local_word_action(
    action: String,
    text: Option<String>,
    file_name: Option<String>,
    replace: Option<bool>,
) -> desktop_automation::WordActionResult {
    tauri::async_runtime::spawn_blocking(move || {
        desktop_automation::execute_word_action(
            &action,
            text.as_deref(),
            file_name.as_deref(),
            replace.unwrap_or(false),
        )
    })
    .await
    .unwrap_or_else(|e| desktop_automation::WordActionResult {
        ok: false,
        action: "unknown".to_string(),
        verified: false,
        status: "failed".to_string(),
        message: format!("Word automation worker failed: {e}"),
        document_name: None,
        file_path: None,
        content_preview: None,
        blocker: Some("worker_panic".to_string()),
        total_ms: 0,
    })
}

#[tauri::command]
async fn local_spotify_play(
    state: State<'_, AppState>,
    query: String,
    uri: Option<String>,
    auto_trigger_play: Option<bool>,
    search_only: Option<bool>,
    artist: Option<String>,
    track_hint: Option<String>,
    selected_title: Option<String>,
) -> Result<desktop_automation::SpotifyPlayResult, String> {
    let t0 = std::time::Instant::now();
    let clean_q = query.trim().to_string();
    let is_search_only = search_only.unwrap_or(false);
    let trigger = auto_trigger_play.unwrap_or(!is_search_only);
    let explicit_direct_uri = uri
        .as_deref()
        .map(|u| u.trim())
        .filter(|u| {
            let low = u.to_ascii_lowercase();
            low.starts_with("spotify:track:")
                || low.starts_with("spotify:album:")
                || low.starts_with("spotify:artist:")
                || low.starts_with("spotify:playlist:")
        })
        .map(|u| u.to_string());
    let target_uri = uri
        .filter(|u| !u.trim().is_empty())
        .unwrap_or_else(|| format!("spotify:search:{}", clean_q));
    let valid_uri = match desktop_automation::validate_spotify_uri(&target_uri) {
        Ok(v) => v,
        Err(err) => {
            return Ok(desktop_automation::SpotifyPlayResult {
                ok: false,
                opened_in_app: false,
                playback_verified: false,
                status: "failed".to_string(),
                message: err,
                uri: target_uri,
                observed_title: None,
                observed_artist: None,
                window_identity: None,
                search_query: Some(clean_q),
                execution_method: "rejected_non_spotify_uri".to_string(),
                candidates: Vec::new(),
                selected_track: None,
                playback_state: "failed".to_string(),
                playback_dispatch_result: Some("rejected".to_string()),
                gsmtc_verification_result: None,
                needs_ocr_fallback: false,
                total_ms: t0.elapsed().as_millis() as u64,
            });
        }
    };

    // Idempotency guard: avoid restarting or pausing if the requested track is already playing.
    let pre_media = win_native::query_native_media_state(Some("Spotify"));
    if !is_search_only
        && pre_media.available
        && pre_media.playing
        && desktop_automation::matches_spotify_media(&clean_q, &pre_media.title, &pre_media.artist)
    {
        return Ok(desktop_automation::SpotifyPlayResult {
            ok: true,
            opened_in_app: true,
            playback_verified: true,
            status: "already_playing_verified".to_string(),
            message: format!(
                "{} is already playing on Spotify.",
                if pre_media.title.is_empty() {
                    clean_q.as_str()
                } else {
                    pre_media.title.as_str()
                }
            ),
            uri: valid_uri,
            observed_title: if pre_media.title.is_empty() { None } else { Some(pre_media.title) },
            observed_artist: if pre_media.artist.is_empty() { None } else { Some(pre_media.artist) },
            window_identity: None,
            search_query: Some(clean_q),
            execution_method: "gsmtc_already_playing".to_string(),
            candidates: Vec::new(),
            selected_track: None,
            playback_state: "playback_verified".to_string(),
            playback_dispatch_result: Some("skipped_already_playing".to_string()),
            gsmtc_verification_result: Some("matched_playing".to_string()),
            needs_ocr_fallback: false,
            total_ms: t0.elapsed().as_millis() as u64,
        });
    }

    // Native Spotify desktop path (ZERO browser fallback):
    // Prefer direct native spotify:track/album/artist/playlist URI when explicitly selected,
    // otherwise operate Spotify's own search input via UI Automation + physical typing.
    let execution_method: String;
    let mut window_identity: Option<String> = None;
    let mut candidates: Vec<desktop_automation::SpotifyTrackCandidate> = Vec::new();
    let mut selected_track: Option<desktop_automation::SpotifyTrackCandidate> = None;
    let mut needs_ocr_fallback = false;
    let dispatch_result: Option<String>;

    if let Some(direct_uri) = explicit_direct_uri {
        execution_method = "spotify_uri_direct".to_string();
        let open_res = state.local_actions.open_app_uri(&direct_uri);
        if !open_res.ok {
            return Ok(desktop_automation::SpotifyPlayResult {
                ok: false,
                opened_in_app: false,
                playback_verified: false,
                status: open_res.status,
                message: open_res.message,
                uri: direct_uri,
                observed_title: None,
                observed_artist: None,
                window_identity: None,
                search_query: Some(clean_q),
                execution_method,
                candidates,
                selected_track: None,
                playback_state: "failed".to_string(),
                playback_dispatch_result: Some("uri_open_failed".to_string()),
                gsmtc_verification_result: None,
                needs_ocr_fallback: false,
                total_ms: t0.elapsed().as_millis() as u64,
            });
        }
        let (invoked, detail) = tauri::async_runtime::spawn_blocking(move || {
            desktop_automation::trigger_spotify_uia_play(trigger)
        })
        .await
        .unwrap_or((false, "worker_failed".to_string()));
        dispatch_result = Some(if invoked { detail } else { "uri_opened".to_string() });
    } else {
        // Ensure Spotify desktop app is running (never launches a browser!).
        let ensure_res = state.local_actions.open_app_uri("spotify:");
        if !ensure_res.ok {
            return Ok(desktop_automation::SpotifyPlayResult {
                ok: false,
                opened_in_app: false,
                playback_verified: false,
                status: "not_installed".to_string(),
                message: "Spotify desktop isn't available on this PC. I won't open a browser instead.".to_string(),
                uri: valid_uri,
                observed_title: None,
                observed_artist: None,
                window_identity: None,
                search_query: Some(clean_q),
                execution_method: "unavailable".to_string(),
                candidates,
                selected_track: None,
                playback_state: "failed".to_string(),
                playback_dispatch_result: Some("spotify_unavailable".to_string()),
                gsmtc_verification_result: None,
                needs_ocr_fallback: false,
                total_ms: t0.elapsed().as_millis() as u64,
            });
        }
        tokio::time::sleep(std::time::Duration::from_millis(450)).await;
        let q_clone = clean_q.clone();
        let art_clone = artist.clone();
        let trk_clone = track_hint.clone();
        let sel_clone = selected_title.clone();
        let ui_res = tauri::async_runtime::spawn_blocking(move || {
            desktop_automation::operate_spotify_desktop_search(
                &q_clone,
                trigger,
                is_search_only,
                sel_clone.as_deref(),
                art_clone.as_deref(),
                trk_clone.as_deref(),
            )
        })
        .await
        .map_err(|e| format!("Spotify UI worker failed: {e}"))?;

        window_identity = ui_res.window_identity;
        execution_method = ui_res.method;
        needs_ocr_fallback = ui_res.needs_ocr_fallback;
        candidates = ui_res.candidates;

        if !ui_res.window_found {
            return Ok(desktop_automation::SpotifyPlayResult {
                ok: false,
                opened_in_app: false,
                playback_verified: false,
                status: "failed".to_string(),
                message: "Spotify desktop window could not be accessed.".to_string(),
                uri: valid_uri,
                observed_title: None,
                observed_artist: None,
                window_identity,
                search_query: Some(clean_q),
                execution_method,
                candidates,
                selected_track: None,
                playback_state: "failed".to_string(),
                playback_dispatch_result: Some(format!(
                    "{}|search_input_found={}",
                    ui_res.detail, ui_res.search_input_found
                )),
                gsmtc_verification_result: None,
                needs_ocr_fallback,
                total_ms: t0.elapsed().as_millis() as u64,
            });
        }

        if is_search_only {
            let has_cands = !candidates.is_empty();
            return Ok(desktop_automation::SpotifyPlayResult {
                ok: ui_res.typed_query || has_cands,
                opened_in_app: true,
                playback_verified: false,
                status: if !has_cands { "search_opened" } else { "candidates_ready" }.to_string(),
                message: if has_cands {
                    format!("Searched Spotify for {clean_q} and found {} match(es).", candidates.len())
                } else if ui_res.typed_query {
                    format!("Entered {clean_q} in Spotify search.")
                } else {
                    "Opened Spotify, but couldn't locate the search field via UI Automation.".to_string()
                },
                uri: valid_uri,
                observed_title: None,
                observed_artist: None,
                window_identity,
                search_query: Some(clean_q),
                execution_method,
                candidates,
                selected_track: None,
                playback_state: if !has_cands { "searching" } else { "candidates_ready" }.to_string(),
                playback_dispatch_result: Some(format!(
                    "{}|search_input_found={}",
                    ui_res.detail, ui_res.search_input_found
                )),
                gsmtc_verification_result: None,
                needs_ocr_fallback,
                total_ms: t0.elapsed().as_millis() as u64,
            });
        }

        if ui_res.played_label.is_none() && candidates.len() > 1 {
            let (_, ranked, decision) = desktop_automation::select_spotify_candidate(
                &clean_q,
                artist.as_deref(),
                selected_title.as_deref().or(track_hint.as_deref()),
                &candidates,
            );
            if decision == "ambiguous" {
                return Ok(desktop_automation::SpotifyPlayResult {
                    ok: true,
                    opened_in_app: true,
                    playback_verified: false,
                    status: "awaiting_selection".to_string(),
                    message: "Found multiple matches in Spotify. Which version do you want?".to_string(),
                    uri: valid_uri,
                    observed_title: None,
                    observed_artist: None,
                    window_identity,
                    search_query: Some(clean_q),
                    execution_method,
                    candidates: ranked,
                    selected_track: None,
                    playback_state: "awaiting_selection".to_string(),
                    playback_dispatch_result: Some("ambiguous_candidates".to_string()),
                    gsmtc_verification_result: None,
                    needs_ocr_fallback: false,
                    total_ms: t0.elapsed().as_millis() as u64,
                });
            }
        }
        selected_track = if ui_res.played_label.is_some() {
            candidates.first().cloned()
        } else {
            None
        };
        dispatch_result = Some(ui_res.played_label.unwrap_or_else(|| ui_res.detail));
    }

    // Bounded GSMTC verification polling (up to 8 checks over ~3.6s, returning immediately on match)
    // to absorb Spotify buffering and delayed media-session updates without slowing fast starts.
    let mut media = pre_media;
    let mut playback_verified = false;
    for _ in 0..8 {
        tokio::time::sleep(std::time::Duration::from_millis(450)).await;
        media = win_native::query_native_media_state(Some("Spotify"));
        let matches_track = desktop_automation::matches_spotify_media(
            &clean_q,
            &media.title,
            &media.artist,
        );
        if media.available && media.playing && matches_track {
            playback_verified = true;
            break;
        }
    }

    let gsmtc_summary = if playback_verified {
        format!("verified:{}:{}", media.title, media.artist)
    } else if media.available && media.playing {
        format!("unmatched_playing:{}:{}", media.title, media.artist)
    } else if media.available {
        "paused_or_stopped".to_string()
    } else {
        "session_unavailable".to_string()
    };

    let playback_state = if playback_verified {
        "playback_verified"
    } else if media.available && media.playing {
        "playing"
    } else {
        "playback_dispatched"
    };

    Ok(desktop_automation::SpotifyPlayResult {
        ok: true,
        opened_in_app: true,
        playback_verified,
        status: if playback_verified {
            "playing_verified".to_string()
        } else if media.available && media.playing {
            "playing_unmatched".to_string()
        } else {
            "playback_dispatched".to_string()
        },
        message: if playback_verified {
            format!("Playing {clean_q} on Spotify.")
        } else if media.available && media.playing {
            format!("Spotify is playing {}, not {clean_q}.", media.title)
        } else {
            "Spotify received the request, but I couldn't confirm playback.".to_string()
        },
        uri: valid_uri,
        observed_title: if media.title.is_empty() { None } else { Some(media.title) },
        observed_artist: if media.artist.is_empty() { None } else { Some(media.artist) },
        window_identity,
        search_query: Some(clean_q),
        execution_method,
        candidates,
        selected_track,
        playback_state: playback_state.to_string(),
        playback_dispatch_result: dispatch_result,
        gsmtc_verification_result: Some(gsmtc_summary),
        needs_ocr_fallback,
        total_ms: t0.elapsed().as_millis() as u64,
    })
}

#[tauri::command]
async fn local_desktop_focus_window(app_query: String) -> desktop_automation::DesktopAutoResult {
    tauri::async_runtime::spawn_blocking(move || desktop_automation::focus_application_window(&app_query))
        .await
        .unwrap_or_else(|e| desktop_automation::DesktopAutoResult {
            ok: false,
            verified: false,
            status: "failed".to_string(),
            message: format!("Focus worker failed: {e}"),
            target_window: None,
            total_ms: 0,
        })
}

#[tauri::command]
async fn local_desktop_type_text(
    text: String,
    target_app: Option<String>,
) -> desktop_automation::DesktopAutoResult {
    tauri::async_runtime::spawn_blocking(move || {
        desktop_automation::send_unicode_text(&text, target_app.as_deref())
    })
    .await
    .unwrap_or_else(|e| desktop_automation::DesktopAutoResult {
        ok: false,
        verified: false,
        status: "failed".to_string(),
        message: format!("Input worker failed: {e}"),
        target_window: None,
        total_ms: 0,
    })
}

#[tauri::command]
fn open_desktop_workspace(
    app: AppHandle,
    state: State<'_, AppState>,
    mode: Option<String>,
    target_kind: Option<String>,
    target_id: Option<String>,
) -> Result<desktop_vision::CaptureSessionStatus, String> {
    let status = state.desktop_vision.configure(
        true,
        mode.as_deref().unwrap_or("observe"),
        target_kind.as_deref().unwrap_or("monitor"),
        target_id.as_deref().unwrap_or("primary"),
        None,
    );
    if let Some(w) = app.get_webview_window("desktop_workspace") {
        let _ = w.unminimize();
        let _ = w.center();
        w.show().map_err(|e| e.to_string())?;
        let _ = w.set_focus();
    }
    let _ = app.emit("desktop-capture-status-changed", &status);
    Ok(status)
}

#[tauri::command]
fn close_desktop_workspace(
    app: AppHandle,
    state: State<'_, AppState>,
) -> Result<desktop_vision::CaptureSessionStatus, String> {
    if let Some(w) = app.get_webview_window("desktop_workspace") {
        let _ = w.hide();
    }
    let status = state.desktop_vision.stop();
    let _ = app.emit("desktop-capture-status-changed", &status);
    Ok(status)
}

#[tauri::command]
fn desktop_list_monitors_detailed() -> window_manager::MonitorSummary {
    window_manager::list_monitors_detailed()
}

#[tauri::command]
fn desktop_list_windows_detailed() -> Vec<window_manager::DetailedWindowInfo> {
    window_manager::list_windows_detailed()
}

#[tauri::command]
#[allow(clippy::too_many_arguments)]
async fn desktop_manage_window(
    hwnd: Option<isize>,
    query: Option<String>,
    action: String,
    target_monitor: Option<String>,
    snap: Option<String>,
    x: Option<i32>,
    y: Option<i32>,
    width: Option<i32>,
    height: Option<i32>,
) -> window_manager::WindowActionResult {
    tauri::async_runtime::spawn_blocking(move || {
        window_manager::manage_window(
            hwnd,
            query.as_deref(),
            &action,
            target_monitor.as_deref(),
            snap.as_deref(),
            x,
            y,
            width,
            height,
        )
    })
    .await
    .unwrap_or_else(|e| window_manager::WindowActionResult {
        ok: false,
        verified: false,
        action: "error".to_string(),
        status: "failed".to_string(),
        message: format!("Window manager task failed: {e}"),
        hwnd,
        window_title: None,
        monitor_id: None,
        monitor_label: None,
        bounds: None,
        minimized: false,
        maximized: false,
        duration_ms: 0,
    })
}

#[tauri::command]
async fn desktop_inspect_ui(
    hwnd: Option<isize>,
    query: Option<String>,
    max_nodes: Option<usize>,
) -> window_manager::UiInspectResult {
    tauri::async_runtime::spawn_blocking(move || {
        window_manager::inspect_ui_elements(hwnd, query.as_deref(), max_nodes.unwrap_or(80))
    })
    .await
    .unwrap_or_else(|e| window_manager::UiInspectResult {
        ok: false,
        hwnd: hwnd.unwrap_or(0),
        window_title: String::new(),
        rect_fingerprint: String::new(),
        window_bounds: [0, 0, 0, 0],
        element_count: 0,
        elements: vec![],
        truncated: false,
        duration_ms: 0,
        error: Some(format!("UI inspection task failed: {e}")),
    })
}

#[tauri::command]
async fn desktop_click_element(
    state: State<'_, AppState>,
    hwnd: Option<isize>,
    query: Option<String>,
    element_name_or_id: String,
    expected_fingerprint: Option<String>,
) -> Result<window_manager::DirectInputResult, String> {
    let vision_status = state.desktop_vision.status();
    let direct_ok = vision_status.authorized && vision_status.mode == "direct_control";
    Ok(
        tauri::async_runtime::spawn_blocking(move || {
            window_manager::click_ui_element(
                hwnd,
                query.as_deref(),
                &element_name_or_id,
                expected_fingerprint.as_deref(),
                direct_ok,
            )
        })
        .await
        .unwrap_or_else(|e| window_manager::DirectInputResult {
            ok: false,
            verified: false,
            status: "failed".to_string(),
            message: format!("UI click task failed: {e}"),
            physical_x: None,
            physical_y: None,
            blocked_reason: None,
            duration_ms: 0,
        }),
    )
}

#[tauri::command]
fn desktop_configure_capture(
    app: AppHandle,
    state: State<'_, AppState>,
    authorized: bool,
    mode: String,
    target_kind: String,
    target_id: String,
    max_width: Option<u32>,
) -> desktop_vision::CaptureSessionStatus {
    let status = state
        .desktop_vision
        .configure(authorized, &mode, &target_kind, &target_id, max_width);
    let _ = app.emit("desktop-capture-status-changed", &status);
    status
}

#[tauri::command]
fn desktop_capture_status(state: State<'_, AppState>) -> desktop_vision::CaptureSessionStatus {
    state.desktop_vision.status()
}

#[tauri::command]
fn desktop_stop_capture(
    app: AppHandle,
    state: State<'_, AppState>,
) -> desktop_vision::CaptureSessionStatus {
    let status = state.desktop_vision.stop();
    let _ = app.emit("desktop-capture-status-changed", &status);
    status
}

#[tauri::command]
async fn desktop_capture_frame(
    state: State<'_, AppState>,
    override_kind: Option<String>,
    override_target: Option<String>,
    max_width_override: Option<u32>,
    force: Option<bool>,
) -> Result<desktop_vision::DesktopFrameResponse, String> {
    let svc = state.desktop_vision.clone();
    tauri::async_runtime::spawn_blocking(move || {
        svc.capture_frame(
            override_kind.as_deref(),
            override_target.as_deref(),
            max_width_override,
            force.unwrap_or(false),
        )
    })
    .await
    .map_err(|e| format!("Capture worker failed: {e}"))
}

#[tauri::command]
async fn desktop_capture_window_roi(
    state: State<'_, AppState>,
    target_id: String,
    roi: [f32; 4],
    max_width_override: Option<u32>,
) -> Result<desktop_vision::DesktopFrameResponse, String> {
    let svc = state.desktop_vision.clone();
    tauri::async_runtime::spawn_blocking(move || svc.capture_window_roi(&target_id, roi, max_width_override))
        .await
        .map_err(|e| format!("ROI capture task failed: {e}"))
}

#[tauri::command]
fn desktop_cancel_input_lease() -> bool {
    window_manager::cancel_active_input_lease();
    true
}

#[tauri::command]
async fn desktop_dispatch_input(
    state: State<'_, AppState>,
    mut request: window_manager::DirectInputRequest,
) -> Result<window_manager::DirectInputResult, String> {
    let vision_status = state.desktop_vision.status();
    let authorized_mode = vision_status.authorized && vision_status.mode == "direct_control";
    if !authorized_mode {
        request.direct_control_authorized = false;
    }
    Ok(
        tauri::async_runtime::spawn_blocking(move || window_manager::dispatch_direct_input(request))
            .await
            .unwrap_or_else(|e| window_manager::DirectInputResult {
                ok: false,
                verified: false,
                status: "failed".to_string(),
                message: format!("Direct input task failed: {e}"),
                physical_x: None,
                physical_y: None,
                blocked_reason: None,
                duration_ms: 0,
            }),
    )
}

#[tauri::command]
fn get_device_identity() -> serde_json::Value {
    let hostname = std::env::var("COMPUTERNAME")
        .or_else(|_| std::env::var("HOSTNAME"))
        .unwrap_or_else(|_| "windows-desktop".to_string());
    let os_name = if cfg!(target_os = "windows") {
        "windows"
    } else if cfg!(target_os = "linux") {
        "linux"
    } else if cfg!(target_os = "macos") {
        "macos"
    } else {
        std::env::consts::OS
    };
    let display_name = if os_name == "windows" {
        "Windows Desktop"
    } else if os_name == "linux" {
        "Linux Workstation"
    } else {
        "Desktop"
    };
    serde_json::json!({
        "deviceId": hostname,
        "deviceName": display_name,
        "operatingSystem": os_name,
        "architecture": std::env::consts::ARCH,
        "hostname": hostname,
        "clientType": "friday_notch",
    })
}

#[tauri::command]
fn local_open_folder(state: State<'_, AppState>, folder: String) -> ActionExecutionResult {
    state.local_actions.open_folder(&folder)
}

#[tauri::command]
fn local_list_apps(state: State<'_, AppState>, query: Option<String>) -> Vec<AppEntry> {
    state.local_actions.list_apps(query.as_deref())
}

#[tauri::command]
fn local_refresh_apps(state: State<'_, AppState>) -> Vec<AppEntry> {
    state.local_actions.refresh_registry()
}

#[tauri::command]
fn local_get_audit_log(state: State<'_, AppState>) -> Vec<ExecutionAuditEntry> {
    state.local_actions.get_audit_log()
}

#[tauri::command]
fn local_get_registry_status(state: State<'_, AppState>) -> RegistryStatus {
    state.local_actions.get_registry_status()
}

#[tauri::command]
fn local_add_custom_app(
    state: State<'_, AppState>,
    display_name: String,
    target_path: String,
    aliases: Vec<String>,
) -> Result<RegistryStatus, String> {
    state
        .local_actions
        .add_custom_app(display_name, target_path, aliases)
}

#[tauri::command]
fn local_remove_custom_app(state: State<'_, AppState>, id: String) -> Result<RegistryStatus, String> {
    state.local_actions.remove_custom_app(&id)
}

#[tauri::command]
fn local_add_custom_dir(
    state: State<'_, AppState>,
    dir_path: String,
) -> Result<RegistryStatus, String> {
    state.local_actions.add_custom_dir(dir_path)
}

#[tauri::command]
fn local_remove_custom_dir(
    state: State<'_, AppState>,
    dir_path: String,
) -> Result<RegistryStatus, String> {
    state.local_actions.remove_custom_dir(&dir_path)
}

#[tauri::command]
fn local_add_alias(
    state: State<'_, AppState>,
    app_id: String,
    alias: String,
) -> Result<RegistryStatus, String> {
    state.local_actions.add_alias(&app_id, &alias)
}

#[tauri::command]
async fn local_get_app_icon(
    state: State<'_, AppState>,
    app_id: String,
) -> Result<Option<String>, String> {
    Ok(state.local_actions.get_app_icon(&app_id))
}

#[tauri::command]
fn local_list_windows(state: State<'_, AppState>) -> Vec<RunningWindow> {
    state.local_actions.list_running_windows()
}

#[tauri::command]
fn local_close_app(state: State<'_, AppState>, query: String) -> ActionExecutionResult {
    state.local_actions.close_app(&query)
}

#[tauri::command]
async fn aoi_ping_vps(state: State<'_, AppState>) -> Result<VpsHealthPing, String> {
    let (base, token) = {
        let cfg = state.settings.lock().unwrap();
        (cfg.aoi_base_url.clone(), cfg.aoi_bearer_token.clone())
    };
    let start = Instant::now();
    match fetch_aoi_json(&base, &token, "/api/health").await {
        Ok(_) => Ok(VpsHealthPing {
            online: true,
            latency_ms: start.elapsed().as_millis() as u64,
            error: None,
        }),
        Err(err) => Ok(VpsHealthPing {
            online: false,
            latency_ms: start.elapsed().as_millis() as u64,
            error: Some(err),
        }),
    }
}

#[tauri::command]
async fn aoi_get(state: State<'_, AppState>, path: String) -> Result<Value, String> {
    let (base, token) = {
        let cfg = state.settings.lock().unwrap();
        (cfg.aoi_base_url.clone(), cfg.aoi_bearer_token.clone())
    };
    fetch_aoi_json(&base, &token, &path).await
}

#[tauri::command]
async fn aoi_post(
    state: State<'_, AppState>,
    path: String,
    payload: Value,
) -> Result<Value, String> {
    let (base, token) = {
        let cfg = state.settings.lock().unwrap();
        (cfg.aoi_base_url.clone(), cfg.aoi_bearer_token.clone())
    };
    post_aoi_json(&base, &token, &path, payload).await
}

#[tauri::command]
async fn aoi_delete(state: State<'_, AppState>, path: String) -> Result<Value, String> {
    let (base, token) = {
        let cfg = state.settings.lock().unwrap();
        (cfg.aoi_base_url.clone(), cfg.aoi_bearer_token.clone())
    };
    delete_aoi_json(&base, &token, &path).await
}

#[tauri::command]
async fn aoi_upload_bytes(
    state: State<'_, AppState>,
    path: String,
    bytes: Vec<u8>,
    mime_type: String,
) -> Result<Value, String> {
    let (base, token) = {
        let cfg = state.settings.lock().unwrap();
        (cfg.aoi_base_url.clone(), cfg.aoi_bearer_token.clone())
    };
    upload_aoi_bytes(&base, &token, &path, bytes, &mime_type).await
}

#[tauri::command]
async fn aoi_download_beam_item(
    state: State<'_, AppState>,
    item_id: String,
    filename: String,
    copy_to_clipboard: bool,
) -> Result<String, String> {
    let (base, token) = {
        let cfg = state.settings.lock().unwrap();
        (cfg.aoi_base_url.clone(), cfg.aoi_bearer_token.clone())
    };
    let saved_path = download_aoi_file(&base, &token, &item_id, &filename).await?;
    if copy_to_clipboard {
        let _ = write_clipboard_files(std::slice::from_ref(&saved_path));
    }
    Ok(saved_path)
}

#[tauri::command]
async fn aoi_upload_local_file(
    state: State<'_, AppState>,
    file_path: String,
) -> Result<Value, String> {
    let p = std::path::Path::new(&file_path);
    if !p.is_file() {
        return Err("Only files can be beamed to AOI".to_string());
    }
    let bytes = std::fs::read(p).map_err(|e| e.to_string())?;
    let name = p
        .file_name()
        .map(|n| n.to_string_lossy().to_string())
        .unwrap_or_else(|| "file.bin".to_string());
    let encoded_name: String = name
        .bytes()
        .map(|b| {
            if b.is_ascii_alphanumeric() || matches!(b, b'-' | b'_' | b'.') {
                (b as char).to_string()
            } else {
                format!("%{:02X}", b)
            }
        })
        .collect();
    let (base, token) = {
        let cfg = state.settings.lock().unwrap();
        (cfg.aoi_base_url.clone(), cfg.aoi_bearer_token.clone())
    };
    let path = format!("/api/beam/upload?filename={}", encoded_name);
    upload_aoi_bytes(&base, &token, &path, bytes, "application/octet-stream").await
}

#[tauri::command]
async fn aoi_chat_stream(
    app: AppHandle,
    state: State<'_, AppState>,
    request_id: String,
    messages: Vec<AoiChatMessage>,
    conversation_id: Option<String>,
    attachments: Option<Vec<AoiChatAttachment>>,
    client_surface: Option<String>,
    voice_mode: Option<bool>,
) -> Result<(), String> {
    let (base, token) = {
        let cfg = state.settings.lock().unwrap();
        (cfg.aoi_base_url.clone(), cfg.aoi_bearer_token.clone())
    };
    stream_aoi_chat(
        app,
        base,
        token,
        request_id,
        messages,
        conversation_id,
        attachments,
        client_surface,
        voice_mode,
    )
    .await
}

#[cfg_attr(mobile, tauri::mobile_entry_point)]
pub fn run() {
    if !acquire_single_instance_lock() {
        return;
    }
    let mut initial_settings = load_settings();
    let mut init_pinned = false;
    if normalize_canonical_invariants(&mut initial_settings, &mut init_pinned, current_epoch_sec()) {
        let _ = save_settings(&initial_settings);
    }
    let initial_activity = ActivityTracker::new();
    initial_activity.prune_retention(initial_settings.activity_retention_days);

    tauri::Builder::default()
        .manage(AppState {
            settings: Mutex::new(initial_settings.clone()),
            pinned_open: Mutex::new(false),
            active_island_hitbox: Mutex::new(if initial_settings.notch_style == "floating" {
                (158.0, 30.0)
            } else {
                (110.0, 10.0)
            }),
            active_island_top_offset: Mutex::new(if initial_settings.notch_style == "floating" {
                initial_settings.floating_top_offset_px.clamp(4, 32) as f64
            } else {
                0.0
            }),
            revision: AtomicU64::new(1),
            welcome_claimed: std::sync::atomic::AtomicBool::new(false),
            state_lock: Mutex::new(()),
            tray_handles: Mutex::new(None),
            device_monitor: DeviceMonitor::new(),
            gaming_sessions: GamingSessionTracker::new(),
            gpu_manager: GpuResourceManager::new(),
            local_actions: LocalActionEngine::new(),
            local_stt: LocalSttSupervisor::new(),
            voice_daemon: VoiceDaemonBridge::new(),
            tts_stream_gen: std::sync::Arc::new(AtomicU64::new(0)),
            network_health: NetworkHealthMonitor::new(),
            overlay: OverlayController::new(),
            clipboard: ClipboardHistory::new(initial_settings.clipboard_remember_restart),
            quick_captures: QuickCaptureStore::new(),
            activity: initial_activity,
            workspace_monitor: WorkspaceMonitor::new(),
            desktop_vision: std::sync::Arc::new(desktop_vision::DesktopVisionService::new()),
        })
        .setup(move |app| {
            // 1. Apply true Win32 DWM transparency & position FIXED 700x340 top-center Island canvas ONCE!
            if let Some(island) = app.get_webview_window("island") {
                apply_true_transparency(&island);
                let _ = position_island_top_center(
                    &island,
                    initial_settings.monitor_index,
                    ISLAND_CANVAS_W,
                    ISLAND_CANVAS_H,
                );
                let _ = island.set_ignore_cursor_events(true);

                // Auto-approve WebView2 microphone requests when Friday Desktop's own mic permission is enabled
                // (prevents WebView2 from popping up or blocking mic prompts on a frameless overlay)
                #[cfg(windows)]
                {
                    let perm_app = app.handle().clone();
                    let _ = island.with_webview(move |wv| unsafe {
                        use webview2_com::Microsoft::Web::WebView2::Win32::{
                            COREWEBVIEW2_PERMISSION_KIND_MICROPHONE,
                            COREWEBVIEW2_PERMISSION_STATE_ALLOW,
                            COREWEBVIEW2_PERMISSION_STATE_DENY,
                        };
                        use webview2_com::PermissionRequestedEventHandler;
                        if let Ok(core) = wv.controller().CoreWebView2() {
                            let mut token = 0i64;
                            let handler = PermissionRequestedEventHandler::create(Box::new(
                                move |_, args| {
                                    if let Some(args) = args {
                                        let mut kind = Default::default();
                                        if args.PermissionKind(&mut kind).is_ok()
                                            && kind == COREWEBVIEW2_PERMISSION_KIND_MICROPHONE
                                        {
                                            let allowed = perm_app
                                                .try_state::<AppState>()
                                                .map(|st| st.settings.lock().unwrap().permissions.microphone)
                                                .unwrap_or(true);
                                            let state = if allowed {
                                                COREWEBVIEW2_PERMISSION_STATE_ALLOW
                                            } else {
                                                COREWEBVIEW2_PERMISSION_STATE_DENY
                                            };
                                            let _ = args.SetState(state);
                                        }
                                    }
                                    Ok(())
                                },
                            ));
                            let _ = core.add_PermissionRequested(&handler, &mut token);
                        }
                    });
                }
            }

            // 2. Apply true Win32 DWM transparency to Mascot & restore if detached
            if let Some(mascot) = app.get_webview_window("mascot") {
                apply_true_transparency(&mascot);
                if initial_settings.mascot_detached {
                    let _ = position_mascot_clamped(
                        &mascot,
                        initial_settings.mascot_x,
                        initial_settings.mascot_y,
                        136.0,
                        146.0,
                    );
                    let _ = mascot.show();
                }
            }

            // 2b. Apply Win11 rounded dark chrome & intercept close -> hide so Settings reopens instantaneously
            if let Some(settings_win) = app.get_webview_window("settings") {
                apply_settings_window_chrome(&settings_win);
                let win_clone = settings_win.clone();
                settings_win.on_window_event(move |event| {
                    if let tauri::WindowEvent::CloseRequested { api, .. } = event {
                        api.prevent_close();
                        let _ = win_clone.hide();
                    }
                });
            }

            // 2c. Live Desktop Workspace window — hide on close AND immediately stop screen capture!
            if let Some(ws_win) = app.get_webview_window("desktop_workspace") {
                apply_settings_window_chrome(&ws_win);
                let ws_clone = ws_win.clone();
                let ws_app = app.handle().clone();
                ws_win.on_window_event(move |event| {
                    if let tauri::WindowEvent::CloseRequested { api, .. } = event {
                        api.prevent_close();
                        let _ = ws_clone.hide();
                        if let Some(st) = ws_app.try_state::<AppState>() {
                            let status = st.desktop_vision.stop();
                            let _ = ws_app.emit("desktop-capture-status-changed", &status);
                        }
                    }
                });
            }

            // 3. System Tray menu derived 100% from Canonical Application State
            let init_ov = if initial_settings.game_mode_manual { "gaming" } else { initial_settings.adaptive_mode_override.as_str() };
            let open_settings_item = MenuItem::with_id(app, "open_settings", "Settings...", true, None::<&str>)?;
            let open_activity_item = MenuItem::with_id(app, "open_activity", "Activity & Journal...", true, None::<&str>)?;
            let open_workspace_item = MenuItem::with_id(app, "open_workspace", "Live Desktop Preview...", true, None::<&str>)?;
            let sep1 = PredefinedMenuItem::separator(app)?;
            let toggle_island = CheckMenuItem::with_id(app, "toggle_island", "Show Notch", true, true, None::<&str>)?;
            let toggle_lock_notch = CheckMenuItem::with_id(
                app,
                "toggle_lock_notch",
                "Lock Interaction (Click-Through)",
                true,
                initial_settings.notch_locked,
                None::<&str>,
            )?;
            let sep2 = PredefinedMenuItem::separator(app)?;
            let mode_auto = CheckMenuItem::with_id(app, "mode_auto", "Mode: Auto", true, init_ov == "auto", None::<&str>)?;
            let mode_focus = CheckMenuItem::with_id(app, "mode_focus", "Mode: Focus", true, init_ov == "focus", None::<&str>)?;
            let mode_game = CheckMenuItem::with_id(app, "mode_game", "Mode: Game (Ctrl+Alt+G)", true, init_ov == "gaming", None::<&str>)?;
            let mode_media = CheckMenuItem::with_id(app, "mode_media", "Mode: Media", true, init_ov == "media", None::<&str>)?;
            let sep3 = PredefinedMenuItem::separator(app)?;
            let activity_pause = CheckMenuItem::with_id(app, "activity_pause", "Pause Activity Tracking", true, initial_settings.activity_paused, None::<&str>)?;
            let activity_private = CheckMenuItem::with_id(app, "activity_private", "Private Session", true, initial_settings.activity_private_mode, None::<&str>)?;
            let toggle_voice_mic = CheckMenuItem::with_id(
                app,
                "toggle_voice_mic",
                "Voice & Microphone",
                true,
                initial_settings.permissions.microphone,
                None::<&str>,
            )?;
            let toggle_wake_word = CheckMenuItem::with_id(
                app,
                "toggle_wake_word",
                "Wake Word (\"Hey Friday\")",
                true,
                initial_settings.wake_word_enabled,
                None::<&str>,
            )?;
            let sep4 = PredefinedMenuItem::separator(app)?;
            let return_mascot = MenuItem::with_id(app, "return_mascot", "Return Friday to Notch", true, None::<&str>)?;
            let quit_item = MenuItem::with_id(app, "quit", "Exit Friday Desktop", true, None::<&str>)?;
            let menu = Menu::with_items(
                app,
                &[
                    &open_settings_item,
                    &open_activity_item,
                    &open_workspace_item,
                    &sep1,
                    &toggle_island,
                    &toggle_lock_notch,
                    &sep2,
                    &mode_auto,
                    &mode_focus,
                    &mode_game,
                    &mode_media,
                    &sep3,
                    &activity_pause,
                    &activity_private,
                    &toggle_voice_mic,
                    &toggle_wake_word,
                    &sep4,
                    &return_mascot,
                    &quit_item,
                ],
            )?;

            let mut tray_builder = TrayIconBuilder::new()
                .menu(&menu)
                .tooltip("Friday Desktop — Companion")
                .on_menu_event(move |app, event| match event.id.as_ref() {
                    "open_settings" => {
                        let _ = open_settings_window(app.clone(), None);
                    }
                    "open_activity" => {
                        let _ = open_settings_window(app.clone(), Some("activity".to_string()));
                    }
                    "open_workspace" => {
                        if let Some(st) = app.try_state::<AppState>() {
                            let status = st.desktop_vision.configure(true, "observe", "monitor", "primary", None);
                            let _ = app.emit("desktop-capture-status-changed", &status);
                        }
                        if let Some(w) = app.get_webview_window("desktop_workspace") {
                            let _ = w.unminimize();
                            let _ = w.center();
                            let _ = w.show();
                            let _ = w.set_focus();
                        }
                    }
                    "toggle_island" => {
                        let _ = commit_canonical_state(app, |_cfg, user_hidden, _pinned| {
                            *user_hidden = !*user_hidden;
                        });
                    }
                    "toggle_lock_notch" => {
                        let _ = commit_canonical_state(app, |cfg, _hidden, pinned| {
                            cfg.notch_locked = !cfg.notch_locked;
                            if cfg.notch_locked {
                                *pinned = false;
                            }
                        });
                    }
                    "mode_auto" => {
                        let _ = commit_canonical_state(app, |cfg, _hidden, _pinned| {
                            cfg.adaptive_mode_override = "auto".to_string();
                            cfg.game_mode_manual = false;
                            cfg.adaptive_override_expires_sec = 0;
                        });
                    }
                    "mode_focus" => {
                        let _ = commit_canonical_state(app, |cfg, _hidden, _pinned| {
                            cfg.adaptive_mode_override = "focus".to_string();
                            cfg.game_mode_manual = false;
                            cfg.adaptive_override_expires_sec = 0;
                        });
                    }
                    "mode_game" | "toggle_game_mode" => {
                        let _ = commit_canonical_state(app, |cfg, _hidden, _pinned| {
                            let next = !cfg.game_mode_manual;
                            cfg.game_mode_manual = next;
                            cfg.adaptive_mode_override = if next { "gaming" } else { "auto" }.to_string();
                            cfg.adaptive_override_expires_sec = 0;
                        });
                    }
                    "mode_media" => {
                        let _ = commit_canonical_state(app, |cfg, _hidden, _pinned| {
                            cfg.adaptive_mode_override = "media".to_string();
                            cfg.game_mode_manual = false;
                            cfg.adaptive_override_expires_sec = 0;
                        });
                    }
                    "activity_pause" => {
                        let _ = commit_canonical_state(app, |cfg, _hidden, _pinned| {
                            cfg.activity_paused = !cfg.activity_paused;
                        });
                    }
                    "activity_private" => {
                        let _ = commit_canonical_state(app, |cfg, _hidden, _pinned| {
                            cfg.activity_private_mode = !cfg.activity_private_mode;
                        });
                    }
                    "toggle_voice_mic" => {
                        let _ = commit_canonical_state(app, |cfg, _hidden, _pinned| {
                            cfg.permissions.microphone = !cfg.permissions.microphone;
                            if !cfg.permissions.microphone {
                                cfg.wake_word_enabled = false;
                            }
                        });
                    }
                    "toggle_wake_word" => {
                        let _ = commit_canonical_state(app, |cfg, _hidden, _pinned| {
                            cfg.wake_word_enabled = !cfg.wake_word_enabled;
                            if cfg.wake_word_enabled {
                                cfg.permissions.microphone = true;
                            }
                        });
                    }
                    "return_mascot" => {
                        if let Some(m) = app.get_webview_window("mascot") {
                            let _ = m.hide();
                        }
                        if let Ok(snap) = commit_canonical_state(app, |cfg, _hidden, _pinned| {
                            cfg.mascot_detached = false;
                        }) {
                            let _ = app.emit("mascot-state-changed", &snap.settings);
                        }
                    }
                    "quit" => {
                        if let Some(st) = app.try_state::<AppState>() {
                            st.activity.flush_now();
                            st.workspace_monitor.flush_now();
                        }
                        app.exit(0);
                    }
                    _ => {}
                });
            if let Some(icon) = app.default_window_icon().cloned() {
                tray_builder = tray_builder.icon(icon);
            }
            if let Ok(tray) = tray_builder.build(app) {
                if let Some(st) = app.try_state::<AppState>() {
                    *st.tray_handles.lock().unwrap() = Some(TrayMenuHandles {
                        tray,
                        show_island: toggle_island,
                        lock_notch: toggle_lock_notch,
                        mode_auto,
                        mode_focus,
                        mode_game,
                        mode_media,
                        activity_pause,
                        activity_private,
                        voice_mic: toggle_voice_mic,
                        wake_word: toggle_wake_word,
                    });
                    let snap = build_canonical_snapshot(&st);
                    sync_tray_menu_from_snapshot(&st, &snap);
                }
            }

            // 4. Centralized Window Layering, Game Mode & Multi-Monitor Recovery Loop (750ms)
            let handle = app.handle().clone();
            tauri::async_runtime::spawn(async move {
                let mut last_visible = true;
                let mut last_mon_sig: (usize, i32, i32, i32, i32) = (usize::MAX, 0, 0, 0, 0);
                let mut tick: u64 = 0;
                let mut interval = tokio::time::interval(std::time::Duration::from_millis(750));
                loop {
                    interval.tick().await;
                    tick = tick.wrapping_add(1);
                    let (cfg, pinned, user_hidden) = match handle.try_state::<AppState>() {
                        Some(st) => (
                            st.settings.lock().unwrap().clone(),
                            *st.pinned_open.lock().unwrap(),
                            st.overlay.is_user_hidden(),
                        ),
                        None => continue,
                    };

                    // Persist & broadcast expired manual overrides cleanly across Notch, Tray, and Settings
                    let now_sec = current_epoch_sec();
                    if cfg.adaptive_mode_override != "auto"
                        && cfg.adaptive_override_expires_sec > 0
                        && now_sec >= cfg.adaptive_override_expires_sec
                    {
                        let _ = commit_canonical_state(&handle, |c, _hidden, _pinned| {
                            c.adaptive_mode_override = "auto".to_string();
                            c.adaptive_override_expires_sec = 0;
                            c.game_mode_manual = false;
                        });
                        continue;
                    }

                    let act_snap = inspect_foreground_activity();
                    let env = &act_snap.env;
                    let (policy, changed) = match handle.try_state::<AppState>() {
                        Some(st) => {
                            let resolved_name = if env.is_friday_self {
                                None
                            } else {
                                st.activity.resolve_display_name(
                                    &env.exe_name,
                                    &act_snap.exe_path,
                                    &env.window_title,
                                    &cfg.activity_custom_rules,
                                )
                            };
                            let res = st.overlay.evaluate_and_update_with_name(
                                env,
                                &cfg,
                                pinned,
                                resolved_name.as_deref(),
                            );
                            st.activity.tick(&act_snap, &cfg, &res.0.active_mode);
                            res
                        }
                        None => continue,
                    };

                    // Optional opt-in background sync every ~60s (local-only when activity_sync_enabled is false!)
                    if cfg.activity_sync_enabled && tick % 80 == 0 {
                        let sync_h = handle.clone();
                        tauri::async_runtime::spawn(async move {
                            if let Some(st) = sync_h.try_state::<AppState>() {
                                let _ = run_activity_sync(&st).await;
                            }
                        });
                    }

                    if let Some(w) = handle.get_webview_window("island") {
                        let target_vis = policy.island_visible && !user_hidden;
                        if target_vis != last_visible {
                            if target_vis {
                                let _ = w.show();
                                ensure_topmost_no_activate(&w);
                            } else {
                                let _ = w.hide();
                            }
                            last_visible = target_vis;
                        } else if target_vis && (policy.game_mode_active || tick % 20 == 0) {
                            // Maintain non-activating topmost Z-order (every 750ms over borderless games, every 15s idle)
                            ensure_topmost_no_activate(&w);
                        }

                        if policy.click_through_locked {
                            let _ = w.set_ignore_cursor_events(true);
                        }

                        // Update GPU Resource Coordinator + Sustained System Resource Watchdog (adaptive: 3s gaming / 6s idle)
                        let sample_due = if policy.game_mode_active {
                            tick % 4 == 2
                        } else {
                            tick % 8 == 2
                        };
                        if sample_due {
                            if let Some(st) = handle.try_state::<AppState>() {
                                let metrics = st.device_monitor.sample_adaptive(policy.game_mode_active, false);
                                st.gaming_sessions.tick(
                                    policy.game_mode_active,
                                    &policy.foreground_exe,
                                    &policy.app_display_name,
                                    &metrics,
                                    cfg.gaming_sample_interval_sec,
                                );
                                let gpu_st = st.gpu_manager.update(&metrics, &policy, &cfg, false);
                                if gpu_st.should_unload_gpu_vram {
                                    let stt_h = handle.clone();
                                    let why = gpu_st.pressure_state.clone();
                                    tauri::async_runtime::spawn(async move {
                                        if let Some(s) = stt_h.try_state::<AppState>() {
                                            let _ = s.local_stt.unload_gpu(&why).await;
                                        }
                                    });
                                }
                                // Evaluate sustained resource thresholds every ~18s (zero spike spam)
                                if tick % 24 == 2 {
                                    let (friday_ram_mb, storage_kb) = sample_friday_footprint();
                                    let sys_evs = st.network_health.evaluate_resource_alerts(
                                        &metrics,
                                        friday_ram_mb,
                                        storage_kb,
                                    );
                                    for ev in sys_evs {
                                        let _ = handle.emit("system-health-event", &ev);
                                    }
                                }
                            }
                        }

                        // Multi-monitor & DPI recovery every ~6s (prevents stranded Notch after display switch/disconnect)
                        if tick % 8 == 1 {
                            let (mx, my, mw, scale) = get_monitor_top_metrics(&w, cfg.monitor_index);
                            let sig = (cfg.monitor_index, mx, my, mw, (scale * 100.0).round() as i32);
                            if sig != last_mon_sig {
                                last_mon_sig = sig;
                                let _ = position_island_top_center(
                                    &w,
                                    cfg.monitor_index,
                                    ISLAND_CANVAS_W,
                                    ISLAND_CANVAS_H,
                                );
                                if target_vis {
                                    ensure_topmost_no_activate(&w);
                                }
                            }
                        }
                    }

                    if changed {
                        if let Some(st) = handle.try_state::<AppState>() {
                            let rev = st.revision.fetch_add(1, Ordering::SeqCst) + 1;
                            let snap = CanonicalDesktopSnapshot {
                                revision: rev,
                                settings: cfg.clone(),
                                overlay: policy.clone(),
                                user_hidden,
                                pinned_open: pinned,
                            };
                            sync_tray_menu_from_snapshot(&st, &snap);
                            let _ = handle.emit("canonical-state-changed", &snap);
                        }
                        let _ = handle.emit("overlay-state-changed", &policy);
                    }
                }
            });

            // 4b. Event-driven multi-monitor & window-lifecycle watcher (WinEventHook + WM_DISPLAYCHANGE)
            let ws_handle = app.handle().clone();
            std::thread::Builder::new()
                .name("friday-workspace-events".to_string())
                .spawn(move || {
                    let rx = spawn_workspace_event_listener();
                    // Take an initial baseline snapshot right away (isInitialSnapshot=true seeds running apps silently!)
                    if let Some(st) = ws_handle.try_state::<AppState>() {
                        let mappings = st.activity.list_mappings();
                        let rules = st.settings.lock().unwrap().activity_custom_rules.clone();
                        let (snap, evs) = st.workspace_monitor.snapshot_now(
                            &mappings,
                            &rules,
                            WorkspaceTrigger::PollRecovery,
                        );
                        let _ = ws_handle.emit("workspace-snapshot-changed", &snap);
                        if !evs.is_empty() {
                            let _ = ws_handle.emit("workspace-lifecycle-events", &evs);
                        }
                    }
                    loop {
                        let trig = match rx.recv_timeout(std::time::Duration::from_secs(15)) {
                            Ok(t) => t,
                            Err(std::sync::mpsc::RecvTimeoutError::Timeout) => {
                                WorkspaceTrigger::PollRecovery
                            }
                            Err(std::sync::mpsc::RecvTimeoutError::Disconnected) => break,
                        };
                        let mut highest = trig;
                        let mut saw_display_change = matches!(highest, WorkspaceTrigger::DisplayChange);
                        let debounce_ms = match highest {
                            WorkspaceTrigger::DisplayChange => 0,
                            WorkspaceTrigger::LocationChange => 300,
                            WorkspaceTrigger::PollRecovery => 0,
                            _ => 80,
                        };
                        if debounce_ms > 0 {
                            let deadline =
                                Instant::now() + std::time::Duration::from_millis(debounce_ms);
                            while let Some(rem) = deadline.checked_duration_since(Instant::now()) {
                                match rx.recv_timeout(rem) {
                                    Ok(next) => {
                                        if matches!(next, WorkspaceTrigger::DisplayChange) {
                                            saw_display_change = true;
                                            highest = next;
                                            break;
                                        }
                                        if !matches!(next, WorkspaceTrigger::LocationChange) {
                                            highest = next;
                                        }
                                    }
                                    Err(_) => break,
                                }
                            }
                        }
                        if saw_display_change {
                            if let (Some(st), Some(w)) = (
                                ws_handle.try_state::<AppState>(),
                                ws_handle.get_webview_window("island"),
                            ) {
                                let mon_idx = st.settings.lock().unwrap().monitor_index;
                                let _ = position_island_top_center(
                                    &w,
                                    mon_idx,
                                    ISLAND_CANVAS_W,
                                    ISLAND_CANVAS_H,
                                );
                                if st.overlay.get_state().island_visible
                                    && !st.overlay.is_user_hidden()
                                {
                                    ensure_topmost_no_activate(&w);
                                }
                            }
                        }
                        if let Some(st) = ws_handle.try_state::<AppState>() {
                            let mappings = st.activity.list_mappings();
                            let rules = st.settings.lock().unwrap().activity_custom_rules.clone();
                            let (snap, evs) =
                                st.workspace_monitor.snapshot_now(&mappings, &rules, highest);
                            let _ = ws_handle.emit("workspace-snapshot-changed", &snap);
                            if !evs.is_empty() {
                                let _ = ws_handle.emit("workspace-lifecycle-events", &evs);
                            }
                        }
                    }
                })
                .ok();

            // 5. Lightweight native Windows clipboard history watcher (1.5s interval)
            let cb_handle = app.handle().clone();
            tauri::async_runtime::spawn(async move {
                let mut interval = tokio::time::interval(std::time::Duration::from_millis(1500));
                loop {
                    interval.tick().await;
                    let (enabled, policy, fg_exe) = match cb_handle.try_state::<AppState>() {
                        Some(st) => {
                            let cfg = st.settings.lock().unwrap();
                            let fg = st.overlay.get_state().foreground_exe;
                            let enabled = cfg.clipboard_history_enabled;
                            let policy = ClipboardPolicy {
                                private_mode: cfg.clipboard_private_mode,
                                max_items: cfg.clipboard_max_items,
                                remember_restart: cfg.clipboard_remember_restart,
                                retention_days: cfg.clipboard_retention_days,
                                skip_sensitive: cfg.clipboard_skip_sensitive,
                                excluded_apps: cfg.clipboard_excluded_apps.clone(),
                                foreground_exe: fg.clone(),
                            };
                            (enabled, policy, fg)
                        }
                        None => continue,
                    };
                    let _ = fg_exe;
                    if !enabled {
                        continue;
                    }
                    if let Some(st) = cb_handle.try_state::<AppState>() {
                        let updated = std::panic::catch_unwind(std::panic::AssertUnwindSafe(|| {
                            st.clipboard.poll_once(&policy)
                        }))
                        .ok()
                        .flatten();
                        if let Some(list) = updated {
                            let _ = cb_handle.emit("clipboard-updated", &list);
                        }
                    }
                }
            });

            // 6. Adaptive native Win32 cursor hit-tester (60Hz near top 140px / ~16Hz when cursor is far away -> ~73% fewer idle wakeups!)
            let hit_handle = app.handle().clone();
            tauri::async_runtime::spawn(async move {
                let mut was_inside = false;
                let mut tick_count: u64 = 0;
                let mut cached_mon = (0i32, 0i32, 1920i32, 1.0f64);
                let mut cached_mon_idx: usize = usize::MAX;
                let mut next_sleep_ms: u64 = 60;
                loop {
                    tokio::time::sleep(std::time::Duration::from_millis(next_sleep_ms)).await;
                    tick_count = tick_count.wrapping_add(1);
                    let Some(island) = hit_handle.get_webview_window("island") else {
                        next_sleep_ms = 250;
                        continue;
                    };
                    let (mon_idx, (hit_w, hit_h), top_off, click_through_locked) = match hit_handle.try_state::<AppState>() {
                        Some(st) => (
                            st.settings.lock().unwrap().monitor_index,
                            *st.active_island_hitbox.lock().unwrap(),
                            *st.active_island_top_offset.lock().unwrap(),
                            st.overlay.get_state().click_through_locked,
                        ),
                        None => {
                            next_sleep_ms = 250;
                            continue;
                        }
                    };
                    // In Game Mode (click_through_locked), NEVER capture mouse or trigger hover expansion!
                    if click_through_locked {
                        if was_inside {
                            was_inside = false;
                            let _ = island.set_ignore_cursor_events(true);
                            let _ = hit_handle.emit("island-cursor-zone", false);
                        }
                        next_sleep_ms = 120;
                        continue;
                    }
                    // Refresh monitor metrics on monitor switch or every ~5s
                    if cached_mon_idx != mon_idx || tick_count % 120 == 1 {
                        cached_mon = get_monitor_top_metrics(&island, mon_idx);
                        cached_mon_idx = mon_idx;
                    }
                    let (mon_x, mon_y, mon_w, scale) = cached_mon;
                    let (left, top, right, bottom) = compute_island_hitbox_rect(
                        mon_x, mon_y, mon_w, scale, hit_w, hit_h, top_off,
                    );

                    let pt = get_cursor_position();
                    let inside = pt.x >= left && pt.x <= right && pt.y >= top && pt.y <= bottom;
                    let near_top = inside || was_inside || (pt.y >= top - 40 && pt.y <= bottom + 140);
                    next_sleep_ms = if near_top { 16 } else { 60 };

                    if inside != was_inside {
                        was_inside = inside;
                        let _ = island.set_ignore_cursor_events(!inside);
                        let _ = hit_handle.emit("island-cursor-zone", inside);
                    }
                }
            });

            // 7. Lightweight real HUD & Context watcher (Caps Lock + CoreAudio Volume + AC/Battery + Active App)
            quick_controls::warm_cache_async();

            // 7b. Phase 3: Persistent authenticated SSE command listener for fast Web -> Desktop execution
            let cmd_handle = app.handle().clone();
            tauri::async_runtime::spawn(async move {
                let mut backoff_sec: u64 = 2;
                loop {
                    let (base, token) = match cmd_handle.try_state::<AppState>() {
                        Some(st) => {
                            let cfg = st.settings.lock().unwrap();
                            (cfg.aoi_base_url.clone(), cfg.aoi_bearer_token.clone())
                        }
                        None => {
                            tokio::time::sleep(std::time::Duration::from_secs(3)).await;
                            continue;
                        }
                    };
                    if base.trim().is_empty() {
                        tokio::time::sleep(std::time::Duration::from_secs(10)).await;
                        continue;
                    }
                    let h = cmd_handle.clone();
                    let res = run_desktop_command_stream(base, token, move |action, params| {
                        let Some(st) = h.try_state::<AppState>() else {
                            return serde_json::json!({ "ok": false, "status": "unavailable" });
                        };
                        match action.as_str() {
                            "launch_app" => {
                                let q = params.get("query").and_then(|v| v.as_str()).unwrap_or("");
                                let folder = params.get("folderArg").and_then(|v| v.as_str());
                                let out = st.local_actions.launch_app(q, folder);
                                serde_json::to_value(out).unwrap_or_else(|_| serde_json::json!({ "ok": false }))
                            }
                            "list_apps" => {
                                let q = params.get("query").and_then(|v| v.as_str());
                                let apps = st.local_actions.list_apps(q);
                                serde_json::json!({ "ok": true, "status": "ok", "count": apps.len(), "apps": apps.into_iter().take(25).collect::<Vec<_>>() })
                            }
                            "list_windows" => {
                                let wins = st.local_actions.list_running_windows();
                                serde_json::json!({ "ok": true, "status": "ok", "windows": wins })
                            }
                            "close_app" => {
                                let q = params.get("query").and_then(|v| v.as_str()).unwrap_or("");
                                let out = st.local_actions.close_app(q);
                                serde_json::to_value(out).unwrap_or_else(|_| serde_json::json!({ "ok": false }))
                            }
                            "media_control" => {
                                let allowed = st.settings.lock().unwrap().permissions.media_sessions;
                                if !allowed {
                                    return serde_json::json!({ "ok": false, "status": "permission_denied", "message": "Media permission is disabled in Friday Desktop Settings." });
                                }
                                let verb = params
                                    .get("mediaAction")
                                    .or_else(|| params.get("media_action"))
                                    .and_then(|v| v.as_str())
                                    .unwrap_or("play_pause");
                                match control_native_media(verb, None) {
                                    Ok(ok) => serde_json::json!({ "ok": ok, "status": "executed", "message": format!("Media command '{verb}' executed.") }),
                                    Err(e) => serde_json::json!({ "ok": false, "status": "failed", "message": e }),
                                }
                            }
                            _ => serde_json::json!({ "ok": false, "status": "rejected", "message": "Action not allowlisted on Friday Desktop." }),
                        }
                    })
                    .await;
                    if res.is_ok() {
                        backoff_sec = 2;
                    } else {
                        backoff_sec = (backoff_sec * 2).min(15);
                    }
                    tokio::time::sleep(std::time::Duration::from_secs(backoff_sec)).await;
                }
            });

            // 7c. Phase B: Persistent authenticated SSE stream for real-time canonical reminder sync
            let rem_handle = app.handle().clone();
            tauri::async_runtime::spawn(async move {
                let mut backoff_sec: u64 = 2;
                let mut last_seq: u64 = 0;
                loop {
                    let (base, token) = match rem_handle.try_state::<AppState>() {
                        Some(st) => {
                            let cfg = st.settings.lock().unwrap();
                            (cfg.aoi_base_url.clone(), cfg.aoi_bearer_token.clone())
                        }
                        None => {
                            tokio::time::sleep(std::time::Duration::from_secs(3)).await;
                            continue;
                        }
                    };
                    if base.trim().is_empty() {
                        tokio::time::sleep(std::time::Duration::from_secs(10)).await;
                        continue;
                    }
                    let started = Instant::now();
                    let res = run_reminder_sync_stream(rem_handle.clone(), base, token, &mut last_seq).await;
                    match res {
                        Ok(()) => {
                            // If stream closed immediately (e.g. empty 200 or proxy restart), still back off
                            if started.elapsed() >= std::time::Duration::from_secs(10) {
                                backoff_sec = 2;
                            } else {
                                backoff_sec = (backoff_sec * 2).min(30);
                            }
                        }
                        Err(err) if err.contains("HTTP_401_UNAUTHORIZED") => {
                            backoff_sec = 60;
                        }
                        Err(_) => {
                            backoff_sec = (backoff_sec * 2).min(30);
                        }
                    }
                    tokio::time::sleep(std::time::Duration::from_secs(backoff_sec)).await;
                }
            });

            // 7c-2. Friday 3.0: Persistent SSE stream for real-time Desktop <-> Web Conversation Coordinator sync
            let conv_handle = app.handle().clone();
            tauri::async_runtime::spawn(async move {
                let mut backoff_sec: u64 = 2;
                let mut last_seq: u64 = 0;
                loop {
                    let (base, token) = match conv_handle.try_state::<AppState>() {
                        Some(st) => {
                            let cfg = st.settings.lock().unwrap();
                            (cfg.aoi_base_url.clone(), cfg.aoi_bearer_token.clone())
                        }
                        None => {
                            tokio::time::sleep(std::time::Duration::from_secs(3)).await;
                            continue;
                        }
                    };
                    if base.trim().is_empty() {
                        tokio::time::sleep(std::time::Duration::from_secs(10)).await;
                        continue;
                    }
                    let started = Instant::now();
                    let res =
                        run_conversation_sync_stream(conv_handle.clone(), base, token, &mut last_seq).await;
                    match res {
                        Ok(()) => {
                            backoff_sec = if started.elapsed() >= std::time::Duration::from_secs(10) {
                                2
                            } else {
                                (backoff_sec * 2).min(30)
                            };
                        }
                        Err(err) if err.contains("HTTP_401_UNAUTHORIZED") => {
                            backoff_sec = 60;
                        }
                        Err(_) => {
                            backoff_sec = (backoff_sec * 2).min(30);
                        }
                    }
                    tokio::time::sleep(std::time::Duration::from_secs(backoff_sec)).await;
                }
            });

            // 7d. Adaptive native Windows Network Health Intelligence loop (zero ping.exe subprocesses!)
            let net_handle = app.handle().clone();
            tauri::async_runtime::spawn(async move {
                // Brief startup settle so UI renders first without competing I/O
                tokio::time::sleep(std::time::Duration::from_secs(2)).await;
                let mut cycle: u64 = 0;
                let mut last_dns_at = Instant::now() - std::time::Duration::from_secs(60);
                let mut last_https_at = Instant::now() - std::time::Duration::from_secs(60);
                loop {
                    let Some(st) = net_handle.try_state::<AppState>() else {
                        tokio::time::sleep(std::time::Duration::from_secs(5)).await;
                        continue;
                    };
                    let rec_sec = st.network_health.recommended_interval_sec();
                    let degraded = rec_sec <= 5;
                    let run_public = cycle == 0 || degraded || (cycle % 2 == 0);
                    let run_dns = cycle == 0 || last_dns_at.elapsed() >= std::time::Duration::from_secs(if degraded { 20 } else { 45 });
                    let run_https = cycle == 0 || last_https_at.elapsed() >= std::time::Duration::from_secs(if degraded { 20 } else { 45 });
                    if run_dns {
                        last_dns_at = Instant::now();
                    }
                    if run_https {
                        last_https_at = Instant::now();
                    }
                    let events = st.network_health.run_probe_cycle(run_public, run_dns, run_https).await;
                    let snap = st.network_health.snapshot();
                    let _ = net_handle.emit("network-health-changed", &snap);
                    for ev in events {
                        let _ = net_handle.emit("system-health-event", &ev);
                    }
                    cycle = cycle.wrapping_add(1);
                    let sleep_s = st.network_health.recommended_interval_sec();
                    tokio::time::sleep(std::time::Duration::from_secs(sleep_s)).await;
                }
            });

            let hud_handle = app.handle().clone();
            tauri::async_runtime::spawn(async move {
                let mut prev_caps = is_caps_lock_on();
                let mut prev_vol = get_master_volume();
                let mut prev_power = get_power_hud_state();
                let mut prev_win_title = String::new();
                let mut low_batt_notified = false;
                let mut tick: u64 = 0;
                let mut interval = tokio::time::interval(std::time::Duration::from_millis(350));
                loop {
                    interval.tick().await;
                    tick = tick.wrapping_add(1);
                    let (hud_caps, hud_batt, hud_vol, active_ctx) = match hud_handle.try_state::<AppState>() {
                        Some(st) => {
                            let cfg = st.settings.lock().unwrap();
                            (
                                cfg.hud_caps_lock,
                                cfg.hud_battery,
                                cfg.hud_volume,
                                cfg.permissions.active_window_metadata,
                            )
                        }
                        None => continue,
                    };
                    let now_caps = is_caps_lock_on();
                    if now_caps != prev_caps {
                        prev_caps = now_caps;
                        if hud_caps {
                            let msg = if now_caps { "Caps Lock ON" } else { "Caps Lock OFF" };
                            let _ = hud_handle.emit("hud-popup", msg);
                        }
                    }
                    // Real Windows CoreAudio master volume watcher (250ms)
                    if hud_vol {
                        let now_vol = std::panic::catch_unwind(get_master_volume).ok().flatten();
                        if now_vol != prev_vol {
                            if let Some((level, muted)) = now_vol {
                                if prev_vol.is_some() {
                                    let _ = hud_handle.emit(
                                        "hud-volume",
                                        serde_json::json!({ "level": level, "muted": muted }),
                                    );
                                }
                            }
                            prev_vol = now_vol;
                        }
                    }
                    // Poll AC/Battery & opt-in Active Window Context every 3s (12 * 250ms)
                    if tick % 12 == 0 {
                        let now_power = get_power_hud_state();
                        if let (Some((prev_ac, _)), Some((now_ac, now_pct))) = (prev_power, now_power) {
                            if now_ac != prev_ac && hud_batt {
                                let msg = if now_ac {
                                    match now_pct {
                                        Some(p) => format!("AC Power Connected ({}%)", p),
                                        None => "AC Power Connected".to_string(),
                                    }
                                } else {
                                    match now_pct {
                                        Some(p) => format!("On Battery ({}%)", p),
                                        None => "Switched to Battery".to_string(),
                                    }
                                };
                                let _ = hud_handle.emit("hud-popup", msg);
                            }
                            if let Some(p) = now_pct {
                                if !now_ac && p <= 20 && !low_batt_notified && hud_batt {
                                    low_batt_notified = true;
                                    let _ = hud_handle.emit("hud-popup", format!("Low Battery ({}%)", p));
                                } else if p > 25 || now_ac {
                                    low_batt_notified = false;
                                }
                            }
                        }
                        prev_power = now_power;

                        if active_ctx {
                            if let Some(title) = get_foreground_window_title() {
                                if title != prev_win_title {
                                    prev_win_title = title.clone();
                                    let low = title.to_lowercase();
                                    let category = if low.contains("visual studio")
                                        || low.contains("code")
                                        || low.contains("powershell")
                                        || low.contains("terminal")
                                        || low.contains("cursor")
                                        || low.contains("antigravity")
                                    {
                                        "coding"
                                    } else if low.contains("spotify")
                                        || low.contains("youtube")
                                        || low.contains("music")
                                        || low.contains("vlc")
                                    {
                                        "media"
                                    } else if low.contains("blender")
                                        || low.contains("figma")
                                        || low.contains("photoshop")
                                    {
                                        "design"
                                    } else if low.contains("discord")
                                        || low.contains("whatsapp")
                                        || low.contains("telegram")
                                        || low.contains("slack")
                                    {
                                        "chat"
                                    } else if low.contains("chrome")
                                        || low.contains("edge")
                                        || low.contains("firefox")
                                    {
                                        "browser"
                                    } else {
                                        "general"
                                    };
                                    let _ = hud_handle.emit(
                                        "active-window-context",
                                        serde_json::json!({ "title": title, "category": category }),
                                    );
                                }
                            }
                        }
                    }
                }
            });

            // 8. Global Hotkeys: Alt+Space (Summon), Alt+V (Voice Push-to-Talk), Ctrl+Alt+G (Game Mode)
            let hk_handle = app.handle().clone();
            let _hk_unused = ();
            spawn_global_hotkey_listener(move |action| {
                let enabled = hk_handle
                    .try_state::<AppState>()
                    .map(|st| st.settings.lock().unwrap().global_hotkey_enabled)
                    .unwrap_or(true);
                if !enabled {
                    return;
                }
                match action {
                    GlobalHotkeyAction::QuickLaunch => {
                        if let Some(st) = hk_handle.try_state::<AppState>() {
                            st.overlay.set_explicitly_summoned(true);
                        }
                        if let Some(island) = hk_handle.get_webview_window("island") {
                            set_window_no_activate(&island, false);
                            let _ = island.show();
                            ensure_topmost_no_activate(&island);
                            let _ = island.set_ignore_cursor_events(false);
                            let _ = island.set_focus();
                        }
                        let _ = hk_handle.emit("island-quick-launch", true);
                    }
                    GlobalHotkeyAction::VoicePushTalk => {
                        // Voice-first during gameplay: NEVER steal game focus or expand full Notch!
                        if let Some(st) = hk_handle.try_state::<AppState>() {
                            st.overlay.set_transient_activity(true);
                        }
                        if let Some(island) = hk_handle.get_webview_window("island") {
                            let _ = island.show();
                            ensure_topmost_no_activate(&island);
                        }
                        let _ = hk_handle.emit("island-voice-ptt", true);
                    }
                    GlobalHotkeyAction::ToggleGameMode => {
                        let _ = commit_canonical_state(&hk_handle, |cfg, _hidden, _pinned| {
                            let next = !cfg.game_mode_manual;
                            cfg.game_mode_manual = next;
                            cfg.adaptive_mode_override = if next { "gaming" } else { "auto" }.to_string();
                            cfg.adaptive_override_expires_sec = 0;
                        });
                    }
                    GlobalHotkeyAction::QuickCapture => {
                        let capture_enabled = hk_handle
                            .try_state::<AppState>()
                            .map(|st| st.settings.lock().unwrap().quick_capture_hotkey_enabled)
                            .unwrap_or(true);
                        if !capture_enabled {
                            return;
                        }
                        if let Some(st) = hk_handle.try_state::<AppState>() {
                            st.overlay.set_explicitly_summoned(true);
                        }
                        if let Some(island) = hk_handle.get_webview_window("island") {
                            set_window_no_activate(&island, false);
                            let _ = island.show();
                            ensure_topmost_no_activate(&island);
                            let _ = island.set_ignore_cursor_events(false);
                            let _ = island.set_focus();
                        }
                        let _ = hk_handle.emit("island-quick-capture", true);
                    }
                }
            });

            // 9. Sync Windows auto-start registry key (release builds only).
            // GPU-independent policy: DO NOT auto-spawn local RTX 2060 STT in cloud_first mode!
            if initial_settings.start_with_windows {
                apply_start_with_windows(true);
            }
            // 9a. Native Windows Power / Display / Session-Lock / CoreAudio IMMNotificationClient watcher
            {
                let pwr_handle = app.handle().clone();
                std::thread::Builder::new()
                    .name("friday-win-audio-power-bridge".to_string())
                    .spawn(move || {
                        let rx = crate::win_native::spawn_windows_audio_power_watcher();
                        while let Ok(ev) = rx.recv() {
                            let h = pwr_handle.clone();
                            tauri::async_runtime::spawn(async move {
                                if let Some(st) = h.try_state::<AppState>() {
                                    let _ = st
                                        .voice_daemon
                                        .post_json(
                                            "/control/system-event",
                                            serde_json::json!({
                                                "event_type": ev.event_type,
                                                "device_id": ev.device_id,
                                                "device_name": ev.device_name,
                                                "role": ev.role,
                                                "state": ev.state,
                                            }),
                                        )
                                        .await;
                                }
                            });
                        }
                    })
                    .ok();
            }

            // Background Always-Available Wake-Word Supervisor (runs independently of Notch visibility/focus):
            // - Sole owner of daemon startup, version upgrades, persistent SSE subscription, config push,
            //   and centralized privacy/mute policy (UI surfaces only subscribe!).
            {
                let sup_handle = app.handle().clone();
                tauri::async_runtime::spawn(async move {
                    let mut last_cfg_fp = String::new();
                    let mut last_pause: Option<(bool, String)> = None;
                    let mut last_mute: Option<bool> = None;
                    let mut consecutive_failures: u32 = 0;
                    let mut restart_backoff_s: u64 = 2;
                    let mut next_restart_allowed = tokio::time::Instant::now();
                    let mut first_cycle = true;

                    loop {
                        let (cfg, overlay) = match sup_handle.try_state::<AppState>() {
                            Some(st) => (
                                st.settings.lock().unwrap().clone(),
                                st.overlay.get_state(),
                            ),
                            None => break,
                        };
                        let game_active =
                            overlay.game_mode_active || overlay.active_mode == "gaming";
                        let probe_needed = cfg.voice_enabled
                            && cfg.permissions.microphone
                            && (cfg.wake_word_enabled
                                || cfg.voice_miniskydive_enabled
                                || cfg.voice_streaming_enabled);
                        let privacy_sig = if probe_needed {
                            probe_windows_active_mic_sessions(game_active)
                        } else {
                            VoicePrivacySignal::default()
                        };
                        let policy =
                            resolve_wake_policy(&cfg, &overlay.mode, game_active, &privacy_sig);

                        if policy.wants_daemon {
                            if let Some(st) = sup_handle.try_state::<AppState>() {
                                st.voice_daemon.start_event_stream(sup_handle.clone());
                                let mut h_now = st.voice_daemon.health().await;
                                let healthy = is_daemon_health_current(&h_now);
                                if !healthy {
                                    consecutive_failures = consecutive_failures.saturating_add(1);
                                    let should_spawn = first_cycle
                                        || (h_now.reachable && !healthy)
                                        || consecutive_failures >= 3;
                                    if should_spawn && tokio::time::Instant::now() >= next_restart_allowed {
                                        let started = st
                                            .voice_daemon
                                            .ensure_started_and_fresh(
                                                &cfg.wake_phrase,
                                                cfg.voice_silence_timeout_sec,
                                            )
                                            .await;
                                        if started {
                                            // Wait briefly for HTTP listener to bind before pushing /config
                                            for _ in 0..15 {
                                                let h2 = st.voice_daemon.health().await;
                                                if is_daemon_health_current(&h2) {
                                                    h_now = h2;
                                                    consecutive_failures = 0;
                                                    restart_backoff_s = 2;
                                                    last_cfg_fp.clear();
                                                    last_pause = None;
                                                    last_mute = None;
                                                    break;
                                                }
                                                tokio::time::sleep(std::time::Duration::from_millis(200)).await;
                                            }
                                        } else {
                                            next_restart_allowed = tokio::time::Instant::now()
                                                + std::time::Duration::from_secs(restart_backoff_s);
                                            restart_backoff_s = (restart_backoff_s * 2).min(15);
                                        }
                                    }
                                } else {
                                    consecutive_failures = 0;
                                    restart_backoff_s = 2;
                                }

                                // Sync saved settings & centralized privacy/mute policy whenever changed
                                if is_daemon_health_current(&h_now) {
                                    let cfg_fp = format!(
                                        "{}|{}|{}|{}|{:.2}|{}|{}|{:.2}|{:.1}|{}|{}|{}",
                                        cfg.wake_word_enabled,
                                        cfg.permissions.microphone,
                                        cfg.voice_global_mute,
                                        cfg.wake_phrase,
                                        cfg.wake_sensitivity,
                                        cfg.clap_enabled,
                                        cfg.clap_mode,
                                        cfg.clap_sensitivity,
                                        cfg.voice_silence_timeout_sec,
                                        cfg.voice_barge_in_enabled,
                                        cfg.voice_mic_device_id,
                                        cfg.aoi_base_url
                                    );
                                    if cfg_fp != last_cfg_fp {
                                        let mic_dev = if cfg.voice_mic_device_id.trim().is_empty() {
                                            serde_json::Value::Null
                                        } else {
                                            serde_json::json!(cfg.voice_mic_device_id)
                                        };
                                        let cfg_body = serde_json::json!({
                                            "wake_enabled": cfg.wake_word_enabled,
                                            "clap_enabled": cfg.clap_enabled,
                                            "clap_mode": if cfg.clap_mode.trim().is_empty() { "double" } else { cfg.clap_mode.trim() },
                                            "clap_sensitivity": cfg.clap_sensitivity,
                                            "mic_enabled": cfg.permissions.microphone,
                                            "mic_muted": cfg.voice_global_mute,
                                            "wake_phrase": if cfg.wake_phrase.trim().is_empty() { "Hey Friday" } else { cfg.wake_phrase.trim() },
                                            "sensitivity": cfg.wake_sensitivity,
                                            "silence_timeout_s": cfg.voice_silence_timeout_sec,
                                            "barge_in_enabled": cfg.voice_barge_in_enabled,
                                            "mic_device": mic_dev,
                                            "aoi_base_url": cfg.aoi_base_url,
                                        });
                                        if st.voice_daemon.post_json("/config", cfg_body).await.is_ok() {
                                            last_cfg_fp = cfg_fp;
                                        }
                                    }

                                    let target_pause =
                                        (policy.should_pause, policy.pause_reason.clone());
                                    if last_pause.as_ref() != Some(&target_pause) {
                                        let body = serde_json::json!({
                                            "paused": policy.should_pause,
                                            "reason": policy.pause_reason,
                                        });
                                        if st
                                            .voice_daemon
                                            .post_json("/control/privacy-pause", body)
                                            .await
                                            .is_ok()
                                        {
                                            last_pause = Some(target_pause);
                                        }
                                    }

                                    if last_mute != Some(policy.should_mute) {
                                        let body = serde_json::json!({ "muted": policy.should_mute });
                                        if st.voice_daemon.post_json("/control/mute", body).await.is_ok() {
                                            last_mute = Some(policy.should_mute);
                                        }
                                    }
                                }

                                // Broadcast authoritative liveness & recovery health snapshot to UI subscribers
                                let _ = sup_handle.emit(
                                    "voice-daemon-event",
                                    serde_json::json!({
                                        "type": "runtime_health",
                                        "health": h_now,
                                        "policyPaused": policy.should_pause,
                                        "policyPauseReason": policy.pause_reason,
                                        "policyMuted": policy.should_mute,
                                    }),
                                );
                            }
                        } else {
                            if let Some(st) = sup_handle.try_state::<AppState>() {
                                st.voice_daemon.stop_event_stream();
                            }
                            last_cfg_fp.clear();
                            last_pause = None;
                            last_mute = None;
                        }

                        first_cycle = false;
                        tokio::time::sleep(std::time::Duration::from_secs(4)).await;
                    }
                });
            }
            let wants_voice_daemon_boot = initial_settings.voice_enabled
                && initial_settings.permissions.microphone
                && !initial_settings.voice_global_mute
                && (initial_settings.voice_miniskydive_enabled
                    || initial_settings.voice_streaming_enabled
                    || initial_settings.wake_word_enabled);
            let wants_local_boot = initial_settings.voice_privacy_mode == "local_only"
                || initial_settings.voice_privacy_mode == "offline_only"
                || initial_settings.voice_allow_local_gpu;
            if initial_settings.voice_enabled && wants_local_boot && !wants_voice_daemon_boot {
                let stt_handle = app.handle().clone();
                let init_profile = initial_settings.voice_stt_profile.clone();
                tauri::async_runtime::spawn(async move {
                    if let Some(st) = stt_handle.try_state::<AppState>() {
                        st.local_stt.ensure_started(&init_profile);
                    }
                });
            }

            Ok(())
        })
        .invoke_handler(tauri::generate_handler![
            get_canonical_state,
            get_settings,
            update_settings,
            claim_startup_welcome,
            trigger_mascot_preview,
            set_notch_locked,
            set_island_user_hidden,
            set_island_geometry,
            detach_mascot,
            return_mascot_to_notch,
            resize_mascot_window,
            save_mascot_position,
            move_mascot_window,
            set_dock_proximity,
            open_settings_window,
            close_settings_window,
            get_clipboard_history,
            copy_clipboard_item,
            remove_clipboard_item,
            clear_clipboard_history,
            toggle_clipboard_pin,
            toggle_clipboard_favorite,
            shelf_collect_paths,
            shelf_collect_text,
            check_shelf_availability,
            list_quick_captures,
            get_pending_capture_count,
            upsert_quick_capture,
            update_quick_capture,
            mark_quick_capture_sync,
            remove_quick_capture,
            list_gaming_sessions,
            clear_gaming_sessions,
            get_cursor_point,
            get_monitors,
            get_native_media,
            send_media_command,
            seek_media,
            get_system_volume,
            set_system_volume,
            toggle_system_mute,
            set_system_mute,
            local_lock_pc,
            local_take_screenshot,
            aoi_voice_tts,
            aoi_voice_tts_stream,
            aoi_voice_tts_cancel,
            aoi_voice_stt,
            get_overlay_state,
            set_game_mode_manual,
            set_adaptive_mode_override,
            get_activity_live_status,
            get_workspace_snapshot,
            get_workspace_events,
            get_activity_daily_summary,
            get_activity_timeline,
            list_activity_mappings,
            upsert_activity_mapping,
            clear_activity_history,
            export_activity_json,
            sync_activity_now,
            get_activity_range_summary,
            get_activity_app_icon,
            list_activity_workflows,
            update_activity_workflow,
            get_activity_journal,
            save_activity_journal_note,
            get_activity_proactive_suggestion,
            get_launcher_intelligence,
            set_island_focusable,
            set_overlay_transient_activity,
            clear_explicit_summon,
            get_gpu_resource_status,
            unload_stt_gpu_vram,
            voice_stt_health,
            voice_stt_transcribe,
            voice_stt_set_profile,
            voice_daemon_health,
            voice_daemon_status,
            voice_daemon_diagnostic_test,
            voice_daemon_ensure_started,
            voice_daemon_stop,
            voice_privacy_probe,
            voice_daemon_devices,
            voice_daemon_command,
            voice_daemon_tts,
            voice_daemon_set_stream,
            voice_daemon_trigger_recovery,
            get_quick_controls,
            set_brightness,
            set_windows_power_plan,
            open_windows_settings,
            get_lyrics,
            get_local_device_metrics,
            get_process_diagnostics,
            get_startup_apps,
            get_network_health_snapshot,
            get_system_health_diagnostics,
            run_network_probe_now,
            local_launch_app,
            local_launch_app_by_id,
            local_list_pinned_apps,
            local_toggle_pin_app,
            local_open_url,
            local_open_app_uri,
            local_list_registered_protocols,
            local_word_action,
            local_spotify_play,
            local_desktop_focus_window,
            local_desktop_type_text,
            open_desktop_workspace,
            close_desktop_workspace,
            desktop_list_monitors_detailed,
            desktop_list_windows_detailed,
            desktop_manage_window,
            desktop_inspect_ui,
            desktop_click_element,
            desktop_configure_capture,
            desktop_capture_status,
            desktop_stop_capture,
            desktop_capture_frame,
            desktop_capture_window_roi,
            desktop_cancel_input_lease,
            desktop_dispatch_input,
            get_device_identity,
            local_open_folder,
            local_list_apps,
            local_refresh_apps,
            local_get_audit_log,
            local_get_registry_status,
            local_add_custom_app,
            local_remove_custom_app,
            local_add_custom_dir,
            local_remove_custom_dir,
            local_add_alias,
            local_get_app_icon,
            get_local_file_preview,
            get_shelf_media_preview,
            open_shelf_path,
            fetch_open_meteo_daily,
            fetch_open_meteo_forecast,
            geocode_weather_location,
            local_list_windows,
            local_close_app,
            aoi_ping_vps,
            aoi_get,
            aoi_post,
            aoi_delete,
            aoi_upload_bytes,
            aoi_download_beam_item,
            aoi_upload_local_file,
            aoi_chat_stream,
        ])
        .build(tauri::generate_context!())
        .expect("error while building Friday Desktop")
        .run(|app, event| {
            if matches!(
                event,
                tauri::RunEvent::ExitRequested { .. } | tauri::RunEvent::Exit
            ) {
                if let Some(st) = app.try_state::<AppState>() {
                    st.voice_daemon.shutdown();
                    st.local_stt.shutdown();
                    st.desktop_vision.stop();
                    st.activity.flush_now();
                    st.workspace_monitor.flush_now();
                }
            }
        });
}
