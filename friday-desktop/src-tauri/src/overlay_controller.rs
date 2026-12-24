//! Centralized Window Layering & Game Mode State Machine for Friday Desktop.
//!
//! Single authoritative policy engine deciding:
//! - Persistent non-activating topmost visibility across normal/maximized desktop apps
//! - Automatic & manual Game Mode activation (known games, user-configured apps, borderless fullscreen)
//! - Productivity app exclusions (Antigravity, Chrome, Blender, VS Code, Explorer never trigger Game Mode)
//! - Exclusive fullscreen & Windows lock screen suppression (never fights Windows or secure desktop)
//! - Click-through lock & hover-expansion suppression during gameplay

use crate::activity_classifier::{
    classify_activity, csv_contains_exe, is_known_game_exe, resolve_manual_override,
    ActivityCategory, ActivityStabilizer,
};
use crate::settings::DesktopSettings;
use crate::win_native::{ForegroundEnvironment, ForegroundKind};
use serde::{Deserialize, Serialize};
use std::sync::Mutex;
use std::time::{Instant, SystemTime, UNIX_EPOCH};

const PRODUCTIVITY_EXCLUSIONS: &[&str] = &[
    "chrome.exe",
    "msedge.exe",
    "firefox.exe",
    "brave.exe",
    "opera.exe",
    "arc.exe",
    "antigravity.exe",
    "code.exe",
    "cursor.exe",
    "windsurf.exe",
    "blender.exe",
    "explorer.exe",
    "windowsterminal.exe",
    "powershell.exe",
    "pwsh.exe",
    "spotify.exe",
    "discord.exe",
    "notion.exe",
    "figma.exe",
    "obs64.exe",
    "friday-desktop.exe",
];

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq)]
#[serde(rename_all = "camelCase")]
pub struct OverlayPolicyState {
    pub mode: String, // "desktop" | "game_mode" | "suppressed_fullscreen" | "suppressed_lock_screen"
    pub game_mode_active: bool,
    pub game_mode_manual: bool,
    pub game_mode_reason: Option<String>,
    pub foreground_kind: String,
    pub foreground_exe: String,
    pub allow_hover_expand: bool,
    pub click_through_locked: bool,
    pub island_visible: bool,
    pub presence: String, // "normal" | "compact" | "quiet" | "hidden"
    pub explicitly_summoned: bool,
    #[serde(default = "default_idle_mode")]
    pub active_mode: String, // "idle" | "gaming" | "focus" | "media"
    #[serde(default = "default_unknown_cat")]
    pub activity_category: String,
    #[serde(default = "default_low_conf")]
    pub activity_confidence: String,
    #[serde(default)]
    pub app_display_name: String,
    #[serde(default = "default_auto_override")]
    pub mode_override: String,
    #[serde(default)]
    pub override_expires_sec: u64,
    #[serde(default)]
    pub suggested_mode: Option<String>,
    #[serde(default)]
    pub suggested_reason: Option<String>,
}

fn default_idle_mode() -> String {
    "idle".to_string()
}
fn default_unknown_cat() -> String {
    "unknown".to_string()
}
fn default_low_conf() -> String {
    "low".to_string()
}
fn default_auto_override() -> String {
    "auto".to_string()
}

impl Default for OverlayPolicyState {
    fn default() -> Self {
        Self {
            mode: "desktop".to_string(),
            game_mode_active: false,
            game_mode_manual: false,
            game_mode_reason: None,
            foreground_kind: "desktop".to_string(),
            foreground_exe: String::new(),
            allow_hover_expand: true,
            click_through_locked: false,
            island_visible: true,
            presence: "normal".to_string(),
            explicitly_summoned: false,
            active_mode: default_idle_mode(),
            activity_category: default_unknown_cat(),
            activity_confidence: default_low_conf(),
            app_display_name: String::new(),
            mode_override: default_auto_override(),
            override_expires_sec: 0,
            suggested_mode: None,
            suggested_reason: None,
        }
    }
}

fn current_epoch_sec() -> u64 {
    SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map(|d| d.as_secs())
        .unwrap_or(0)
}

