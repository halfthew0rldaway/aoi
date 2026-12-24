//! Privacy-safe local activity classifier for Friday Notch.
//!
//! Classifies the foreground application strictly from its executable filename
//! (`exe_name`). Never reads, stores, or emits window titles, screenshots,
//! keystrokes, or document contents.

use crate::win_native::ForegroundKind;
use serde::{Deserialize, Serialize};

pub const BUILTIN_GAME_EXES: &[&str] = &[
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

#[derive(Debug, Clone, Copy, Serialize, Deserialize, PartialEq, Eq)]
#[serde(rename_all = "snake_case")]
pub enum ActivityCategory {
    Gaming,
    Development,
    Writing,
    Research,
    Creative,
    Communication,
    Media,
    General,
    Unknown,
}

impl ActivityCategory {
    pub fn as_str(&self) -> &'static str {
        match self {
            Self::Gaming => "gaming",
            Self::Development => "development",
            Self::Writing => "writing",
            Self::Research => "research",
            Self::Creative => "creative",
            Self::Communication => "communication",
            Self::Media => "media",
            Self::General => "general",
            Self::Unknown => "unknown",
        }
    }

    pub fn from_label(raw: &str) -> Option<Self> {
        match raw.trim().to_lowercase().as_str() {
            "gaming" | "game" => Some(Self::Gaming),
            "development" | "dev" | "coding" | "ide" => Some(Self::Development),
            "writing" | "docs" | "notes" => Some(Self::Writing),
            "research" | "browser" => Some(Self::Research),
            "creative" | "design" | "3d" => Some(Self::Creative),
            "communication" | "chat" | "comms" => Some(Self::Communication),
            "media" | "music" | "video" => Some(Self::Media),
            "general" | "idle" => Some(Self::General),
            "unknown" => Some(Self::Unknown),
            _ => None,
        }
    }

    pub fn default_mode(&self) -> &'static str {
        match self {
            Self::Gaming => "gaming",
            Self::Development | Self::Writing | Self::Research | Self::Creative => "focus",
            Self::Media => "media",
            Self::Communication | Self::General | Self::Unknown => "idle",
        }
    }
}

#[derive(Debug, Clone, Copy, Serialize, Deserialize, PartialEq, Eq)]
#[serde(rename_all = "snake_case")]
pub enum ActivityConfidence {
    High,
    Medium,
    Low,
}

impl ActivityConfidence {
    pub fn as_str(&self) -> &'static str {
        match self {
            Self::High => "high",
            Self::Medium => "medium",
            Self::Low => "low",
        }
    }
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct ClassificationResult {
    pub category: ActivityCategory,
    pub confidence: ActivityConfidence,
    pub display_name: String,
    pub matched_rule: &'static str,
}

struct AppRule {
    exe: &'static str,
    display: &'static str,
    category: ActivityCategory,
    confidence: ActivityConfidence,
}

