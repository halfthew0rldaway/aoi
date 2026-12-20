//! Centralized Window Layering & Game Mode State Machine for Friday Desktop.
//!
//! Single authoritative policy engine deciding:
//! - Persistent non-activating topmost visibility across normal/maximized desktop apps
//! - Automatic & manual Game Mode activation (known games, user-configured apps, borderless fullscreen)
//! - Productivity app exclusions (Antigravity, Chrome, Blender, VS Code, Explorer never trigger Game Mode)
//! - Exclusive fullscreen & Windows lock screen suppression (never fights Windows or secure desktop)
//! - Click-through lock & hover-expansion suppression during gameplay

use crate::settings::DesktopSettings;
use crate::win_native::{ForegroundEnvironment, ForegroundKind};
use serde::{Deserialize, Serialize};
use std::sync::Mutex;

const BUILTIN_GAME_EXES: &[&str] = &[
    "dota2.exe",
    "cs2.exe",
    "csgo.exe",
    "valorant-win64-shipping.exe",
    "league of legends.exe",
    "genshinimpact.exe",
    "starrail.exe",
    "zenlesszonezero.exe",
    "client-win64-shipping.exe",
    "eldenring.exe",
    "cyberpunk2077.exe",
    "gta5.exe",
    "r5apex.exe",
    "overwatch.exe",
    "minecraft.windows.exe",
    "fortniteclient-win64-shipping.exe",
    "rocketleague.exe",
    "tslgame.exe",
    "destiny2.exe",
    "helldivers2.exe",
    "bg3.exe",
    "bg3_dx11.exe",
    "osu!.exe",
    "terraria.exe",
    "factorio.exe",
    "palworld-win64-shipping.exe",
    "marvel-win64-shipping.exe",
    "deadlock.exe",
];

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
        }
    }
}

fn csv_contains_exe(csv: &str, exe_lower: &str) -> bool {
    if exe_lower.is_empty() || csv.trim().is_empty() {
        return false;
    }
    let stem = exe_lower.trim_end_matches(".exe");
    csv.split(|c| c == ',' || c == ';' || c == '\n')
        .map(|s| s.trim().to_lowercase())
        .filter(|s| !s.is_empty())
        .any(|entry| {
            let e_stem = entry.trim_end_matches(".exe");
            entry == exe_lower || e_stem == stem
        })
}

fn is_excluded_productivity_app(exe_lower: &str, user_exclusions: &str) -> bool {
    if exe_lower.is_empty() {
        return false;
    }
    PRODUCTIVITY_EXCLUSIONS.iter().any(|e| *e == exe_lower)
        || csv_contains_exe(user_exclusions, exe_lower)
}

fn is_known_game_app(exe_lower: &str, user_games: &str) -> bool {
    if exe_lower.is_empty() {
        return false;
    }
    BUILTIN_GAME_EXES.iter().any(|e| *e == exe_lower) || csv_contains_exe(user_games, exe_lower)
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
    let exe = env.exe_name.to_lowercase();
    let fg_kind_str = kind_to_str(&env.kind).to_string();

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
        };
    }

    // 2. Exclusive Direct3D Fullscreen -> suppress gracefully if hide_in_fullscreen is enabled,
    //    UNLESS user chose "compact" Game Mode presence for a borderless-capable game (Windows Flip Model
    //    reports QUNS_RUNNING_D3D_FULL_SCREEN even for Borderless Windowed Dota 2 / DX11 / Vulkan games).
    let allow_compact_over_d3d = settings.game_mode_enabled
        && settings.game_mode_presence == "compact"
        && is_known_game_app(&exe, &settings.game_mode_apps);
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
        };
    }

    // 3. Determine Game Mode (Manual override OR Automatic detection)
    let mut game_active = false;
    let mut reason: Option<String> = None;

    if settings.game_mode_manual {
        game_active = true;
        reason = Some("Manual Game Mode".to_string());
    } else if settings.game_mode_enabled && settings.game_mode_auto_detect && !env.is_friday_self {
        let excluded = is_excluded_productivity_app(&exe, &settings.game_mode_exclusions);
        if !excluded {
            if is_known_game_app(&exe, &settings.game_mode_apps) {
                game_active = true;
                reason = Some(format!("Detected game ({exe})"));
            } else if env.kind == ForegroundKind::BorderlessFullscreen
                && settings.game_mode_borderless_trigger
            {
                game_active = true;
                reason = Some(format!(
                    "Borderless Fullscreen{}",
                    if exe.is_empty() { String::new() } else { format!(" ({exe})") }
                ));
            }
        }
    }

    if game_active {
        let presence = if settings.game_mode_presence == "compact" {
            "compact"
        } else {
            "quiet"
        };
        // In quiet presence, hide window at rest unless a notification/voice toast or explicit Alt+Space summon is active
        let visible = explicitly_summoned
            || transient_activity_active
            || presence == "compact";

        return OverlayPolicyState {
            mode: "game_mode".to_string(),
            game_mode_active: true,
            game_mode_manual: settings.game_mode_manual,
            game_mode_reason: reason,
            foreground_kind: fg_kind_str,
            foreground_exe: exe,
            allow_hover_expand: explicitly_summoned,
            click_through_locked: !explicitly_summoned,
            island_visible: visible,
            presence: presence.to_string(),
            explicitly_summoned,
        };
    }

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
    }
}

pub struct OverlayController {
    pub state: Mutex<OverlayPolicyState>,
    pub explicitly_summoned: Mutex<bool>,
    pub transient_activity: Mutex<bool>,
    pub user_hidden: Mutex<bool>,
}

impl OverlayController {
    pub fn new() -> Self {
        Self {
            state: Mutex::new(OverlayPolicyState::default()),
            explicitly_summoned: Mutex::new(false),
            transient_activity: Mutex::new(false),
            user_hidden: Mutex::new(false),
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
        let summoned = *self.explicitly_summoned.lock().unwrap();
        let transient = *self.transient_activity.lock().unwrap();
        let next = evaluate_overlay_policy(env, settings, summoned, pinned_open, transient);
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
}