fn is_excluded_productivity_app(exe_lower: &str, user_exclusions: &str) -> bool {
    if exe_lower.is_empty() {
        return false;
    }
    PRODUCTIVITY_EXCLUSIONS.iter().any(|e| *e == exe_lower)
        || csv_contains_exe(user_exclusions, exe_lower)
}

fn is_known_game_app(exe_lower: &str, user_games: &str, custom_rules: &str) -> bool {
    is_known_game_exe(exe_lower, user_games, custom_rules)
}

fn kind_to_str(kind: &ForegroundKind) -> &'static str {
    match kind {
        ForegroundKind::Desktop => "desktop",
        ForegroundKind::NormalApp => "normal_app",
        ForegroundKind::MaximizedApp => "maximized_app",
        ForegroundKind::BorderlessFullscreen => "borderless_fullscreen",
        ForegroundKind::ExclusiveFullscreen => "exclusive_fullscreen",
        ForegroundKind::LockScreen => "lock_screen",
    }
}

/// Pure, deterministic policy evaluator for the centralized overlay state machine.
pub fn evaluate_overlay_policy(
    env: &ForegroundEnvironment,
    settings: &DesktopSettings,
    explicitly_summoned: bool,
    pinned_open: bool,
    transient_activity_active: bool,
) -> OverlayPolicyState {
    evaluate_overlay_policy_at(
        env,
        settings,
        explicitly_summoned,
        pinned_open,
        transient_activity_active,
        current_epoch_sec(),
    )
}