const BUILTIN_APP_RULES: &[AppRule] = &[
    // Development
    AppRule { exe: "code.exe", display: "VS Code", category: ActivityCategory::Development, confidence: ActivityConfidence::High },
    AppRule { exe: "code - insiders.exe", display: "VS Code Insiders", category: ActivityCategory::Development, confidence: ActivityConfidence::High },
    AppRule { exe: "antigravity.exe", display: "Antigravity", category: ActivityCategory::Development, confidence: ActivityConfidence::High },
    AppRule { exe: "cursor.exe", display: "Cursor", category: ActivityCategory::Development, confidence: ActivityConfidence::High },
    AppRule { exe: "windsurf.exe", display: "Windsurf", category: ActivityCategory::Development, confidence: ActivityConfidence::High },
    AppRule { exe: "devenv.exe", display: "Visual Studio", category: ActivityCategory::Development, confidence: ActivityConfidence::High },
    AppRule { exe: "idea64.exe", display: "IntelliJ IDEA", category: ActivityCategory::Development, confidence: ActivityConfidence::High },
    AppRule { exe: "pycharm64.exe", display: "PyCharm", category: ActivityCategory::Development, confidence: ActivityConfidence::High },
    AppRule { exe: "webstorm64.exe", display: "WebStorm", category: ActivityCategory::Development, confidence: ActivityConfidence::High },
    AppRule { exe: "goland64.exe", display: "GoLand", category: ActivityCategory::Development, confidence: ActivityConfidence::High },
    AppRule { exe: "rustrover64.exe", display: "RustRover", category: ActivityCategory::Development, confidence: ActivityConfidence::High },
    AppRule { exe: "rider64.exe", display: "Rider", category: ActivityCategory::Development, confidence: ActivityConfidence::High },
    AppRule { exe: "clion64.exe", display: "CLion", category: ActivityCategory::Development, confidence: ActivityConfidence::High },
    AppRule { exe: "androidstudio64.exe", display: "Android Studio", category: ActivityCategory::Development, confidence: ActivityConfidence::High },
    AppRule { exe: "windowsterminal.exe", display: "Terminal", category: ActivityCategory::Development, confidence: ActivityConfidence::High },
    AppRule { exe: "powershell.exe", display: "PowerShell", category: ActivityCategory::Development, confidence: ActivityConfidence::High },
    AppRule { exe: "pwsh.exe", display: "PowerShell", category: ActivityCategory::Development, confidence: ActivityConfidence::High },
    AppRule { exe: "cmd.exe", display: "Command Prompt", category: ActivityCategory::Development, confidence: ActivityConfidence::High },
    AppRule { exe: "neovide.exe", display: "Neovide", category: ActivityCategory::Development, confidence: ActivityConfidence::High },
    AppRule { exe: "zed.exe", display: "Zed", category: ActivityCategory::Development, confidence: ActivityConfidence::High },
    AppRule { exe: "sublime_text.exe", display: "Sublime Text", category: ActivityCategory::Development, confidence: ActivityConfidence::High },
    AppRule { exe: "postman.exe", display: "Postman", category: ActivityCategory::Development, confidence: ActivityConfidence::High },
    AppRule { exe: "insomnia.exe", display: "Insomnia", category: ActivityCategory::Development, confidence: ActivityConfidence::High },
    AppRule { exe: "dbeaver.exe", display: "DBeaver", category: ActivityCategory::Development, confidence: ActivityConfidence::High },
    AppRule { exe: "docker desktop.exe", display: "Docker", category: ActivityCategory::Development, confidence: ActivityConfidence::High },
    // Writing
    AppRule { exe: "winword.exe", display: "Word", category: ActivityCategory::Writing, confidence: ActivityConfidence::High },
    AppRule { exe: "excel.exe", display: "Excel", category: ActivityCategory::Writing, confidence: ActivityConfidence::High },
    AppRule { exe: "powerpnt.exe", display: "PowerPoint", category: ActivityCategory::Writing, confidence: ActivityConfidence::High },
    AppRule { exe: "onenote.exe", display: "OneNote", category: ActivityCategory::Writing, confidence: ActivityConfidence::High },
    AppRule { exe: "soffice.bin", display: "LibreOffice", category: ActivityCategory::Writing, confidence: ActivityConfidence::High },
    AppRule { exe: "obsidian.exe", display: "Obsidian", category: ActivityCategory::Writing, confidence: ActivityConfidence::High },
    AppRule { exe: "notion.exe", display: "Notion", category: ActivityCategory::Writing, confidence: ActivityConfidence::High },
    AppRule { exe: "logseq.exe", display: "Logseq", category: ActivityCategory::Writing, confidence: ActivityConfidence::High },
    AppRule { exe: "typora.exe", display: "Typora", category: ActivityCategory::Writing, confidence: ActivityConfidence::High },
    AppRule { exe: "scrivener.exe", display: "Scrivener", category: ActivityCategory::Writing, confidence: ActivityConfidence::High },
    AppRule { exe: "notepad.exe", display: "Notepad", category: ActivityCategory::Writing, confidence: ActivityConfidence::Medium },
    // Research (browsers are Medium confidence since they also host media/chat)
    AppRule { exe: "chrome.exe", display: "Chrome", category: ActivityCategory::Research, confidence: ActivityConfidence::Medium },
    AppRule { exe: "msedge.exe", display: "Edge", category: ActivityCategory::Research, confidence: ActivityConfidence::Medium },
    AppRule { exe: "firefox.exe", display: "Firefox", category: ActivityCategory::Research, confidence: ActivityConfidence::Medium },
    AppRule { exe: "brave.exe", display: "Brave", category: ActivityCategory::Research, confidence: ActivityConfidence::Medium },
    AppRule { exe: "opera.exe", display: "Opera", category: ActivityCategory::Research, confidence: ActivityConfidence::Medium },
    AppRule { exe: "arc.exe", display: "Arc", category: ActivityCategory::Research, confidence: ActivityConfidence::Medium },
    AppRule { exe: "vivaldi.exe", display: "Vivaldi", category: ActivityCategory::Research, confidence: ActivityConfidence::Medium },
    AppRule { exe: "zen.exe", display: "Zen Browser", category: ActivityCategory::Research, confidence: ActivityConfidence::Medium },
    AppRule { exe: "acrobat.exe", display: "Acrobat", category: ActivityCategory::Research, confidence: ActivityConfidence::High },
    AppRule { exe: "acrord32.exe", display: "Acrobat Reader", category: ActivityCategory::Research, confidence: ActivityConfidence::High },
    AppRule { exe: "sumatrapdf.exe", display: "SumatraPDF", category: ActivityCategory::Research, confidence: ActivityConfidence::High },
    AppRule { exe: "zotero.exe", display: "Zotero", category: ActivityCategory::Research, confidence: ActivityConfidence::High },
    // Creative
    AppRule { exe: "blender.exe", display: "Blender", category: ActivityCategory::Creative, confidence: ActivityConfidence::High },
    AppRule { exe: "photoshop.exe", display: "Photoshop", category: ActivityCategory::Creative, confidence: ActivityConfidence::High },
    AppRule { exe: "illustrator.exe", display: "Illustrator", category: ActivityCategory::Creative, confidence: ActivityConfidence::High },
    AppRule { exe: "afterfx.exe", display: "After Effects", category: ActivityCategory::Creative, confidence: ActivityConfidence::High },
    AppRule { exe: "adobe premiere pro.exe", display: "Premiere Pro", category: ActivityCategory::Creative, confidence: ActivityConfidence::High },
    AppRule { exe: "resolve.exe", display: "DaVinci Resolve", category: ActivityCategory::Creative, confidence: ActivityConfidence::High },
    AppRule { exe: "figma.exe", display: "Figma", category: ActivityCategory::Creative, confidence: ActivityConfidence::High },
    AppRule { exe: "inkscape.exe", display: "Inkscape", category: ActivityCategory::Creative, confidence: ActivityConfidence::High },
    AppRule { exe: "krita.exe", display: "Krita", category: ActivityCategory::Creative, confidence: ActivityConfidence::High },
    AppRule { exe: "godot.exe", display: "Godot", category: ActivityCategory::Creative, confidence: ActivityConfidence::High },
    AppRule { exe: "unity.exe", display: "Unity", category: ActivityCategory::Creative, confidence: ActivityConfidence::High },
    AppRule { exe: "unrealeditor.exe", display: "Unreal Editor", category: ActivityCategory::Creative, confidence: ActivityConfidence::High },
    AppRule { exe: "audacity.exe", display: "Audacity", category: ActivityCategory::Creative, confidence: ActivityConfidence::High },
    AppRule { exe: "obs64.exe", display: "OBS Studio", category: ActivityCategory::Creative, confidence: ActivityConfidence::High },
    AppRule { exe: "capcut.exe", display: "CapCut", category: ActivityCategory::Creative, confidence: ActivityConfidence::High },
    // Communication
    AppRule { exe: "discord.exe", display: "Discord", category: ActivityCategory::Communication, confidence: ActivityConfidence::High },
    AppRule { exe: "slack.exe", display: "Slack", category: ActivityCategory::Communication, confidence: ActivityConfidence::High },
    AppRule { exe: "teams.exe", display: "Teams", category: ActivityCategory::Communication, confidence: ActivityConfidence::High },
    AppRule { exe: "ms-teams.exe", display: "Teams", category: ActivityCategory::Communication, confidence: ActivityConfidence::High },
    AppRule { exe: "zoom.exe", display: "Zoom", category: ActivityCategory::Communication, confidence: ActivityConfidence::High },
    AppRule { exe: "telegram.exe", display: "Telegram", category: ActivityCategory::Communication, confidence: ActivityConfidence::High },
    AppRule { exe: "whatsapp.exe", display: "WhatsApp", category: ActivityCategory::Communication, confidence: ActivityConfidence::High },
    AppRule { exe: "outlook.exe", display: "Outlook", category: ActivityCategory::Communication, confidence: ActivityConfidence::High },
    AppRule { exe: "thunderbird.exe", display: "Thunderbird", category: ActivityCategory::Communication, confidence: ActivityConfidence::High },
    AppRule { exe: "signal.exe", display: "Signal", category: ActivityCategory::Communication, confidence: ActivityConfidence::High },
    // Media
    AppRule { exe: "spotify.exe", display: "Spotify", category: ActivityCategory::Media, confidence: ActivityConfidence::High },
    AppRule { exe: "vlc.exe", display: "VLC", category: ActivityCategory::Media, confidence: ActivityConfidence::High },
    AppRule { exe: "mpv.exe", display: "mpv", category: ActivityCategory::Media, confidence: ActivityConfidence::High },
    AppRule { exe: "musicbee.exe", display: "MusicBee", category: ActivityCategory::Media, confidence: ActivityConfidence::High },
    AppRule { exe: "foobar2000.exe", display: "foobar2000", category: ActivityCategory::Media, confidence: ActivityConfidence::High },
    AppRule { exe: "wmplayer.exe", display: "Media Player", category: ActivityCategory::Media, confidence: ActivityConfidence::High },
    AppRule { exe: "applemusic.exe", display: "Apple Music", category: ActivityCategory::Media, confidence: ActivityConfidence::High },
    AppRule { exe: "itunes.exe", display: "iTunes", category: ActivityCategory::Media, confidence: ActivityConfidence::High },
    // General
    AppRule { exe: "explorer.exe", display: "File Explorer", category: ActivityCategory::General, confidence: ActivityConfidence::High },
    AppRule { exe: "taskmgr.exe", display: "Task Manager", category: ActivityCategory::General, confidence: ActivityConfidence::High },
    AppRule { exe: "systemsettings.exe", display: "Settings", category: ActivityCategory::General, confidence: ActivityConfidence::High },
    AppRule { exe: "friday-desktop.exe", display: "Friday", category: ActivityCategory::General, confidence: ActivityConfidence::High },
];

