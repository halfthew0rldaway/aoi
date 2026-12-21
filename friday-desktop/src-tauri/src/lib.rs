mod aoi_client;
mod clipboard;
mod device_monitor;
mod gpu_resource_manager;
mod local_actions;
mod local_stt;
mod lyrics;
mod overlay_controller;
mod quick_controls;
mod settings;
mod win_native;

use aoi_client::{
    delete_aoi_json, download_aoi_file, fetch_aoi_json, fetch_aoi_tts, post_aoi_json, post_aoi_stt,
    run_desktop_command_stream, run_reminder_sync_stream, stream_aoi_chat, upload_aoi_bytes,
    AoiChatAttachment, AoiChatMessage,
};
use clipboard::{ClipboardEntry, ClipboardHistory};
use device_monitor::{DeviceMonitor, LocalDeviceMetrics};
use gpu_resource_manager::{GpuResourceManager, GpuResourceStatus};
use local_actions::{
    ActionExecutionResult, AppEntry, ExecutionAuditEntry, LocalActionEngine, RegistryStatus,
    RunningWindow,
};
use local_stt::{LocalSttSupervisor, SttHealthStatus, SttTranscribeResult};
use lyrics::{fetch_lyrics, LyricsResult};
use overlay_controller::{OverlayController, OverlayPolicyState};
use quick_controls::{
    open_windows_settings_uri, query_quick_controls_state, set_display_brightness, set_power_plan,
    QuickControlsState,
};
use serde::Serialize;
use serde_json::Value;
use settings::{load_settings, save_settings, DesktopSettings};
use std::sync::Mutex;
use std::time::Instant;
use tauri::{
    menu::{CheckMenuItem, Menu, MenuItem},
    tray::TrayIconBuilder,
    AppHandle, Emitter, Manager, State,
};
use win_native::{
    acquire_single_instance_lock, apply_settings_window_chrome, apply_start_with_windows, apply_true_transparency,
    capture_screen_to_file, control_native_media, ensure_topmost_no_activate, get_cursor_position,
    get_foreground_window_title, get_master_volume, get_monitor_top_metrics, get_power_hud_state,
    inspect_foreground_environment, is_caps_lock_on, is_fullscreen_app_active, list_monitors,
    lock_workstation,
    position_island_top_center, position_mascot_clamped, query_native_media_state,
    seek_native_media, set_master_mute, set_master_volume, set_window_no_activate,
    spawn_global_hotkey_listener, toggle_master_mute, write_clipboard_files, CursorPoint,
    GlobalHotkeyAction, MonitorInfo, NativeMediaState,
};

const ISLAND_CANVAS_W: f64 = 740.0;
const ISLAND_CANVAS_H: f64 = 360.0;