pub fn evaluate_overlay_policy_at(
    env: &ForegroundEnvironment,
    settings: &DesktopSettings,
    explicitly_summoned: bool,
    pinned_open: bool,
    transient_activity_active: bool,
    now_sec: u64,
) -> OverlayPolicyState {
    let exe = env.exe_name.to_lowercase();
    let fg_kind_str = kind_to_str(&env.kind).to_string();
    let cls = classify_activity(
        &exe,
        &env.kind,
        &settings.game_mode_apps,
        &settings.activity_custom_rules,
    );
    let activity_category = cls.category.as_str().to_string();
    let activity_confidence = cls.confidence.as_str().to_string();
    let app_display_name = if env.is_friday_self {
        "Friday".to_string()
    } else {
        cls.display_name.clone()
    };

    let active_override = if settings.game_mode_manual {
        Some("gaming")
    } else {
        resolve_manual_override(
            &settings.adaptive_mode_override,
            settings.adaptive_override_expires_sec,
            now_sec,
        )
    };
    let mode_override = active_override.unwrap_or("auto").to_string();
    let override_expires_sec = if active_override.is_some() && !settings.game_mode_manual {
        settings.adaptive_override_expires_sec
    } else {
        0
    };

    // 1. Windows Lock Screen / Secure Desktop -> ALWAYS hidden, never interfere!
    if env.kind == ForegroundKind::LockScreen {
        return OverlayPolicyState {
            mode: "suppressed_lock_screen".to_string(),
            game_mode_active: false,
            game_mode_manual: settings.game_mode_manual,
            game_mode_reason: Some("Lock Screen".to_string()),
            foreground_kind: fg_kind_str,
            foreground_exe: exe,
            allow_hover_expand: false,
            click_through_locked: true,
            island_visible: false,
            presence: "hidden".to_string(),
            explicitly_summoned: false,
            active_mode: "idle".to_string(),
            activity_category,
            activity_confidence,
            app_display_name,
            mode_override,
            override_expires_sec,
            suggested_mode: None,
            suggested_reason: None,
        };
    }

    // 2. Exclusive Direct3D Fullscreen -> suppress gracefully if hide_in_fullscreen is enabled,
    //    UNLESS user chose "compact" Game Mode presence for a borderless-capable game (Windows Flip Model
    //    reports QUNS_RUNNING_D3D_FULL_SCREEN even for Borderless Windowed Dota 2 / DX11 / Vulkan games).
    let allow_compact_over_d3d = settings.game_mode_enabled
        && settings.game_mode_presence == "compact"
        && is_known_game_app(&exe, &settings.game_mode_apps, &settings.activity_custom_rules);
    if env.kind == ForegroundKind::ExclusiveFullscreen
        && settings.hide_in_fullscreen
        && !pinned_open
        && !allow_compact_over_d3d
    {
        return OverlayPolicyState {
            mode: "suppressed_fullscreen".to_string(),
            game_mode_active: true,
            game_mode_manual: settings.game_mode_manual,
            game_mode_reason: Some(format!(
                "Exclusive Fullscreen{}",
                if exe.is_empty() { String::new() } else { format!(" ({exe})") }
            )),
            foreground_kind: fg_kind_str,
            foreground_exe: exe,
            allow_hover_expand: false,
            click_through_locked: true,
            island_visible: false,
            presence: "hidden".to_string(),
            explicitly_summoned: false,
            active_mode: "gaming".to_string(),
            activity_category,
            activity_confidence,
            app_display_name,
            mode_override,
            override_expires_sec,
            suggested_mode: None,
            suggested_reason: None,
        };
    }

    // 3. Determine Game Mode (Manual override OR Automatic detection)
    let mut game_active = false;
    let mut reason: Option<String> = None;
    let mut suggested_mode: Option<String> = None;
    let mut suggested_reason: Option<String> = None;

    if active_override == Some("gaming") {
        game_active = true;
        reason = Some("Manual Game Mode".to_string());
    } else if active_override.is_none()
        && settings.game_mode_enabled
        && settings.game_mode_auto_detect
        && !env.is_friday_self
    {
        let excluded = is_excluded_productivity_app(&exe, &settings.game_mode_exclusions);
        if !excluded {
            if is_known_game_app(&exe, &settings.game_mode_apps, &settings.activity_custom_rules) {
                game_active = true;
                reason = Some(format!(
                    "Detected game ({})",
                    if app_display_name.is_empty() { &exe } else { &app_display_name }
                ));
            } else if env.kind == ForegroundKind::BorderlessFullscreen
                && settings.game_mode_borderless_trigger
                && cls.category == ActivityCategory::Unknown
            {
                // Do not assume every borderless fullscreen app is a game — suggest Game Mode instead.
                suggested_mode = Some("gaming".to_string());
                suggested_reason = Some(if app_display_name.is_empty() {
                    "Fullscreen app detected — switch to Game Mode?".to_string()
                } else {
                    format!("{app_display_name} is fullscreen — switch to Game Mode?")
                });
            }
        }
    }

    if game_active {
        let presence = if settings.game_mode_presence == "compact" {
            "compact"
        } else {
            "quiet"
        };
        let visible = explicitly_summoned || transient_activity_active || presence == "compact";

        return OverlayPolicyState {
            mode: "game_mode".to_string(),
            game_mode_active: true,
            game_mode_manual: settings.game_mode_manual || active_override == Some("gaming"),
            game_mode_reason: reason,
            foreground_kind: fg_kind_str,
            foreground_exe: exe,
            allow_hover_expand: explicitly_summoned,
            click_through_locked: !explicitly_summoned,
            island_visible: visible,
            presence: presence.to_string(),
            explicitly_summoned,
            active_mode: "gaming".to_string(),
            activity_category: if cls.category == ActivityCategory::Unknown {
                "gaming".to_string()
            } else {
                activity_category
            },
            activity_confidence,
            app_display_name,
            mode_override,
            override_expires_sec,
            suggested_mode: None,
            suggested_reason: None,
        };
    }

    // Determine adaptive mode ("focus" | "media" | "idle") for non-gaming desktop states.
    let active_mode = if let Some(ov) = active_override {
        ov.to_string()
    } else if !settings.adaptive_mode_enabled || env.is_friday_self {
        "idle".to_string()
    } else {
        match cls.category.default_mode() {
            "focus" if settings.focus_mode_auto_detect => "focus".to_string(),
            "focus" => {
                if suggested_mode.is_none() && !app_display_name.is_empty() {
                    suggested_mode = Some("focus".to_string());
                    suggested_reason = Some(format!("Working in {app_display_name} — turn on Focus Mode?"));
                }
                "idle".to_string()
            }
            "media" => "media".to_string(),
            _ => "idle".to_string(),
        }
    };

    // 4. User-locked Notch mode -> stays visible as compact pill, never pops up or intercepts clicks
    if settings.notch_locked {
        return OverlayPolicyState {
            mode: "desktop".to_string(),
            game_mode_active: false,
            game_mode_manual: false,
            game_mode_reason: Some("Notch Locked".to_string()),
            foreground_kind: fg_kind_str,
            foreground_exe: exe,
            allow_hover_expand: false,
            click_through_locked: true,
            island_visible: true,
            presence: "compact".to_string(),
            explicitly_summoned: false,
            active_mode,
            activity_category,
            activity_confidence,
            app_display_name,
            mode_override,
            override_expires_sec,
            suggested_mode: None,
            suggested_reason: None,
        };
    }

    // 5. Normal persistent desktop companion mode (Desktop, NormalApp, MaximizedApp like Chrome/Antigravity/Blender)
    OverlayPolicyState {
        mode: "desktop".to_string(),
        game_mode_active: false,
        game_mode_manual: false,
        game_mode_reason: None,
        foreground_kind: fg_kind_str,
        foreground_exe: exe,
        allow_hover_expand: true,
        click_through_locked: false,
        island_visible: true,
        presence: "normal".to_string(),
        explicitly_summoned,
        active_mode,
        activity_category,
        activity_confidence,
        app_display_name,
        mode_override,
        override_expires_sec,
        suggested_mode,
        suggested_reason,
    }
}