pub fn csv_contains_exe(csv: &str, exe_lower: &str) -> bool {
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

pub fn friendly_game_name(exe_lower: &str) -> String {
    match exe_lower {
        "dota2.exe" => "Dota 2".to_string(),
        "cs2.exe" | "csgo.exe" => "Counter-Strike 2".to_string(),
        "valorant-win64-shipping.exe" => "VALORANT".to_string(),
        "league of legends.exe" => "League of Legends".to_string(),
        "genshinimpact.exe" => "Genshin Impact".to_string(),
        "starrail.exe" => "Honkai: Star Rail".to_string(),
        "zenlesszonezero.exe" => "Zenless Zone Zero".to_string(),
        "client-win64-shipping.exe" => "Wuthering Waves".to_string(),
        "eldenring.exe" => "Elden Ring".to_string(),
        "cyberpunk2077.exe" => "Cyberpunk 2077".to_string(),
        "gta5.exe" => "GTA V".to_string(),
        "r5apex.exe" => "Apex Legends".to_string(),
        "overwatch.exe" => "Overwatch 2".to_string(),
        "minecraft.windows.exe" => "Minecraft".to_string(),
        "fortniteclient-win64-shipping.exe" => "Fortnite".to_string(),
        "rocketleague.exe" => "Rocket League".to_string(),
        "tslgame.exe" => "PUBG".to_string(),
        "destiny2.exe" => "Destiny 2".to_string(),
        "helldivers2.exe" => "Helldivers 2".to_string(),
        "bg3.exe" | "bg3_dx11.exe" => "Baldur's Gate 3".to_string(),
        "osu!.exe" => "osu!".to_string(),
        "terraria.exe" => "Terraria".to_string(),
        "factorio.exe" => "Factorio".to_string(),
        "palworld-win64-shipping.exe" => "Palworld".to_string(),
        "marvel-win64-shipping.exe" => "Marvel Rivals".to_string(),
        "deadlock.exe" => "Deadlock".to_string(),
        other => title_case_exe(other),
    }
}

pub fn title_case_exe(exe_lower: &str) -> String {
    let stem = exe_lower.trim_end_matches(".exe").trim();
    if stem.is_empty() {
        return String::new();
    }
    stem.split(|c: char| c == '_' || c == '-' || c.is_whitespace())
        .filter(|part| !part.is_empty())
        .map(|part| {
            let mut chars = part.chars();
            match chars.next() {
                None => String::new(),
                Some(first) => first.to_uppercase().collect::<String>() + chars.as_str(),
            }
        })
        .collect::<Vec<_>>()
        .join(" ")
}

/// Parses user custom rules of the form `"godot.exe=creative, notion=writing"`.
pub fn parse_custom_rules(csv: &str) -> Vec<(String, ActivityCategory)> {
    let mut out = Vec::new();
    for part in csv.split(|c| c == ',' || c == ';' || c == '\n') {
        let Some((lhs, rhs)) = part.split_once('=') else {
            continue;
        };
        let exe = lhs.trim().to_lowercase();
        if exe.is_empty() {
            continue;
        }
        if let Some(cat) = ActivityCategory::from_label(rhs) {
            out.push((exe, cat));
        }
    }
    out
}

fn match_custom_rule(rules_csv: &str, exe_lower: &str) -> Option<ActivityCategory> {
    if exe_lower.is_empty() || rules_csv.trim().is_empty() {
        return None;
    }
    let stem = exe_lower.trim_end_matches(".exe");
    for (pattern, cat) in parse_custom_rules(rules_csv) {
        let pat_stem = pattern.trim_end_matches(".exe");
        if pattern == exe_lower || pat_stem == stem {
            return Some(cat);
        }
    }
    None
}

pub fn is_known_game_exe(exe_lower: &str, user_games_csv: &str, custom_rules_csv: &str) -> bool {
    if exe_lower.is_empty() {
        return false;
    }
    if let Some(cat) = match_custom_rule(custom_rules_csv, exe_lower) {
        return cat == ActivityCategory::Gaming;
    }
    BUILTIN_GAME_EXES.iter().any(|e| *e == exe_lower) || csv_contains_exe(user_games_csv, exe_lower)
}

pub fn classify_activity(
    exe_lower: &str,
    kind: &ForegroundKind,
    user_games_csv: &str,
    custom_rules_csv: &str,
) -> ClassificationResult {
    if *kind == ForegroundKind::Desktop && exe_lower.is_empty() {
        return ClassificationResult {
            category: ActivityCategory::General,
            confidence: ActivityConfidence::High,
            display_name: "Desktop".to_string(),
            matched_rule: "desktop",
        };
    }

    if exe_lower.is_empty() {
        return ClassificationResult {
            category: ActivityCategory::Unknown,
            confidence: ActivityConfidence::Low,
            display_name: String::new(),
            matched_rule: "unknown",
        };
    }

    let builtin_display = BUILTIN_APP_RULES
        .iter()
        .find(|r| r.exe == exe_lower)
        .map(|r| r.display.to_string());

    // 1. User custom rules always win (high confidence).
    if let Some(cat) = match_custom_rule(custom_rules_csv, exe_lower) {
        let display_name = if cat == ActivityCategory::Gaming {
            friendly_game_name(exe_lower)
        } else {
            builtin_display.unwrap_or_else(|| title_case_exe(exe_lower))
        };
        return ClassificationResult {
            category: cat,
            confidence: ActivityConfidence::High,
            display_name,
            matched_rule: "custom_rule",
        };
    }

    // 2. User-configured game list.
    if csv_contains_exe(user_games_csv, exe_lower) {
        return ClassificationResult {
            category: ActivityCategory::Gaming,
            confidence: ActivityConfidence::High,
            display_name: friendly_game_name(exe_lower),
            matched_rule: "user_game",
        };
    }

    // 3. Built-in games.
    if BUILTIN_GAME_EXES.iter().any(|e| *e == exe_lower) {
        return ClassificationResult {
            category: ActivityCategory::Gaming,
            confidence: ActivityConfidence::High,
            display_name: friendly_game_name(exe_lower),
            matched_rule: "builtin_game",
        };
    }

    // 4. Built-in productivity / creative / media / communication / general apps.
    if let Some(rule) = BUILTIN_APP_RULES.iter().find(|r| r.exe == exe_lower) {
        return ClassificationResult {
            category: rule.category,
            confidence: rule.confidence,
            display_name: rule.display.to_string(),
            matched_rule: "builtin_app",
        };
    }

    // 5. Non-game fullscreen guard: never assume an unknown fullscreen app is a game.
    let matched_rule = match kind {
        ForegroundKind::BorderlessFullscreen | ForegroundKind::ExclusiveFullscreen => {
            "unknown_fullscreen"
        }
        _ => "unknown",
    };

    ClassificationResult {
        category: ActivityCategory::Unknown,
        confidence: ActivityConfidence::Low,
        display_name: title_case_exe(exe_lower),
        matched_rule,
    }
}

/// Validates manual mode override and enforces optional epoch-second expiration.
pub fn resolve_manual_override(
    override_mode: &str,
    expires_sec: u64,
    now_sec: u64,
) -> Option<&'static str> {
    let normalized = match override_mode.trim().to_lowercase().as_str() {
        "gaming" => "gaming",
        "focus" => "focus",
        "media" => "media",
        "idle" => "idle",
        _ => return None,
    };
    if expires_sec > 0 && now_sec >= expires_sec {
        return None;
    }
    Some(normalized)
}

