//! Single-source-of-truth canonical state normalization & tray projection.
//!
//! Ensures every surface (Notch UI, System Tray native check items, Settings window,
//! global hotkeys, and background override expiration) agrees on one revisioned snapshot.

use crate::overlay_controller::OverlayPolicyState;
use crate::settings::DesktopSettings;
use serde::{Deserialize, Serialize};
use std::time::{SystemTime, UNIX_EPOCH};

pub fn current_epoch_sec() -> u64 {
    SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map(|d| d.as_secs())
        .unwrap_or(0)
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct CanonicalDesktopSnapshot {
    pub revision: u64,
    pub settings: DesktopSettings,
    pub overlay: OverlayPolicyState,
    pub user_hidden: bool,
    pub pinned_open: bool,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct TrayCheckProjection {
    pub show_island: bool,
    pub lock_notch: bool,
    pub mode_auto: bool,
    pub mode_focus: bool,
    pub mode_game: bool,
    pub mode_media: bool,
    pub activity_pause: bool,
    pub activity_private: bool,
    pub voice_mic: bool,
    pub wake_word: bool,
    pub tooltip: String,
}

/// Normalizes cross-field invariants so conflicting states (e.g. `game_mode_manual=true`
/// while `adaptive_mode_override="focus"`, or expired override left persisted) cannot exist.
pub fn normalize_canonical_invariants(
    cfg: &mut DesktopSettings,
    pinned_open: &mut bool,
    now_sec: u64,
) -> bool {
    let mut changed = false;

    // 1. Expire timed manual overrides back to Auto.
    let norm_override = cfg.adaptive_mode_override.trim().to_lowercase();
    let valid_override = match norm_override.as_str() {
        "gaming" | "focus" | "media" | "idle" => norm_override.as_str(),
        _ => "auto",
    };
    if cfg.adaptive_mode_override != valid_override {
        cfg.adaptive_mode_override = valid_override.to_string();
        changed = true;
    }

    if cfg.adaptive_mode_override != "auto"
        && cfg.adaptive_override_expires_sec > 0
        && now_sec >= cfg.adaptive_override_expires_sec
    {
        cfg.adaptive_mode_override = "auto".to_string();
        cfg.adaptive_override_expires_sec = 0;
        cfg.game_mode_manual = false;
        changed = true;
    }

    // 2. Keep `game_mode_manual` and `adaptive_mode_override == "gaming"` strictly synchronized.
    if cfg.game_mode_manual && cfg.adaptive_mode_override != "gaming" {
        cfg.adaptive_mode_override = "gaming".to_string();
        cfg.adaptive_override_expires_sec = 0;
        changed = true;
    } else if !cfg.game_mode_manual && cfg.adaptive_mode_override == "gaming" {
        cfg.game_mode_manual = true;
        changed = true;
    }

    // 3. Interaction Lock closes pin state (cannot be simultaneously pinned open & click-through locked).
    if cfg.notch_locked && *pinned_open {
        *pinned_open = false;
        changed = true;
    }

    // 4. Wake word requires microphone permission.
    if !cfg.permissions.microphone && cfg.wake_word_enabled {
        cfg.wake_word_enabled = false;
        changed = true;
    }

    changed
}

/// Pure projection from canonical desktop state to native System Tray checkboxes & tooltip.
pub fn derive_tray_projection(snapshot: &CanonicalDesktopSnapshot) -> TrayCheckProjection {
    let cfg = &snapshot.settings;
    let ov = &snapshot.overlay;
    let active_override = if cfg.game_mode_manual {
        "gaming"
    } else {
        cfg.adaptive_mode_override.as_str()
    };

    let mode_label = match ov.active_mode.as_str() {
        "gaming" => "Game Mode",
        "focus" => "Focus Mode",
        "media" => "Media Mode",
        _ => "Companion",
    };
    let mut tags = Vec::new();
    if cfg.notch_locked {
        tags.push("Locked");
    }
    if snapshot.user_hidden {
        tags.push("Hidden");
    } else if cfg.activity_private_mode {
        tags.push("Private");
    } else if cfg.activity_paused {
        tags.push("Activity Paused");
    }
    let suffix = if tags.is_empty() {
        String::new()
    } else {
        format!(" · {}", tags.join(", "))
    };

    TrayCheckProjection {
        show_island: !snapshot.user_hidden,
        lock_notch: cfg.notch_locked,
        mode_auto: active_override == "auto",
        mode_focus: active_override == "focus",
        mode_game: active_override == "gaming",
        mode_media: active_override == "media",
        activity_pause: cfg.activity_paused,
        activity_private: cfg.activity_private_mode,
        voice_mic: cfg.permissions.microphone,
        wake_word: cfg.wake_word_enabled,
        tooltip: format!("Friday Desktop — {mode_label}{suffix}"),
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn mk_snap(cfg: DesktopSettings, user_hidden: bool, active_mode: &str) -> CanonicalDesktopSnapshot {
        let mut ov = OverlayPolicyState::default();
        ov.active_mode = active_mode.to_string();
        CanonicalDesktopSnapshot {
            revision: 1,
            settings: cfg,
            overlay: ov,
            user_hidden,
            pinned_open: false,
        }
    }

    #[test]
    fn tray_and_settings_invariants_sync_game_focus_auto_and_lock() {
        let mut cfg = DesktopSettings::default();
        let mut pinned = true;

        // Turning Game Mode ON via legacy flag aligns override -> gaming
        cfg.game_mode_manual = true;
        cfg.notch_locked = true;
        normalize_canonical_invariants(&mut cfg, &mut pinned, 1000);
        assert_eq!(cfg.adaptive_mode_override, "gaming");
        assert!(!pinned);
        let p = derive_tray_projection(&mk_snap(cfg.clone(), false, "gaming"));
        assert!(p.mode_game);
        assert!(!p.mode_auto);
        assert!(p.lock_notch);
        assert!(p.tooltip.contains("Game Mode"));
        assert!(p.tooltip.contains("Locked"));

        // Clearing game_mode_manual resets override back to auto cleanly
        cfg.game_mode_manual = false;
        cfg.adaptive_mode_override = "auto".to_string();
        cfg.notch_locked = false;
        normalize_canonical_invariants(&mut cfg, &mut pinned, 1000);
        let p2 = derive_tray_projection(&mk_snap(cfg.clone(), false, "idle"));
        assert!(p2.mode_auto);
        assert!(!p2.mode_game);
        assert!(!p2.lock_notch);
    }

    #[test]
    fn expired_override_clears_to_auto_and_mic_off_disables_wake_word() {
        let mut cfg = DesktopSettings::default();
        let mut pinned = false;
        cfg.adaptive_mode_override = "focus".to_string();
        cfg.adaptive_override_expires_sec = 2000;
        cfg.permissions.microphone = false;
        cfg.wake_word_enabled = true;

        let changed = normalize_canonical_invariants(&mut cfg, &mut pinned, 2000);
        assert!(changed);
        assert_eq!(cfg.adaptive_mode_override, "auto");
        assert_eq!(cfg.adaptive_override_expires_sec, 0);
        assert!(!cfg.wake_word_enabled);
        let p = derive_tray_projection(&mk_snap(cfg, true, "idle"));
        assert!(p.mode_auto);
        assert!(!p.show_island);
        assert!(!p.wake_word);
        assert!(p.tooltip.contains("Hidden"));
    }

    #[test]
    fn rapid_mode_transitions_never_leave_stale_dual_flags() {
        let mut cfg = DesktopSettings::default();
        let mut pinned = false;
        cfg.adaptive_mode_override = "focus".to_string();
        cfg.game_mode_manual = true;
        normalize_canonical_invariants(&mut cfg, &mut pinned, 1000);
        assert_eq!(cfg.adaptive_mode_override, "gaming");
        assert!(cfg.game_mode_manual);

        cfg.game_mode_manual = false;
        cfg.adaptive_mode_override = "media".to_string();
        normalize_canonical_invariants(&mut cfg, &mut pinned, 1000);
        let p = derive_tray_projection(&mk_snap(cfg, false, "media"));
        assert!(p.mode_media);
        assert!(!p.mode_game);
        assert!(!p.mode_auto);
    }
}