pub struct OverlayController {
    pub state: Mutex<OverlayPolicyState>,
    pub explicitly_summoned: Mutex<bool>,
    pub transient_activity: Mutex<bool>,
    pub user_hidden: Mutex<bool>,
    stabilizer: Mutex<ActivityStabilizer>,
    last_override: Mutex<String>,
    origin: Instant,
}

impl OverlayController {
    pub fn new() -> Self {
        Self {
            state: Mutex::new(OverlayPolicyState::default()),
            explicitly_summoned: Mutex::new(false),
            transient_activity: Mutex::new(false),
            user_hidden: Mutex::new(false),
            stabilizer: Mutex::new(ActivityStabilizer::new(1500, 2)),
            last_override: Mutex::new("auto".to_string()),
            origin: Instant::now(),
        }
    }

    pub fn get_state(&self) -> OverlayPolicyState {
        self.state.lock().unwrap().clone()
    }

    pub fn set_explicitly_summoned(&self, summoned: bool) {
        *self.explicitly_summoned.lock().unwrap() = summoned;
    }

    pub fn set_transient_activity(&self, active: bool) {
        *self.transient_activity.lock().unwrap() = active;
    }

    pub fn set_user_hidden(&self, hidden: bool) {
        *self.user_hidden.lock().unwrap() = hidden;
    }

    pub fn is_user_hidden(&self) -> bool {
        *self.user_hidden.lock().unwrap()
    }

    pub fn evaluate_and_update(
        &self,
        env: &ForegroundEnvironment,
        settings: &DesktopSettings,
        pinned_open: bool,
    ) -> (OverlayPolicyState, bool) {
        self.evaluate_and_update_with_name(env, settings, pinned_open, None)
    }