/// Anti-flicker hysteresis gate so rapid Alt+Tab switches do not strobe Notch modes.
pub struct ActivityStabilizer {
    initialized: bool,
    stable_mode: String,
    pending_mode: String,
    pending_since_ms: u64,
    pending_polls: u8,
    dwell_ms: u64,
    min_polls: u8,
}

impl ActivityStabilizer {
    pub fn new(dwell_ms: u64, min_polls: u8) -> Self {
        Self {
            initialized: false,
            stable_mode: "idle".to_string(),
            pending_mode: "idle".to_string(),
            pending_since_ms: 0,
            pending_polls: 0,
            dwell_ms,
            min_polls: min_polls.max(1),
        }
    }

    pub fn update(&mut self, candidate_mode: &str, now_ms: u64, immediate: bool) -> String {
        if !self.initialized || immediate {
            self.initialized = true;
            self.stable_mode = candidate_mode.to_string();
            self.pending_mode = candidate_mode.to_string();
            self.pending_since_ms = now_ms;
            self.pending_polls = 0;
            return self.stable_mode.clone();
        }

        if candidate_mode == self.stable_mode {
            self.pending_mode = candidate_mode.to_string();
            self.pending_polls = 0;
            self.pending_since_ms = now_ms;
            return self.stable_mode.clone();
        }

        if candidate_mode != self.pending_mode {
            self.pending_mode = candidate_mode.to_string();
            self.pending_since_ms = now_ms;
            self.pending_polls = 1;
            return self.stable_mode.clone();
        }

        self.pending_polls = self.pending_polls.saturating_add(1);
        if self.pending_polls >= self.min_polls
            && now_ms.saturating_sub(self.pending_since_ms) >= self.dwell_ms
        {
            self.stable_mode = candidate_mode.to_string();
            self.pending_polls = 0;
        }
        self.stable_mode.clone()
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn classifies_all_builtin_categories_from_exe_only() {
        let cases = [
            ("dota2.exe", ActivityCategory::Gaming, ActivityConfidence::High, "Dota 2"),
            ("code.exe", ActivityCategory::Development, ActivityConfidence::High, "VS Code"),
            ("obsidian.exe", ActivityCategory::Writing, ActivityConfidence::High, "Obsidian"),
            ("chrome.exe", ActivityCategory::Research, ActivityConfidence::Medium, "Chrome"),
            ("blender.exe", ActivityCategory::Creative, ActivityConfidence::High, "Blender"),
            ("discord.exe", ActivityCategory::Communication, ActivityConfidence::High, "Discord"),
            ("spotify.exe", ActivityCategory::Media, ActivityConfidence::High, "Spotify"),
            ("explorer.exe", ActivityCategory::General, ActivityConfidence::High, "File Explorer"),
        ];
        for (exe, exp_cat, exp_conf, exp_name) in cases {
            let res = classify_activity(exe, &ForegroundKind::MaximizedApp, "", "");
            assert_eq!(res.category, exp_cat, "category mismatch for {exe}");
            assert_eq!(res.confidence, exp_conf, "confidence mismatch for {exe}");
            assert_eq!(res.display_name, exp_name, "display mismatch for {exe}");
        }
    }

    #[test]
    fn unknown_borderless_fullscreen_is_not_assumed_to_be_a_game() {
        let res = classify_activity("my_kiosk_viewer.exe", &ForegroundKind::BorderlessFullscreen, "", "");
        assert_eq!(res.category, ActivityCategory::Unknown);
        assert_eq!(res.confidence, ActivityConfidence::Low);
        assert_eq!(res.matched_rule, "unknown_fullscreen");
    }

    #[test]
    fn custom_rules_override_builtin_and_ignore_malformed_entries() {
        let rules = "godot.exe=development, chrome=media, broken_entry, foo=not_a_cat, deadcells.exe=gaming";
        let godot = classify_activity("godot.exe", &ForegroundKind::NormalApp, "", rules);
        assert_eq!(godot.category, ActivityCategory::Development);
        assert_eq!(godot.matched_rule, "custom_rule");

        let chrome = classify_activity("chrome.exe", &ForegroundKind::NormalApp, "", rules);
        assert_eq!(chrome.category, ActivityCategory::Media);

        let dc = classify_activity("deadcells.exe", &ForegroundKind::BorderlessFullscreen, "", rules);
        assert_eq!(dc.category, ActivityCategory::Gaming);
        assert_eq!(dc.confidence, ActivityConfidence::High);
    }

    #[test]
    fn manual_override_respects_expiration_timestamp() {
        assert_eq!(resolve_manual_override("focus", 0, 1000), Some("focus"));
        assert_eq!(resolve_manual_override("gaming", 2000, 1500), Some("gaming"));
        assert_eq!(resolve_manual_override("gaming", 2000, 2000), None);
        assert_eq!(resolve_manual_override("auto", 0, 1000), None);
    }

    #[test]
    fn stabilizer_prevents_single_poll_flicker_and_allows_immediate_override() {
        let mut st = ActivityStabilizer::new(1500, 2);
        assert_eq!(st.update("focus", 0, false), "focus");
        // Single poll flicker to gaming stays in focus
        assert_eq!(st.update("gaming", 750, false), "focus");
        // Bounce back resets pending state
        assert_eq!(st.update("focus", 1500, false), "focus");
        // Sustained gaming for >= 2 polls and >= 1500ms switches cleanly
        assert_eq!(st.update("gaming", 2250, false), "focus");
        assert_eq!(st.update("gaming", 3000, false), "focus");
        assert_eq!(st.update("gaming", 3750, false), "gaming");
        // Immediate bypass (manual override / lock screen) switches on the spot
        assert_eq!(st.update("idle", 3800, true), "idle");
    }
}