struct AppState {
    settings: Mutex<DesktopSettings>,
    pinned_open: Mutex<bool>,
    active_island_hitbox: Mutex<(f64, f64)>,
    device_monitor: DeviceMonitor,
    gpu_manager: GpuResourceManager,
    local_actions: LocalActionEngine,
    local_stt: LocalSttSupervisor,
    overlay: OverlayController,
    clipboard: ClipboardHistory,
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
fn update_settings(
    app: AppHandle,
    state: State<'_, AppState>,
    patch: DesktopSettings,
) -> Result<DesktopSettings, String> {
    let (prev_monitor, prev_startup) = {
        let cur = state.settings.lock().unwrap();
        (cur.monitor_index, cur.start_with_windows)
    };
    save_settings(&patch)?;
    *state.settings.lock().unwrap() = patch.clone();
    if prev_startup != patch.start_with_windows {
        apply_start_with_windows(patch.start_with_windows);
    }
    // Only reposition the fixed transparent canvas if the user switched monitors!
    if prev_monitor != patch.monitor_index {
        if let Some(island) = app.get_webview_window("island") {
            let _ = position_island_top_center(
                &island,
                patch.monitor_index,
                ISLAND_CANVAS_W,
                ISLAND_CANVAS_H,
            );
        }
    }
    let _ = app.emit("settings-updated", &patch);
    Ok(patch)
}

#[tauri::command]
fn set_island_geometry(
    state: State<'_, AppState>,
    width: f64,
    height: f64,
    pinned: bool,
) -> Result<(), String> {
    *state.pinned_open.lock().unwrap() = pinned;
    // Update ONLY the logical interactive hitbox — NEVER resize the Win32 HWND!
    // This completely eliminates Win32 frame flashes, blinking, and WebView2 swapchain stutter.
    *state.active_island_hitbox.lock().unwrap() = (width.max(120.0), height.max(18.0));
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
fn open_settings_window(app: AppHandle) -> Result<(), String> {
    if let Some(w) = app.get_webview_window("settings") {
        let _ = w.unminimize();
        let _ = w.center();
        w.show().map_err(|e| e.to_string())?;
        let _ = w.set_focus();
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
fn clear_clipboard_history(app: AppHandle, state: State<'_, AppState>) -> Vec<ClipboardEntry> {
    let remember = state.settings.lock().unwrap().clipboard_remember_restart;
    let updated = state.clipboard.clear(remember);
    let _ = app.emit("clipboard-updated", &updated);
    updated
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
) -> Result<String, String> {
    let (base, token, def_lang, def_voice, def_rate) = {
        let cfg = state.settings.lock().unwrap();
        (
            cfg.aoi_base_url.clone(),
            cfg.aoi_bearer_token.clone(),
            cfg.voice_lang.clone(),
            cfg.voice_id.clone(),
            cfg.voice_rate,
        )
    };
    let eff_lang = lang.unwrap_or(def_lang);
    let eff_voice = voice_id.unwrap_or(def_voice);
    fetch_aoi_tts(&base, &token, &text, &eff_lang, Some(&eff_voice), rate.unwrap_or(def_rate)).await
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
    state: State<'_, AppState>,
    enabled: bool,
) -> Result<OverlayPolicyState, String> {
    let mut cfg = state.settings.lock().unwrap().clone();
    cfg.game_mode_manual = enabled;
    save_settings(&cfg)?;
    *state.settings.lock().unwrap() = cfg.clone();
    let env = inspect_foreground_environment();
    let pinned = *state.pinned_open.lock().unwrap();
    let (policy, _) = state.overlay.evaluate_and_update(&env, &cfg, pinned);
    let _ = app.emit("settings-updated", &cfg);
    let _ = app.emit("overlay-state-changed", &policy);
    Ok(policy)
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
            if policy.island_visible {
                let _ = island.show();
                ensure_topmost_no_activate(&island);
            } else {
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
    let stt_health = state.local_stt.health(&cfg.voice_stt_profile).await;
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
    let profile = state.settings.lock().unwrap().voice_stt_profile.clone();
    Ok(state.local_stt.health(&profile).await)
}

#[tauri::command]
async fn voice_stt_set_profile(state: State<'_, AppState>, profile: String) -> Result<(), String> {
    state.local_stt.set_profile(&profile).await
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
        if let Ok((text, det_lang, conf, engine)) =
            post_aoi_stt(&base, &token, audio_bytes.clone(), &eff_lang, &eff_hotwords).await
        {
            return Ok(SttTranscribeResult {
                ok: !text.is_empty(),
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
        // Cloud unreachable -> fall back to local CPU (RTX 2060 only if user explicitly enabled voice_allow_local_gpu)
        let fb_hint = if allow_local_gpu { None } else { Some("cpu") };
        if let Ok(mut local_fb) = state
            .local_stt
            .transcribe_local(audio_bytes, &eff_lang, &eff_hotwords, &eff_prompt, false, &profile, fb_hint)
            .await
        {
            local_fb.used_fallback = true;
            return Ok(local_fb);
        }
        return Err("Cloud STT unreachable and local CPU fallback unavailable.".to_string());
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
        state.device_monitor.sample(fs_active)
    }))
    .map_err(|_| "Hardware monitor sample recovered safely".to_string())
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
fn local_open_url(state: State<'_, AppState>, url: String) -> ActionExecutionResult {
    state.local_actions.open_url(&url)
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
    )
    .await
}

#[cfg_attr(mobile, tauri::mobile_entry_point)]
pub fn run() {
    if !acquire_single_instance_lock() {
        return;
    }
    let initial_settings = load_settings();

    tauri::Builder::default()
        .manage(AppState {
            settings: Mutex::new(initial_settings.clone()),
            pinned_open: Mutex::new(false),
            active_island_hitbox: Mutex::new((152.0, 20.0)),
            device_monitor: DeviceMonitor::new(),
            gpu_manager: GpuResourceManager::new(),
            local_actions: LocalActionEngine::new(),
            local_stt: LocalSttSupervisor::new(),
            overlay: OverlayController::new(),
            clipboard: ClipboardHistory::new(initial_settings.clipboard_remember_restart),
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

            // 3. System Tray menu with live CheckMenuItems for Island visibility & Voice permissions
            let open_settings_item = MenuItem::with_id(app, "open_settings", "Settings...", true, None::<&str>)?;
            let toggle_island = CheckMenuItem::with_id(app, "toggle_island", "Show Island", true, true, None::<&str>)?;
            let toggle_lock_notch = CheckMenuItem::with_id(
                app,
                "toggle_lock_notch",
                "Lock Notch (No Pop-up)",
                true,
                initial_settings.notch_locked,
                None::<&str>,
            )?;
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
            let toggle_game_mode = CheckMenuItem::with_id(
                app,
                "toggle_game_mode",
                "Game Mode (Ctrl+Alt+G)",
                true,
                initial_settings.game_mode_manual,
                None::<&str>,
            )?;
            let return_mascot = MenuItem::with_id(app, "return_mascot", "Return Friday to Notch", true, None::<&str>)?;
            let quit_item = MenuItem::with_id(app, "quit", "Exit Friday Desktop", true, None::<&str>)?;
            let menu = Menu::with_items(
                app,
                &[
                    &open_settings_item,
                    &toggle_island,
                    &toggle_lock_notch,
                    &toggle_game_mode,
                    &toggle_voice_mic,
                    &toggle_wake_word,
                    &return_mascot,
                    &quit_item,
                ],
            )?;

            let chk_island = toggle_island.clone();
            let chk_lock = toggle_lock_notch.clone();
            let chk_game = toggle_game_mode.clone();
            let chk_mic = toggle_voice_mic.clone();
            let chk_wake = toggle_wake_word.clone();

            let mut tray_builder = TrayIconBuilder::new()
                .menu(&menu)
                .tooltip("Friday Desktop — AOI Companion")
                .on_menu_event(move |app, event| match event.id.as_ref() {
                    "open_settings" => {
                        if let Some(w) = app.get_webview_window("settings") {
                            let _ = w.unminimize();
                            let _ = w.center();
                            let _ = w.show();
                            let _ = w.set_focus();
                        }
                    }
                    "toggle_island" => {
                        if let Some(w) = app.get_webview_window("island") {
                            let next_vis = !w.is_visible().unwrap_or(true);
                            if let Some(st) = app.try_state::<AppState>() {
                                st.overlay.set_user_hidden(!next_vis);
                            }
                            if next_vis {
                                let _ = w.show();
                                ensure_topmost_no_activate(&w);
                            } else {
                                let _ = w.hide();
                            }
                            let _ = chk_island.set_checked(next_vis);
                        }
                    }
                    "toggle_lock_notch" => {
                        if let Some(state) = app.try_state::<AppState>() {
                            let mut cfg = state.settings.lock().unwrap().clone();
                            cfg.notch_locked = !cfg.notch_locked;
                            let _ = chk_lock.set_checked(cfg.notch_locked);
                            if cfg.notch_locked {
                                *state.pinned_open.lock().unwrap() = false;
                                state.overlay.set_explicitly_summoned(false);
                            }
                            let _ = save_settings(&cfg);
                            *state.settings.lock().unwrap() = cfg.clone();
                            let env = inspect_foreground_environment();
                            let pinned = *state.pinned_open.lock().unwrap();
                            let (policy, _) = state.overlay.evaluate_and_update(&env, &cfg, pinned);
                            let _ = app.emit("settings-updated", &cfg);
                            let _ = app.emit("overlay-state-changed", &policy);
                        }
                    }
                    "toggle_game_mode" => {
                        if let Some(state) = app.try_state::<AppState>() {
                            let mut cfg = state.settings.lock().unwrap().clone();
                            cfg.game_mode_manual = !cfg.game_mode_manual;
                            let _ = chk_game.set_checked(cfg.game_mode_manual);
                            let _ = save_settings(&cfg);
                            *state.settings.lock().unwrap() = cfg.clone();
                            let env = inspect_foreground_environment();
                            let pinned = *state.pinned_open.lock().unwrap();
                            let (policy, _) = state.overlay.evaluate_and_update(&env, &cfg, pinned);
                            let _ = app.emit("settings-updated", &cfg);
                            let _ = app.emit("overlay-state-changed", &policy);
                        }
                    }
                    "toggle_voice_mic" => {
                        if let Some(state) = app.try_state::<AppState>() {
                            let mut cfg = state.settings.lock().unwrap().clone();
                            cfg.permissions.microphone = !cfg.permissions.microphone;
                            if !cfg.permissions.microphone {
                                cfg.wake_word_enabled = false;
                                let _ = chk_wake.set_checked(false);
                            }
                            let _ = chk_mic.set_checked(cfg.permissions.microphone);
                            let _ = save_settings(&cfg);
                            *state.settings.lock().unwrap() = cfg.clone();
                            let _ = app.emit("settings-updated", &cfg);
                        }
                    }
                    "toggle_wake_word" => {
                        if let Some(state) = app.try_state::<AppState>() {
                            let mut cfg = state.settings.lock().unwrap().clone();
                            cfg.wake_word_enabled = !cfg.wake_word_enabled;
                            if cfg.wake_word_enabled {
                                cfg.permissions.microphone = true;
                                let _ = chk_mic.set_checked(true);
                            }
                            let _ = chk_wake.set_checked(cfg.wake_word_enabled);
                            let _ = save_settings(&cfg);
                            *state.settings.lock().unwrap() = cfg.clone();
                            let _ = app.emit("settings-updated", &cfg);
                        }
                    }
                    "return_mascot" => {
                        if let Some(m) = app.get_webview_window("mascot") {
                            let _ = m.hide();
                        }
                        if let Some(state) = app.try_state::<AppState>() {
                            let mut cfg = state.settings.lock().unwrap().clone();
                            cfg.mascot_detached = false;
                            let _ = save_settings(&cfg);
                            *state.settings.lock().unwrap() = cfg.clone();
                            let _ = app.emit("mascot-state-changed", &cfg);
                        }
                    }
                    "quit" => app.exit(0),
                    _ => {}
                });
            if let Some(icon) = app.default_window_icon().cloned() {
                tray_builder = tray_builder.icon(icon);
            }
            let _ = tray_builder.build(app)?;

            // 4. Centralized Window Layering, Game Mode & Multi-Monitor Recovery Loop (750ms)
            let handle = app.handle().clone();
            tauri::async_runtime::spawn(async move {
                let mut last_visible = true;
                let mut last_mon_sig: (usize, i32, i32, i32) = (usize::MAX, 0, 0, 0);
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

                    let env = inspect_foreground_environment();
                    let (policy, changed) = match handle.try_state::<AppState>() {
                        Some(st) => st.overlay.evaluate_and_update(&env, &cfg, pinned),
                        None => continue,
                    };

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
                        } else if target_vis && (policy.game_mode_active || tick % 4 == 0) {
                            // Maintain non-activating topmost Z-order (every tick over borderless games like Dota 2)
                            ensure_topmost_no_activate(&w);
                        }

                        if policy.click_through_locked {
                            let _ = w.set_ignore_cursor_events(true);
                        }

                        // Update GPU Resource Coordinator every ~3s & yield CUDA VRAM automatically during Gaming/Thermal/VRAM pressure
                        if tick % 4 == 2 {
                            if let Some(st) = handle.try_state::<AppState>() {
                                let metrics = st.device_monitor.sample(policy.game_mode_active);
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
                            }
                        }

                        // Multi-monitor & DPI recovery every ~6s (prevents stranded Notch after display switch/disconnect)
                        if tick % 8 == 1 {
                            let (mx, my, mw, _) = get_monitor_top_metrics(&w, cfg.monitor_index);
                            let sig = (cfg.monitor_index, mx, my, mw);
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
                        let _ = handle.emit("overlay-state-changed", &policy);
                    }
                }
            });

            // 5. Lightweight native Windows clipboard history watcher (1.2s interval)
            let cb_handle = app.handle().clone();
            tauri::async_runtime::spawn(async move {
                let mut interval = tokio::time::interval(std::time::Duration::from_millis(1200));
                loop {
                    interval.tick().await;
                    let (enabled, max_items, remember) = match cb_handle.try_state::<AppState>() {
                        Some(st) => {
                            let cfg = st.settings.lock().unwrap();
                            (
                                cfg.clipboard_history_enabled,
                                cfg.clipboard_max_items,
                                cfg.clipboard_remember_restart,
                            )
                        }
                        None => continue,
                    };
                    if !enabled {
                        continue;
                    }
                    if let Some(st) = cb_handle.try_state::<AppState>() {
                        let updated = std::panic::catch_unwind(std::panic::AssertUnwindSafe(|| {
                            st.clipboard.poll_once(max_items, remember)
                        }))
                        .ok()
                        .flatten();
                        if let Some(list) = updated {
                            let _ = cb_handle.emit("clipboard-updated", &list);
                        }
                    }
                }
            });

            // 6. 60Hz native Win32 cursor hit-tester -> click-through outside active pill, zero HWND resize!
            let hit_handle = app.handle().clone();
            tauri::async_runtime::spawn(async move {
                let mut was_inside = false;
                let mut tick_count: u64 = 0;
                let mut cached_mon = (0i32, 0i32, 1920i32, 1.0f64);
                let mut cached_mon_idx: usize = usize::MAX;
                let mut interval = tokio::time::interval(std::time::Duration::from_millis(16));
                loop {
                    interval.tick().await;
                    tick_count = tick_count.wrapping_add(1);
                    let Some(island) = hit_handle.get_webview_window("island") else {
                        continue;
                    };
                    let (mon_idx, (hit_w, hit_h), click_through_locked) = match hit_handle.try_state::<AppState>() {
                        Some(st) => (
                            st.settings.lock().unwrap().monitor_index,
                            *st.active_island_hitbox.lock().unwrap(),
                            st.overlay.get_state().click_through_locked,
                        ),
                        None => continue,
                    };
                    // In Game Mode (click_through_locked), NEVER capture mouse or trigger hover expansion!
                    if click_through_locked {
                        if was_inside {
                            was_inside = false;
                            let _ = island.set_ignore_cursor_events(true);
                            let _ = hit_handle.emit("island-cursor-zone", false);
                        }
                        continue;
                    }
                    // Refresh monitor metrics on monitor switch or every ~5s
                    if cached_mon_idx != mon_idx || tick_count % 300 == 1 {
                        cached_mon = get_monitor_top_metrics(&island, mon_idx);
                        cached_mon_idx = mon_idx;
                    }
                    let (mon_x, mon_y, mon_w, scale) = cached_mon;
                    let phys_w = (hit_w * scale) as i32;
                    let phys_h = (hit_h * scale) as i32;
                    let left = mon_x + (mon_w - phys_w) / 2;
                    let right = left + phys_w;
                    let top = mon_y;
                    let bottom = mon_y + phys_h;

                    let pt = get_cursor_position();
                    let inside = pt.x >= left && pt.x <= right && pt.y >= top && pt.y <= bottom;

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

            let hud_handle = app.handle().clone();
            tauri::async_runtime::spawn(async move {
                let mut prev_caps = is_caps_lock_on();
                let mut prev_vol = get_master_volume();
                let mut prev_power = get_power_hud_state();
                let mut prev_win_title = String::new();
                let mut low_batt_notified = false;
                let mut tick: u64 = 0;
                let mut interval = tokio::time::interval(std::time::Duration::from_millis(250));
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
            let hk_chk_game = toggle_game_mode.clone();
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
                        if let Some(st) = hk_handle.try_state::<AppState>() {
                            let mut cfg = st.settings.lock().unwrap().clone();
                            cfg.game_mode_manual = !cfg.game_mode_manual;
                            let _ = hk_chk_game.set_checked(cfg.game_mode_manual);
                            let _ = save_settings(&cfg);
                            *st.settings.lock().unwrap() = cfg.clone();
                            let env = inspect_foreground_environment();
                            let pinned = *st.pinned_open.lock().unwrap();
                            let (policy, _) = st.overlay.evaluate_and_update(&env, &cfg, pinned);
                            let _ = hk_handle.emit("settings-updated", &cfg);
                            let _ = hk_handle.emit("overlay-state-changed", &policy);
                        }
                    }
                }
            });

            // 9. Sync Windows auto-start registry key (release builds only).
            // GPU-independent policy: DO NOT auto-spawn local RTX 2060 STT in cloud_first mode!
            if initial_settings.start_with_windows {
                apply_start_with_windows(true);
            }
            let wants_local_boot = initial_settings.voice_privacy_mode == "local_only"
                || initial_settings.voice_privacy_mode == "offline_only"
                || initial_settings.voice_allow_local_gpu;
            if initial_settings.voice_enabled && wants_local_boot {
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
            get_settings,
            update_settings,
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
            aoi_voice_stt,
            get_overlay_state,
            set_game_mode_manual,
            set_island_focusable,
            set_overlay_transient_activity,
            clear_explicit_summon,
            get_gpu_resource_status,
            unload_stt_gpu_vram,
            voice_stt_health,
            voice_stt_transcribe,
            voice_stt_set_profile,
            get_quick_controls,
            set_brightness,
            set_windows_power_plan,
            open_windows_settings,
            get_lyrics,
            get_local_device_metrics,
            local_launch_app,
            local_open_url,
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
        .run(tauri::generate_context!())
        .expect("error while running Friday Desktop");
}