    pub fn evaluate_and_update_with_name(
        &self,
        env: &ForegroundEnvironment,
        settings: &DesktopSettings,
        pinned_open: bool,
        resolved_display_name: Option<&str>,
    ) -> (OverlayPolicyState, bool) {
        let summoned = *self.explicitly_summoned.lock().unwrap();
        let transient = *self.transient_activity.lock().unwrap();
        let mut next = evaluate_overlay_policy(env, settings, summoned, pinned_open, transient);
        if let Some(name) = resolved_display_name {
            let clean = name.trim();
            if !clean.is_empty() && !env.is_friday_self {
                next.app_display_name = clean.to_string();
            }
        }

        let now_ms = self.origin.elapsed().as_millis() as u64;
        let mut prev_override = self.last_override.lock().unwrap();
        let override_changed = *prev_override != next.mode_override;
        *prev_override = next.mode_override.clone();
        drop(prev_override);

        let immediate = env.kind == ForegroundKind::LockScreen
            || next.mode == "suppressed_fullscreen"
            || override_changed
            || next.game_mode_manual;
        let stable_mode = self
            .stabilizer
            .lock()
            .unwrap()
            .update(&next.active_mode, now_ms, immediate);
        if stable_mode != next.active_mode && !immediate {
            // Preserve prior active_mode during brief Alt+Tab hysteresis window to avoid flashing themes
            let prev_state = self.state.lock().unwrap();
            next.active_mode = stable_mode;
            next.mode = prev_state.mode.clone();
            next.game_mode_active = prev_state.game_mode_active;
            next.game_mode_reason = prev_state.game_mode_reason.clone();
            next.allow_hover_expand = prev_state.allow_hover_expand;
            next.click_through_locked = prev_state.click_through_locked;
            next.island_visible = prev_state.island_visible;
            next.presence = prev_state.presence.clone();
        }

        let mut guard = self.state.lock().unwrap();
        let changed = *guard != next;
        *guard = next.clone();
        (next, changed)
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn mk_env(kind: ForegroundKind, exe: &str) -> ForegroundEnvironment {
        ForegroundEnvironment {
            kind,
            exe_name: exe.to_string(),
            window_title: String::new(),
            is_friday_self: false,
        }
    }

    #[test]
    fn maximized_productivity_apps_stay_in_normal_desktop_mode() {
        let cfg = DesktopSettings::default();
        for exe in ["chrome.exe", "antigravity.exe", "blender.exe", "explorer.exe"] {
            let st = evaluate_overlay_policy(&mk_env(ForegroundKind::MaximizedApp, exe), &cfg, false, false, false);
            assert_eq!(st.mode, "desktop", "Failed for {exe}");
            assert!(!st.game_mode_active);
            assert!(st.island_visible);
            assert!(st.allow_hover_expand);
            assert!(!st.click_through_locked);
        }
    }

    #[test]
    fn dota2_windowed_and_borderless_activate_game_mode_and_lock_click_through() {
        let cfg = DesktopSettings::default();
        for kind in [ForegroundKind::NormalApp, ForegroundKind::BorderlessFullscreen] {
            let st = evaluate_overlay_policy(&mk_env(kind, "dota2.exe"), &cfg, false, false, false);
            assert_eq!(st.mode, "game_mode");
            assert!(st.game_mode_active);
            assert!(!st.allow_hover_expand);
            assert!(st.click_through_locked);
        }
    }

    #[test]
    fn switching_from_game_back_to_chrome_recovers_desktop_mode() {
        let cfg = DesktopSettings::default();
        let in_game = evaluate_overlay_policy(&mk_env(ForegroundKind::BorderlessFullscreen, "dota2.exe"), &cfg, false, false, false);
        assert!(in_game.game_mode_active);
        let in_chrome = evaluate_overlay_policy(&mk_env(ForegroundKind::MaximizedApp, "chrome.exe"), &cfg, false, false, false);
        assert!(!in_chrome.game_mode_active);
        assert!(in_chrome.allow_hover_expand);
    }

    #[test]
    fn exclusive_fullscreen_and_lock_screen_suppress_island() {
        // Default "compact" presence keeps the click-through notch visible over borderless/Flip-Model Dota 2
        let cfg = DesktopSettings::default();
        let compact_dota = evaluate_overlay_policy(&mk_env(ForegroundKind::ExclusiveFullscreen, "dota2.exe"), &cfg, false, false, false);
        assert_eq!(compact_dota.mode, "game_mode");
        assert!(compact_dota.island_visible);
        assert!(compact_dota.click_through_locked);

        // Explicit "quiet" presence suppresses exclusive fullscreen
        let mut quiet_cfg = DesktopSettings::default();
        quiet_cfg.game_mode_presence = "quiet".to_string();
        let fs = evaluate_overlay_policy(&mk_env(ForegroundKind::ExclusiveFullscreen, "dota2.exe"), &quiet_cfg, false, false, false);
        assert_eq!(fs.mode, "suppressed_fullscreen");
        assert!(!fs.island_visible);

        let lock = evaluate_overlay_policy(&mk_env(ForegroundKind::LockScreen, "lockapp.exe"), &cfg, true, true, true);
        assert_eq!(lock.mode, "suppressed_lock_screen");
        assert!(!lock.island_visible);
        assert!(lock.click_through_locked);
    }

    #[test]
    fn notch_locked_prevents_hover_expand_and_locks_click_through() {
        let mut cfg = DesktopSettings::default();
        cfg.notch_locked = true;
        let state = evaluate_overlay_policy(&mk_env(ForegroundKind::MaximizedApp, "chrome.exe"), &cfg, false, false, false);
        assert_eq!(state.mode, "desktop");
        assert!(state.island_visible);
        assert!(!state.allow_hover_expand);
        assert!(state.click_through_locked);
        assert_eq!(state.presence, "compact");
    }

    #[test]
    fn manual_game_mode_allows_explicit_summon_and_transient_notifications() {
        let mut cfg = DesktopSettings::default();
        cfg.game_mode_manual = true;
        cfg.game_mode_presence = "quiet".to_string();

        let idle = evaluate_overlay_policy(&mk_env(ForegroundKind::Desktop, ""), &cfg, false, false, false);
        assert!(idle.game_mode_active);
        assert!(!idle.island_visible);
        assert!(idle.click_through_locked);

        let notif = evaluate_overlay_policy(&mk_env(ForegroundKind::Desktop, ""), &cfg, false, false, true);
        assert!(notif.island_visible);
        assert!(notif.click_through_locked);

        let summoned = evaluate_overlay_policy(&mk_env(ForegroundKind::Desktop, ""), &cfg, true, false, false);
        assert!(summoned.island_visible);
        assert!(summoned.allow_hover_expand);
        assert!(!summoned.click_through_locked);
    }

    #[test]
    fn focus_auto_detect_and_non_game_fullscreen_suggestion() {
        let cfg = DesktopSettings::default();
        let ide = evaluate_overlay_policy_at(&mk_env(ForegroundKind::MaximizedApp, "code.exe"), &cfg, false, false, false, 1000);
        assert_eq!(ide.active_mode, "focus");
        assert_eq!(ide.activity_category, "development");
        assert_eq!(ide.app_display_name, "VS Code");
        assert!(!ide.game_mode_active);

        let spotify = evaluate_overlay_policy_at(&mk_env(ForegroundKind::NormalApp, "spotify.exe"), &cfg, false, false, false, 1000);
        assert_eq!(spotify.active_mode, "media");

        let unknown_fs = evaluate_overlay_policy_at(&mk_env(ForegroundKind::BorderlessFullscreen, "slides_viewer.exe"), &cfg, false, false, false, 1000);
        assert!(!unknown_fs.game_mode_active);
        assert_eq!(unknown_fs.active_mode, "idle");
        assert_eq!(unknown_fs.activity_category, "unknown");
        assert_eq!(unknown_fs.suggested_mode.as_deref(), Some("gaming"));
    }

    #[test]
    fn adaptive_mode_override_expires_back_to_auto() {
        let mut cfg = DesktopSettings::default();
        cfg.adaptive_mode_override = "focus".to_string();
        cfg.adaptive_override_expires_sec = 2000;

        let active = evaluate_overlay_policy_at(&mk_env(ForegroundKind::NormalApp, "spotify.exe"), &cfg, false, false, false, 1500);
        assert_eq!(active.active_mode, "focus");
        assert_eq!(active.mode_override, "focus");
        assert_eq!(active.override_expires_sec, 2000);

        let expired = evaluate_overlay_policy_at(&mk_env(ForegroundKind::NormalApp, "spotify.exe"), &cfg, false, false, false, 2000);
        assert_eq!(expired.active_mode, "media");
        assert_eq!(expired.mode_override, "auto");
        assert_eq!(expired.override_expires_sec, 0);
    }

    #[test]
    fn focus_auto_detect_off_suggests_focus_instead_of_switching() {
        let mut cfg = DesktopSettings::default();
        cfg.focus_mode_auto_detect = false;
        let ide = evaluate_overlay_policy_at(&mk_env(ForegroundKind::MaximizedApp, "code.exe"), &cfg, false, false, false, 1000);
        assert_eq!(ide.active_mode, "idle");
        assert_eq!(ide.suggested_mode.as_deref(), Some("focus"));
    }
}
