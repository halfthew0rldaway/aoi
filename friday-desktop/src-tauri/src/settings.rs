use serde::{Deserialize, Serialize};
use std::fs;
use std::path::PathBuf;

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct SavedWeatherLocation {
    pub id: String,
    pub label: String,
    pub subtitle: String,
    #[serde(default)]
    pub address: String,
    pub latitude: f64,
    pub longitude: f64,
    #[serde(default)]
    pub timezone: Option<String>,
    #[serde(default)]
    pub is_primary: bool,
    #[serde(default)]
    pub is_sensitive: bool,
}

pub fn default_weather_locations() -> Vec<SavedWeatherLocation> {
    vec![
        SavedWeatherLocation {
            id: "home".to_string(),
            label: "Home".to_string(),
            subtitle: "Cikarang Utara".to_string(),
            address: "Perum BCL Blok A34 No. 28, Pandawa 7, Cikarang Utara, Indonesia".to_string(),
            latitude: -6.2640,
            longitude: 107.1858,
            timezone: Some("Asia/Jakarta".to_string()),
            is_primary: true,
            is_sensitive: true,
        },
        SavedWeatherLocation {
            id: "workplace".to_string(),
            label: "Workplace".to_string(),
            subtitle: "Pekayon Jaya, Bekasi Selatan".to_string(),
            address: "Pekayon Jaya, Bekasi Selatan, Indonesia".to_string(),
            latitude: -6.2650,
            longitude: 106.9790,
            timezone: Some("Asia/Jakarta".to_string()),
            is_primary: false,
            is_sensitive: false,
        },
    ]
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct DesktopPermissions {
    pub media_sessions: bool,
    pub active_window_metadata: bool,
    pub system_telemetry: bool,
    pub clipboard_access: bool,
    pub file_shelf: bool,
    pub microphone: bool,
}

impl Default for DesktopPermissions {
    fn default() -> Self {
        Self {
            media_sessions: true,
            active_window_metadata: false,
            system_telemetry: true,
            clipboard_access: true,
            file_shelf: true,
            microphone: true,
        }
    }
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct GameProfile {
    pub id: String,
    pub exe_pattern: String,
    pub display_name: String,
    #[serde(default = "default_true")]
    pub hud_visible: bool,
    #[serde(default = "default_true")]
    pub compact_preferred: bool,
    #[serde(default = "default_true")]
    pub show_cpu: bool,
    #[serde(default = "default_true")]
    pub show_gpu: bool,
    #[serde(default = "default_true")]
    pub show_ram: bool,
    #[serde(default = "default_true")]
    pub show_vram: bool,
    #[serde(default = "default_inherit")]
    pub notify_mode: String, // "inherit" | "quiet" | "normal"
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct DesktopSettings {
    pub aoi_base_url: String,
    pub aoi_bearer_token: String,
    pub monitor_index: usize,
    #[serde(default)]
    pub monitor_stable_id: String,
    pub hover_expand_delay_ms: u64,
    pub hover_collapse_delay_ms: u64,
    pub hide_in_fullscreen: bool,
    pub start_with_windows: bool,
    pub mascot_detached: bool,
    pub mascot_x: i32,
    pub mascot_y: i32,
    pub mascot_paused: bool,
    pub sound_enabled: bool,
    pub sound_volume: f32,
    #[serde(default = "default_true")]
    pub sound_ui: bool,
    #[serde(default = "default_true")]
    pub sound_mascot: bool,
    #[serde(default = "default_true")]
    pub sound_notifications: bool,
    #[serde(default = "default_true")]
    pub sound_water: bool,
    #[serde(default = "default_true")]
    pub sound_prayer: bool,
    #[serde(default = "default_true")]
    pub sound_todo: bool,
    #[serde(default = "default_true")]
    pub sound_focus: bool,
    #[serde(default)]
    pub sound_media: bool,
    pub reduced_motion: bool,
    pub weather_location: String,
    #[serde(default = "default_weather_locations")]
    pub weather_locations: Vec<SavedWeatherLocation>,
    #[serde(default)]
    pub weather_selected_location_id: String,
    #[serde(default = "default_true")]
    pub weather_remember_last_selection: bool,
    pub prayer_city: String,
    pub water_goal_ml: u32,
    #[serde(default = "default_true")]
    pub lyrics_enabled: bool,
    #[serde(default = "default_true")]
    pub lyrics_auto_lookup: bool,
    #[serde(default = "default_true")]
    pub lyrics_prefer_synced: bool,
    #[serde(default = "default_true")]
    pub lyrics_auto_scroll: bool,
    #[serde(default = "default_lyrics_font_size")]
    pub lyrics_font_size: u8,
    #[serde(default)]
    pub lyrics_offset_ms: i32,
    #[serde(default = "default_notch_scale")]
    pub notch_scale: String,
    #[serde(default = "default_true")]
    pub minimal_notch: bool,
    #[serde(default = "default_true")]
    pub live_activity_pill: bool,
    #[serde(default = "default_true")]
    pub global_hotkey_enabled: bool,
    #[serde(default = "default_true")]
    pub show_mascot_in_notch: bool,
    #[serde(default = "default_true")]
    pub show_date_time: bool,
    #[serde(default = "default_classic")]
    pub notch_style: String,
    #[serde(default = "default_floating_top_offset")]
    pub floating_top_offset_px: u32,
    #[serde(default = "default_hover")]
    pub open_trigger: String,
    #[serde(default = "default_normal")]
    pub animation_speed: String,
    #[serde(default = "default_auto")]
    pub ring_mode: String,
    #[serde(default = "default_enabled_pages")]
    pub enabled_pages: Vec<String>,
    #[serde(default)]
    pub launcher_page_migrated: bool,
    #[serde(default = "default_true")]
    pub show_notifications: bool,
    #[serde(default)]
    pub show_message_preview: bool,
    #[serde(default = "default_widget_left")]
    pub widget_left: String,
    #[serde(default = "default_widget_right")]
    pub widget_right: String,
    #[serde(default = "default_true")]
    pub todo_remind_start: bool,
    #[serde(default)]
    pub todo_remind_end: bool,
    #[serde(default = "default_todo_snooze")]
    pub todo_snooze_min: u32,
    #[serde(default = "default_monday")]
    pub week_starts_on: String,
    #[serde(default = "default_pomo_focus")]
    pub pomodoro_focus_min: u32,
    #[serde(default = "default_pomo_short")]
    pub pomodoro_short_break_min: u32,
    #[serde(default = "default_pomo_long")]
    pub pomodoro_long_break_min: u32,
    #[serde(default = "default_true")]
    pub water_reminders: bool,
    #[serde(default = "default_water_bottle")]
    pub water_bottle_ml: u32,
    #[serde(default = "default_true")]
    pub prayer_reminder_at_time: bool,
    #[serde(default)]
    pub prayer_reminder_before_10m: bool,
    #[serde(default)]
    pub prayer_sound: bool,
    #[serde(default)]
    pub prayer_pause_media: bool,
    #[serde(default)]
    pub prayer_shift_min: i32,
    #[serde(default)]
    pub shelf_start_empty: bool,
    #[serde(default = "default_true")]
    pub shelf_native_dnd_enabled: bool,
    #[serde(default = "default_true")]
    pub clipboard_history_enabled: bool,
    #[serde(default = "default_clipboard_max")]
    pub clipboard_max_items: usize,
    #[serde(default = "default_true")]
    pub clipboard_remember_restart: bool,
    #[serde(default)]
    pub clipboard_private_mode: bool,
    #[serde(default = "default_true")]
    pub clipboard_skip_sensitive: bool,
    #[serde(default)]
    pub clipboard_excluded_apps: String,
    #[serde(default = "default_clipboard_retention_days")]
    pub clipboard_retention_days: u32,
    #[serde(default)]
    pub default_media_source: String,
    #[serde(default = "default_true")]
    pub quick_capture_hotkey_enabled: bool,
    #[serde(default = "default_true")]
    pub hud_volume: bool,
    #[serde(default = "default_true")]
    pub hud_brightness: bool,
    #[serde(default = "default_true")]
    pub hud_caps_lock: bool,
    #[serde(default = "default_true")]
    pub hud_battery: bool,
    #[serde(default)]
    pub hud_wifi: bool,
    #[serde(default)]
    pub hud_bluetooth: bool,
    // Voice-first companion settings
    #[serde(default = "default_true")]
    pub voice_enabled: bool,
    #[serde(default)]
    pub wake_word_enabled: bool,
    #[serde(default = "default_wake_phrase")]
    pub wake_phrase: String,
    #[serde(default = "default_wake_sensitivity")]
    pub wake_sensitivity: f32,
    #[serde(default = "default_true")]
    pub clap_enabled: bool,
    #[serde(default = "default_clap_mode")]
    pub clap_mode: String,
    #[serde(default = "default_wake_sensitivity")]
    pub clap_sensitivity: f32,
    #[serde(default = "default_voice_id")]
    pub voice_id: String,
    #[serde(default = "default_auto")]
    pub voice_lang: String,
    #[serde(default = "default_voice_rate")]
    pub voice_rate: f32,
    #[serde(default = "default_voice_volume")]
    pub voice_volume: f32,
    #[serde(default = "default_true")]
    pub voice_auto_speak: bool,
    #[serde(default = "default_command")]
    pub voice_mode: String,
    #[serde(default = "default_auto")]
    pub voice_stt_provider: String,
    #[serde(default = "default_cloud_first")]
    pub voice_privacy_mode: String,
    #[serde(default)]
    pub voice_allow_local_gpu: bool,
    #[serde(default = "default_balanced")]
    pub voice_stt_profile: String,
    #[serde(default)]
    pub voice_mic_device_id: String,
    #[serde(default = "default_true")]
    pub voice_noise_suppression: bool,
    #[serde(default)]
    pub voice_custom_vocab: String,
    #[serde(default)]
    pub voice_diagnostics: bool,
    #[serde(default)]
    pub voice_miniskydive_enabled: bool,
    #[serde(default)]
    pub voice_miniskydive_computer_use: bool,
    #[serde(default = "default_true")]
    pub voice_barge_in_enabled: bool,
    #[serde(default)]
    pub voice_streaming_enabled: bool,
    #[serde(default)]
    pub voice_early_execution_enabled: bool,
    #[serde(default = "default_voice_silence_timeout")]
    pub voice_silence_timeout_sec: f32,
    #[serde(default = "default_true")]
    pub voice_game_mode_auto_pause: bool,
    #[serde(default)]
    pub voice_game_mode_manual_override: bool,
    #[serde(default)]
    pub voice_global_mute: bool,
    // Persistent overlay & Game Mode settings
    #[serde(default)]
    pub notch_locked: bool,
    #[serde(default = "default_true")]
    pub game_mode_enabled: bool,
    #[serde(default = "default_true")]
    pub game_mode_auto_detect: bool,
    #[serde(default)]
    pub game_mode_manual: bool,
    #[serde(default = "default_true")]
    pub game_mode_borderless_trigger: bool,
    #[serde(default = "default_compact")]
    pub game_mode_presence: String,
    #[serde(default = "default_top_right")]
    pub game_mode_notify_position: String,
    #[serde(default = "default_game_notify_ms")]
    pub game_mode_notify_duration_ms: u32,
    #[serde(default = "default_true")]
    pub game_mode_notify_critical: bool,
    #[serde(default = "default_true")]
    pub game_mode_notify_messages: bool,
    #[serde(default = "default_true")]
    pub game_mode_notify_reminders: bool,
    #[serde(default)]
    pub game_mode_notify_media: bool,
    #[serde(default = "default_true")]
    pub game_mode_voice_enabled: bool,
    #[serde(default = "default_game_voice_vol")]
    pub game_mode_voice_volume: f32,
    #[serde(default = "default_game_apps")]
    pub game_mode_apps: String,
    #[serde(default = "default_game_exclusions")]
    pub game_mode_exclusions: String,
    // GPU resource protection & thermal scheduling
    #[serde(default = "default_auto")]
    pub gpu_resource_policy: String,
    #[serde(default = "default_true")]
    pub gpu_gaming_aware: bool,
    #[serde(default = "default_gpu_idle_unload")]
    pub gpu_idle_unload_sec: u32,
    // Adaptive context & mode intelligence
    #[serde(default = "default_true")]
    pub adaptive_mode_enabled: bool,
    #[serde(default = "default_true")]
    pub focus_mode_auto_detect: bool,
    #[serde(default = "default_true")]
    pub focus_mode_suppress_low_notifications: bool,
    #[serde(default)]
    pub activity_custom_rules: String,
    #[serde(default = "default_auto")]
    pub adaptive_mode_override: String,
    #[serde(default)]
    pub adaptive_override_expires_sec: u64,
    #[serde(default = "default_true")]
    pub smart_suggestions_enabled: bool,
    #[serde(default = "default_adaptive")]
    pub notch_accent_preset: String,
    #[serde(default = "default_true")]
    pub gaming_show_metrics_hud: bool,
    #[serde(default = "default_true")]
    pub focus_show_timer_indicator: bool,
    #[serde(default = "default_balanced")]
    pub notch_animation_intensity: String,
    // Personal Activity Intelligence (local-only by default; zero keystrokes/screenshots/titles)
    #[serde(default = "default_true")]
    pub activity_tracking_enabled: bool,
    #[serde(default)]
    pub activity_paused: bool,
    #[serde(default)]
    pub activity_private_mode: bool,
    #[serde(default)]
    pub activity_excluded_apps: String,
    #[serde(default = "default_idle_timeout")]
    pub activity_idle_timeout_sec: u64,
    #[serde(default = "default_retention_days")]
    pub activity_retention_days: u32,
    #[serde(default)]
    pub activity_sync_enabled: bool,
    #[serde(default)]
    pub activity_show_in_collapsed: bool,
    #[serde(default)]
    pub activity_page_migrated: bool,
    // Interactive mascot, welcome, speech bubbles, break reminders & personality
    #[serde(default = "default_always")]
    pub mascot_visibility: String, // "always" | "contextual" | "hidden"
    #[serde(default = "default_friendly")]
    pub mascot_personality: String, // "calm" | "friendly" | "playful"
    #[serde(default = "default_true")]
    pub mascot_reactions_enabled: bool,
    #[serde(default = "default_true")]
    pub mascot_idle_animations: bool,
    #[serde(default = "default_true")]
    pub mascot_milestones_enabled: bool,
    #[serde(default = "default_true")]
    pub mascot_welcome_enabled: bool,
    #[serde(default = "default_welcome_delay_sec")]
    pub mascot_welcome_delay_sec: u32,
    #[serde(default)]
    pub mascot_welcome_custom_greeting: String,
    #[serde(default = "default_true")]
    pub mascot_welcome_random: bool,
    #[serde(default)]
    pub mascot_first_launch_seen: bool,
    #[serde(default)]
    pub last_welcome_date: String,
    #[serde(default = "default_true")]
    pub mascot_bubble_enabled: bool,
    #[serde(default = "default_animated")]
    pub mascot_typing_mode: String, // "animated" | "instant"
    #[serde(default = "default_normal")]
    pub mascot_typing_speed: String, // "slow" | "normal" | "fast"
    #[serde(default = "default_bubble_duration_sec")]
    pub mascot_bubble_duration_sec: u32,
    #[serde(default)]
    pub mascot_quiet_hours_enabled: bool,
    #[serde(default = "default_quiet_start")]
    pub mascot_quiet_start_hour: u8,
    #[serde(default = "default_quiet_end")]
    pub mascot_quiet_end_hour: u8,
    #[serde(default = "default_true")]
    pub mascot_break_reminders_enabled: bool,
    #[serde(default = "default_break_global_min")]
    pub mascot_break_global_min: u32,
    #[serde(default = "default_break_gaming_min")]
    pub mascot_break_gaming_min: u32,
    #[serde(default = "default_break_focus_min")]
    pub mascot_break_focus_min: u32,
    #[serde(default)]
    pub mascot_break_app_rules: String,
    #[serde(default = "default_break_snooze_min")]
    pub mascot_break_snooze_min: u32,
    #[serde(default = "default_defer")]
    pub mascot_break_gaming_mode: String, // "defer" | "compact" | "allow"
    #[serde(default = "default_break_cooldown_min")]
    pub mascot_break_cooldown_min: u32,
    #[serde(default)]
    pub mascot_hover_reactions: bool,
    #[serde(default = "default_gaming_sample_sec")]
    pub gaming_sample_interval_sec: u32,
    #[serde(default)]
    pub game_profiles: Vec<GameProfile>,
    pub permissions: DesktopPermissions,
}

fn default_true() -> bool {
    true
}
fn default_lyrics_font_size() -> u8 {
    12
}
fn default_notch_scale() -> String {
    "auto".to_string()
}
fn default_classic() -> String {
    "classic".to_string()
}
fn default_floating_top_offset() -> u32 {
    10
}
fn default_inherit() -> String {
    "inherit".to_string()
}
fn default_clipboard_retention_days() -> u32 {
    30
}
fn default_gaming_sample_sec() -> u32 {
    15
}
fn default_hover() -> String {
    "hover".to_string()
}
fn default_normal() -> String {
    "normal".to_string()
}
fn default_auto() -> String {
    "auto".to_string()
}
fn default_adaptive() -> String {
    "adaptive".to_string()
}
fn default_always() -> String {
    "always".to_string()
}
fn default_friendly() -> String {
    "friendly".to_string()
}
fn default_animated() -> String {
    "animated".to_string()
}
fn default_defer() -> String {
    "defer".to_string()
}
fn default_welcome_delay_sec() -> u32 {
    2
}
fn default_bubble_duration_sec() -> u32 {
    6
}
fn default_quiet_start() -> u8 {
    23
}
fn default_quiet_end() -> u8 {
    7
}
fn default_break_global_min() -> u32 {
    90
}
fn default_break_gaming_min() -> u32 {
    120
}
fn default_break_focus_min() -> u32 {
    120
}
fn default_break_snooze_min() -> u32 {
    15
}
fn default_break_cooldown_min() -> u32 {
    30
}
fn default_idle_timeout() -> u64 {
    180
}
fn default_retention_days() -> u32 {
    90
}
fn default_widget_left() -> String {
    "week".to_string()
}
fn default_widget_right() -> String {
    "weather".to_string()
}
fn default_todo_snooze() -> u32 {
    10
}
fn default_monday() -> String {
    "monday".to_string()
}
fn default_pomo_focus() -> u32 {
    25
}
fn default_pomo_short() -> u32 {
    5
}
fn default_pomo_long() -> u32 {
    15
}
fn default_water_bottle() -> u32 {
    250
}
fn default_clipboard_max() -> usize {
    25
}
fn default_wake_phrase() -> String {
    "Hey Friday".to_string()
}
fn default_voice_silence_timeout() -> f32 {
    6.5
}
fn default_wake_sensitivity() -> f32 {
    0.65
}
fn default_clap_mode() -> String {
    "double".to_string()
}
fn default_voice_id() -> String {
    "gemini:Aoede".to_string()
}
fn default_voice_rate() -> f32 {
    1.0
}
fn default_voice_volume() -> f32 {
    0.92
}
fn default_balanced() -> String {
    "balanced".to_string()
}
fn default_cloud_first() -> String {
    "cloud_first".to_string()
}
fn default_command() -> String {
    "command".to_string()
}
fn default_compact() -> String {
    "compact".to_string()
}
fn default_top_right() -> String {
    "top_right".to_string()
}
fn default_game_notify_ms() -> u32 {
    3200
}
fn default_game_voice_vol() -> f32 {
    0.70
}
fn default_game_apps() -> String {
    "dota2.exe, cs2.exe, valorant-win64-shipping.exe, genshinimpact.exe".to_string()
}
fn default_game_exclusions() -> String {
    "antigravity.exe, chrome.exe, blender.exe, code.exe".to_string()
}
fn default_gpu_idle_unload() -> u32 {
    600
}
fn default_enabled_pages() -> Vec<String> {
    vec![
        "media".to_string(),
        "controls".to_string(),
        "launcher".to_string(),
        "activity".to_string(),
        "weather".to_string(),
        "todo".to_string(),
        "notifications".to_string(),
        "device".to_string(),
        "focus".to_string(),
        "water".to_string(),
        "prayer".to_string(),
        "shelf".to_string(),
    ]
}

impl Default for DesktopSettings {
    fn default() -> Self {
        Self {
            aoi_base_url: "https://aoi-batam.taila787fd.ts.net".to_string(),
            aoi_bearer_token: String::new(),
            monitor_index: 0,
            monitor_stable_id: String::new(),
            hover_expand_delay_ms: 95,
            hover_collapse_delay_ms: 340,
            hide_in_fullscreen: true,
            start_with_windows: true,
            mascot_detached: false,
            mascot_x: 160,
            mascot_y: 180,
            mascot_paused: false,
            sound_enabled: true,
            sound_volume: 0.36,
            sound_ui: true,
            sound_mascot: true,
            sound_notifications: true,
            sound_water: true,
            sound_prayer: true,
            sound_todo: true,
            sound_focus: true,
            sound_media: false,
            reduced_motion: false,
            weather_location: "Cikarang Utara".to_string(),
            weather_locations: default_weather_locations(),
            weather_selected_location_id: String::new(),
            weather_remember_last_selection: true,
            prayer_city: "Bekasi".to_string(),
            water_goal_ml: 2400,
            lyrics_enabled: true,
            lyrics_auto_lookup: true,
            lyrics_prefer_synced: true,
            lyrics_auto_scroll: true,
            lyrics_font_size: 12,
            lyrics_offset_ms: 0,
            notch_scale: default_notch_scale(),
            minimal_notch: true,
            live_activity_pill: true,
            global_hotkey_enabled: true,
            show_mascot_in_notch: true,
            show_date_time: true,
            notch_style: default_classic(),
            floating_top_offset_px: default_floating_top_offset(),
            open_trigger: default_hover(),
            animation_speed: default_normal(),
            ring_mode: default_auto(),
            enabled_pages: default_enabled_pages(),
            launcher_page_migrated: true,
            show_notifications: true,
            show_message_preview: false,
            widget_left: default_widget_left(),
            widget_right: default_widget_right(),
            todo_remind_start: true,
            todo_remind_end: false,
            todo_snooze_min: default_todo_snooze(),
            week_starts_on: default_monday(),
            pomodoro_focus_min: default_pomo_focus(),
            pomodoro_short_break_min: default_pomo_short(),
            pomodoro_long_break_min: default_pomo_long(),
            water_reminders: true,
            water_bottle_ml: default_water_bottle(),
            prayer_reminder_at_time: true,
            prayer_reminder_before_10m: false,
            prayer_sound: false,
            prayer_pause_media: false,
            prayer_shift_min: 0,
            shelf_start_empty: false,
            shelf_native_dnd_enabled: true,
            clipboard_history_enabled: true,
            clipboard_max_items: default_clipboard_max(),
            clipboard_remember_restart: true,
            clipboard_private_mode: false,
            clipboard_skip_sensitive: true,
            clipboard_excluded_apps: String::new(),
            clipboard_retention_days: default_clipboard_retention_days(),
            default_media_source: String::new(),
            quick_capture_hotkey_enabled: true,
            hud_volume: true,
            hud_brightness: true,
            hud_caps_lock: true,
            hud_battery: true,
            hud_wifi: false,
            hud_bluetooth: false,
            voice_enabled: true,
            wake_word_enabled: false,
            wake_phrase: default_wake_phrase(),
            wake_sensitivity: default_wake_sensitivity(),
            clap_enabled: true,
            clap_mode: default_clap_mode(),
            clap_sensitivity: default_wake_sensitivity(),
            voice_id: default_voice_id(),
            voice_lang: default_auto(),
            voice_rate: default_voice_rate(),
            voice_volume: default_voice_volume(),
            voice_auto_speak: true,
            voice_mode: default_command(),
            voice_stt_provider: default_auto(),
            voice_privacy_mode: default_cloud_first(),
            voice_allow_local_gpu: false,
            voice_stt_profile: default_balanced(),
            voice_mic_device_id: String::new(),
            voice_noise_suppression: true,
            voice_custom_vocab: String::new(),
            voice_diagnostics: false,
            voice_miniskydive_enabled: false,
            voice_miniskydive_computer_use: false,
            voice_barge_in_enabled: true,
            voice_streaming_enabled: false,
            voice_early_execution_enabled: false,
            voice_silence_timeout_sec: default_voice_silence_timeout(),
            voice_game_mode_auto_pause: true,
            voice_game_mode_manual_override: false,
            voice_global_mute: false,
            game_mode_enabled: true,
            game_mode_auto_detect: true,
            game_mode_manual: false,
            game_mode_borderless_trigger: true,
            game_mode_presence: default_compact(),
            game_mode_notify_position: default_top_right(),
            game_mode_notify_duration_ms: default_game_notify_ms(),
            game_mode_notify_critical: true,
            game_mode_notify_messages: true,
            game_mode_notify_reminders: true,
            game_mode_notify_media: false,
            game_mode_voice_enabled: true,
            game_mode_voice_volume: default_game_voice_vol(),
            game_mode_apps: default_game_apps(),
            game_mode_exclusions: default_game_exclusions(),
            gpu_resource_policy: default_auto(),
            gpu_gaming_aware: true,
            gpu_idle_unload_sec: default_gpu_idle_unload(),
            adaptive_mode_enabled: true,
            focus_mode_auto_detect: true,
            focus_mode_suppress_low_notifications: true,
            activity_custom_rules: String::new(),
            adaptive_mode_override: default_auto(),
            adaptive_override_expires_sec: 0,
            smart_suggestions_enabled: true,
            notch_accent_preset: default_adaptive(),
            gaming_show_metrics_hud: true,
            focus_show_timer_indicator: true,
            notch_animation_intensity: default_balanced(),
            activity_tracking_enabled: true,
            activity_paused: false,
            activity_private_mode: false,
            activity_excluded_apps: String::new(),
            activity_idle_timeout_sec: default_idle_timeout(),
            activity_retention_days: default_retention_days(),
            activity_sync_enabled: false,
            activity_show_in_collapsed: false,
            activity_page_migrated: true,
            notch_locked: false,
            mascot_visibility: default_always(),
            mascot_personality: default_friendly(),
            mascot_reactions_enabled: true,
            mascot_idle_animations: true,
            mascot_milestones_enabled: true,
            mascot_welcome_enabled: true,
            mascot_welcome_delay_sec: default_welcome_delay_sec(),
            mascot_welcome_custom_greeting: String::new(),
            mascot_welcome_random: true,
            mascot_first_launch_seen: false,
            last_welcome_date: String::new(),
            mascot_bubble_enabled: true,
            mascot_typing_mode: default_animated(),
            mascot_typing_speed: default_normal(),
            mascot_bubble_duration_sec: default_bubble_duration_sec(),
            mascot_quiet_hours_enabled: false,
            mascot_quiet_start_hour: default_quiet_start(),
            mascot_quiet_end_hour: default_quiet_end(),
            mascot_break_reminders_enabled: true,
            mascot_break_global_min: default_break_global_min(),
            mascot_break_gaming_min: default_break_gaming_min(),
            mascot_break_focus_min: default_break_focus_min(),
            mascot_break_app_rules: String::new(),
            mascot_break_snooze_min: default_break_snooze_min(),
            mascot_break_gaming_mode: default_defer(),
            mascot_break_cooldown_min: default_break_cooldown_min(),
            mascot_hover_reactions: false,
            gaming_sample_interval_sec: default_gaming_sample_sec(),
            game_profiles: Vec::new(),
            permissions: DesktopPermissions::default(),
        }
    }
}

/// Canonical per-user Friday Desktop data directory (`%APPDATA%\friday-desktop` on Windows).
pub fn friday_app_data_dir() -> PathBuf {
    #[cfg(windows)]
    let base = std::env::var("APPDATA")
        .map(PathBuf::from)
        .unwrap_or_else(|_| PathBuf::from("."));
    #[cfg(not(windows))]
    let base = std::env::var("HOME")
        .map(|h| PathBuf::from(h).join(".config"))
        .unwrap_or_else(|_| PathBuf::from("."));

    base.join("friday-desktop")
}

fn config_file_path() -> PathBuf {
    friday_app_data_dir().join("settings.json")
}

pub fn load_settings() -> DesktopSettings {
    let path = config_file_path();
    let mut cfg = match fs::read_to_string(&path) {
        Ok(raw) => serde_json::from_str::<DesktopSettings>(raw.trim_start_matches('\u{feff}'))
            .unwrap_or_default(),
        Err(_) => return DesktopSettings::default(),
    };

    // One-time migration: replace legacy "aoi" tab with native "controls" & add "notifications"
    let mut migrated = false;
    if cfg.enabled_pages.iter().any(|p| p == "aoi") {
        cfg.enabled_pages.retain(|p| p != "aoi");
        if !cfg.enabled_pages.iter().any(|p| p == "controls") {
            let insert_at = cfg
                .enabled_pages
                .iter()
                .position(|p| p == "media")
                .map(|i| i + 1)
                .unwrap_or(0);
            cfg.enabled_pages.insert(insert_at, "controls".to_string());
        }
        if !cfg.enabled_pages.iter().any(|p| p == "notifications") {
            let insert_at = cfg
                .enabled_pages
                .iter()
                .position(|p| p == "todo")
                .map(|i| i + 1)
                .unwrap_or(cfg.enabled_pages.len());
            cfg.enabled_pages
                .insert(insert_at, "notifications".to_string());
        }
        migrated = true;
    }
    if !cfg.launcher_page_migrated {
        if !cfg.enabled_pages.iter().any(|p| p == "launcher") {
            let insert_at = cfg
                .enabled_pages
                .iter()
                .position(|p| p == "controls")
                .map(|i| i + 1)
                .unwrap_or(1.min(cfg.enabled_pages.len()));
            cfg.enabled_pages.insert(insert_at, "launcher".to_string());
        }
        cfg.launcher_page_migrated = true;
        migrated = true;
    }
    if !cfg.activity_page_migrated {
        if !cfg.enabled_pages.iter().any(|p| p == "activity") {
            let insert_at = cfg
                .enabled_pages
                .iter()
                .position(|p| p == "device")
                .map(|i| i + 1)
                .unwrap_or(cfg.enabled_pages.len());
            cfg.enabled_pages.insert(insert_at, "activity".to_string());
        }
        cfg.activity_page_migrated = true;
        migrated = true;
    }
    if cfg.weather_locations.is_empty() {
        cfg.weather_locations = default_weather_locations();
    } else if !cfg.weather_locations.iter().any(|l| l.is_primary) {
        if let Some(first) = cfg.weather_locations.first_mut() {
            first.is_primary = true;
        }
    }
    if migrated {
        let _ = save_settings(&cfg);
    }
    cfg
}

pub fn save_settings(settings: &DesktopSettings) -> Result<(), String> {
    let path = config_file_path();
    if let Some(parent) = path.parent() {
        fs::create_dir_all(parent).map_err(|e| e.to_string())?;
    }
    let json = serde_json::to_string_pretty(settings).map_err(|e| e.to_string())?;
    fs::write(&path, json).map_err(|e| e.to_string())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn default_weather_locations_set_home_primary_and_keep_workplace() {
        let cfg = DesktopSettings::default();
        assert_eq!(cfg.weather_locations.len(), 2);
        let home = &cfg.weather_locations[0];
        let work = &cfg.weather_locations[1];
        assert_eq!(home.id, "home");
        assert_eq!(home.label, "Home");
        assert!(home.is_primary);
        assert!(home.is_sensitive);
        assert!((home.latitude - (-6.2640)).abs() < 0.01);
        assert!((home.longitude - 107.1858).abs() < 0.01);
        assert_eq!(work.id, "workplace");
        assert_eq!(work.label, "Workplace");
        assert!(!work.is_primary);
        assert!((work.latitude - (-6.2650)).abs() < 0.01);
        assert!((work.longitude - 106.9790).abs() < 0.01);
    }

    #[test]
    fn legacy_settings_json_without_weather_locations_loads_defaults() {
        let minimal = serde_json::to_value(DesktopSettings::default()).unwrap();
        let mut obj = minimal.as_object().unwrap().clone();
        obj.remove("weatherLocations");
        obj.remove("weatherSelectedLocationId");
        obj.remove("weatherRememberLastSelection");
        let parsed: DesktopSettings = serde_json::from_value(serde_json::Value::Object(obj)).unwrap();
        assert_eq!(parsed.weather_locations.len(), 2);
        assert!(parsed.weather_locations[0].is_primary);
        assert_eq!(parsed.weather_locations[0].label, "Home");
        assert!(parsed.weather_remember_last_selection);
    }
}
