//! Multi-signal Application Identity Resolver for Friday Personal Activity Intelligence.
//!
//! Resolution priority:
//! 1. Explicit user-defined identity mapping (`AppIdentityMapping`)
//! 2. Reliable executable metadata (`ProductName`, `FileDescription`, `CompanyName`)
//! 3. Verified application-specific identification (distinguishing games, clients, launchers, helpers)
//! 4. Contextual identification using executable + ephemeral window title hint (title never persisted)
//! 5. Graceful fallback (humanized executable name — never generic directory names like "Win64" or "Binaries")

use crate::activity_classifier::{parse_custom_rules, ActivityCategory, ActivityConfidence};
use serde::{Deserialize, Serialize};
use std::collections::HashMap;
use std::path::Path;
use std::sync::Mutex;

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq)]
#[serde(rename_all = "snake_case")]
pub enum AppRole {
    Game,
    GameClient,
    Launcher,
    Helper,
    Application,
    System,
}

impl AppRole {
    pub fn as_str(&self) -> &'static str {
        match self {
            Self::Game => "game",
            Self::GameClient => "game_client",
            Self::Launcher => "launcher",
            Self::Helper => "helper",
            Self::Application => "application",
            Self::System => "system",
        }
    }
}

#[derive(Debug, Clone, Serialize, Deserialize, Default)]
#[serde(rename_all = "camelCase")]
pub struct ExecutableMetadata {
    #[serde(default)]
    pub product_name: String,
    #[serde(default)]
    pub file_description: String,
    #[serde(default)]
    pub company_name: String,
    #[serde(default)]
    pub file_version: String,
    #[serde(default)]
    pub source: String, // "pe_version_info" | "none"
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct AppIdentityMapping {
    pub match_key: String, // full normalized exe path OR lowercase exe filename
    pub display_name: String,
    #[serde(default)]
    pub category: String,
    #[serde(default)]
    pub excluded: bool,
    #[serde(default)]
    pub updated_at_ms: i64,
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq)]
#[serde(rename_all = "camelCase")]
pub struct ResolvedAppIdentity {
    pub app_id: String,
    pub display_name: String,
    pub exe_name: String,
    pub exe_path: String,
    pub product_name: String,
    pub publisher: String,
    pub file_version: String,
    pub category: ActivityCategory,
    pub role: AppRole,
    pub confidence: ActivityConfidence,
    pub identity_source: String, // "user_mapping" | "pe_metadata" | "verified_signature" | "contextual_title" | "exe_fallback"
    pub is_helper_process: bool,
}

struct VerifiedAppSpec {
    exe_names: &'static [&'static str],
    display_name: &'static str,
    category: ActivityCategory,
    role: AppRole,
    publisher: &'static str,
}

const VERIFIED_APPS: &[VerifiedAppSpec] = &[
    // Games vs Game Clients vs Launchers (explicit differentiation!)
    VerifiedAppSpec { exe_names: &["valorant-win64-shipping.exe", "playvalorant.exe"], display_name: "VALORANT", category: ActivityCategory::Gaming, role: AppRole::Game, publisher: "Riot Games" },
    VerifiedAppSpec { exe_names: &["riotclientservices.exe", "riotclientux.exe"], display_name: "Riot Client", category: ActivityCategory::General, role: AppRole::Launcher, publisher: "Riot Games" },
    VerifiedAppSpec { exe_names: &["league of legends.exe"], display_name: "League of Legends", category: ActivityCategory::Gaming, role: AppRole::Game, publisher: "Riot Games" },
    VerifiedAppSpec { exe_names: &["leagueclient.exe", "leagueclientux.exe"], display_name: "League of Legends Client", category: ActivityCategory::Gaming, role: AppRole::GameClient, publisher: "Riot Games" },
    VerifiedAppSpec { exe_names: &["dota2.exe"], display_name: "Dota 2", category: ActivityCategory::Gaming, role: AppRole::Game, publisher: "Valve" },
    VerifiedAppSpec { exe_names: &["cs2.exe", "csgo.exe"], display_name: "Counter-Strike 2", category: ActivityCategory::Gaming, role: AppRole::Game, publisher: "Valve" },
    VerifiedAppSpec { exe_names: &["steam.exe"], display_name: "Steam", category: ActivityCategory::General, role: AppRole::Launcher, publisher: "Valve" },
    VerifiedAppSpec { exe_names: &["epicgameslauncher.exe"], display_name: "Epic Games Launcher", category: ActivityCategory::General, role: AppRole::Launcher, publisher: "Epic Games" },
    VerifiedAppSpec { exe_names: &["battle.net.exe"], display_name: "Battle.net", category: ActivityCategory::General, role: AppRole::Launcher, publisher: "Blizzard" },
    VerifiedAppSpec { exe_names: &["wuthering waves.exe", "client-win64-shipping.exe"], display_name: "Wuthering Waves", category: ActivityCategory::Gaming, role: AppRole::Game, publisher: "Kuro Games" },
    VerifiedAppSpec { exe_names: &["genshinimpact.exe"], display_name: "Genshin Impact", category: ActivityCategory::Gaming, role: AppRole::Game, publisher: "HoYoverse" },
    VerifiedAppSpec { exe_names: &["starrail.exe"], display_name: "Honkai: Star Rail", category: ActivityCategory::Gaming, role: AppRole::Game, publisher: "HoYoverse" },
    VerifiedAppSpec { exe_names: &["zenlesszonezero.exe"], display_name: "Zenless Zone Zero", category: ActivityCategory::Gaming, role: AppRole::Game, publisher: "HoYoverse" },
    VerifiedAppSpec { exe_names: &["eldenring.exe"], display_name: "Elden Ring", category: ActivityCategory::Gaming, role: AppRole::Game, publisher: "FromSoftware" },
    VerifiedAppSpec { exe_names: &["cyberpunk2077.exe"], display_name: "Cyberpunk 2077", category: ActivityCategory::Gaming, role: AppRole::Game, publisher: "CD Projekt Red" },
    VerifiedAppSpec { exe_names: &["gta5.exe"], display_name: "Grand Theft Auto V", category: ActivityCategory::Gaming, role: AppRole::Game, publisher: "Rockstar Games" },
    VerifiedAppSpec { exe_names: &["r5apex.exe"], display_name: "Apex Legends", category: ActivityCategory::Gaming, role: AppRole::Game, publisher: "Respawn Entertainment" },
    VerifiedAppSpec { exe_names: &["overwatch.exe"], display_name: "Overwatch 2", category: ActivityCategory::Gaming, role: AppRole::Game, publisher: "Blizzard" },
    VerifiedAppSpec { exe_names: &["minecraft.windows.exe"], display_name: "Minecraft", category: ActivityCategory::Gaming, role: AppRole::Game, publisher: "Mojang" },
    VerifiedAppSpec { exe_names: &["fortniteclient-win64-shipping.exe"], display_name: "Fortnite", category: ActivityCategory::Gaming, role: AppRole::Game, publisher: "Epic Games" },
    VerifiedAppSpec { exe_names: &["rocketleague.exe"], display_name: "Rocket League", category: ActivityCategory::Gaming, role: AppRole::Game, publisher: "Psyonix" },
    VerifiedAppSpec { exe_names: &["bg3.exe", "bg3_dx11.exe"], display_name: "Baldur's Gate 3", category: ActivityCategory::Gaming, role: AppRole::Game, publisher: "Larian Studios" },
    VerifiedAppSpec { exe_names: &["helldivers2.exe"], display_name: "Helldivers 2", category: ActivityCategory::Gaming, role: AppRole::Game, publisher: "Arrowhead" },
    VerifiedAppSpec { exe_names: &["deadlock.exe"], display_name: "Deadlock", category: ActivityCategory::Gaming, role: AppRole::Game, publisher: "Valve" },
    VerifiedAppSpec { exe_names: &["osu!.exe"], display_name: "osu!", category: ActivityCategory::Gaming, role: AppRole::Game, publisher: "ppy" },
    VerifiedAppSpec { exe_names: &["terraria.exe"], display_name: "Terraria", category: ActivityCategory::Gaming, role: AppRole::Game, publisher: "Re-Logic" },
    VerifiedAppSpec { exe_names: &["factorio.exe"], display_name: "Factorio", category: ActivityCategory::Gaming, role: AppRole::Game, publisher: "Wube" },
    // Development
    VerifiedAppSpec { exe_names: &["code.exe"], display_name: "Visual Studio Code", category: ActivityCategory::Development, role: AppRole::Application, publisher: "Microsoft" },
    VerifiedAppSpec { exe_names: &["code - insiders.exe"], display_name: "Visual Studio Code Insiders", category: ActivityCategory::Development, role: AppRole::Application, publisher: "Microsoft" },
    VerifiedAppSpec { exe_names: &["idea64.exe"], display_name: "IntelliJ IDEA", category: ActivityCategory::Development, role: AppRole::Application, publisher: "JetBrains" },
    VerifiedAppSpec { exe_names: &["pycharm64.exe"], display_name: "PyCharm", category: ActivityCategory::Development, role: AppRole::Application, publisher: "JetBrains" },
    VerifiedAppSpec { exe_names: &["webstorm64.exe"], display_name: "WebStorm", category: ActivityCategory::Development, role: AppRole::Application, publisher: "JetBrains" },
    VerifiedAppSpec { exe_names: &["goland64.exe"], display_name: "GoLand", category: ActivityCategory::Development, role: AppRole::Application, publisher: "JetBrains" },
    VerifiedAppSpec { exe_names: &["rustrover64.exe"], display_name: "RustRover", category: ActivityCategory::Development, role: AppRole::Application, publisher: "JetBrains" },
    VerifiedAppSpec { exe_names: &["rider64.exe"], display_name: "Rider", category: ActivityCategory::Development, role: AppRole::Application, publisher: "JetBrains" },
    VerifiedAppSpec { exe_names: &["clion64.exe"], display_name: "CLion", category: ActivityCategory::Development, role: AppRole::Application, publisher: "JetBrains" },
    VerifiedAppSpec { exe_names: &["androidstudio64.exe"], display_name: "Android Studio", category: ActivityCategory::Development, role: AppRole::Application, publisher: "Google" },
    VerifiedAppSpec { exe_names: &["antigravity.exe"], display_name: "Antigravity", category: ActivityCategory::Development, role: AppRole::Application, publisher: "Google" },
    VerifiedAppSpec { exe_names: &["cursor.exe"], display_name: "Cursor", category: ActivityCategory::Development, role: AppRole::Application, publisher: "Anysphere" },
    VerifiedAppSpec { exe_names: &["windsurf.exe"], display_name: "Windsurf", category: ActivityCategory::Development, role: AppRole::Application, publisher: "Codeium" },
    VerifiedAppSpec { exe_names: &["devenv.exe"], display_name: "Visual Studio", category: ActivityCategory::Development, role: AppRole::Application, publisher: "Microsoft" },
    VerifiedAppSpec { exe_names: &["windowsterminal.exe"], display_name: "Windows Terminal", category: ActivityCategory::Development, role: AppRole::Application, publisher: "Microsoft" },
    VerifiedAppSpec { exe_names: &["powershell.exe", "pwsh.exe"], display_name: "PowerShell", category: ActivityCategory::Development, role: AppRole::Application, publisher: "Microsoft" },
    VerifiedAppSpec { exe_names: &["zed.exe"], display_name: "Zed", category: ActivityCategory::Development, role: AppRole::Application, publisher: "Zed Industries" },
    VerifiedAppSpec { exe_names: &["sublime_text.exe"], display_name: "Sublime Text", category: ActivityCategory::Development, role: AppRole::Application, publisher: "Sublime HQ" },
    VerifiedAppSpec { exe_names: &["postman.exe"], display_name: "Postman", category: ActivityCategory::Development, role: AppRole::Application, publisher: "Postman" },
    VerifiedAppSpec { exe_names: &["dbeaver.exe"], display_name: "DBeaver", category: ActivityCategory::Development, role: AppRole::Application, publisher: "DBeaver" },
    // Research / Browsers
    VerifiedAppSpec { exe_names: &["chrome.exe"], display_name: "Google Chrome", category: ActivityCategory::Research, role: AppRole::Application, publisher: "Google" },
    VerifiedAppSpec { exe_names: &["msedge.exe"], display_name: "Microsoft Edge", category: ActivityCategory::Research, role: AppRole::Application, publisher: "Microsoft" },
    VerifiedAppSpec { exe_names: &["firefox.exe"], display_name: "Mozilla Firefox", category: ActivityCategory::Research, role: AppRole::Application, publisher: "Mozilla" },
    VerifiedAppSpec { exe_names: &["brave.exe"], display_name: "Brave Browser", category: ActivityCategory::Research, role: AppRole::Application, publisher: "Brave Software" },
    VerifiedAppSpec { exe_names: &["arc.exe"], display_name: "Arc Browser", category: ActivityCategory::Research, role: AppRole::Application, publisher: "The Browser Company" },
    VerifiedAppSpec { exe_names: &["opera.exe"], display_name: "Opera", category: ActivityCategory::Research, role: AppRole::Application, publisher: "Opera" },
    VerifiedAppSpec { exe_names: &["zen.exe"], display_name: "Zen Browser", category: ActivityCategory::Research, role: AppRole::Application, publisher: "Zen" },
    VerifiedAppSpec { exe_names: &["zotero.exe"], display_name: "Zotero", category: ActivityCategory::Research, role: AppRole::Application, publisher: "Corporation for Digital Scholarship" },
    // Writing
    VerifiedAppSpec { exe_names: &["winword.exe"], display_name: "Microsoft Word", category: ActivityCategory::Writing, role: AppRole::Application, publisher: "Microsoft" },
    VerifiedAppSpec { exe_names: &["excel.exe"], display_name: "Microsoft Excel", category: ActivityCategory::Writing, role: AppRole::Application, publisher: "Microsoft" },
    VerifiedAppSpec { exe_names: &["powerpnt.exe"], display_name: "Microsoft PowerPoint", category: ActivityCategory::Writing, role: AppRole::Application, publisher: "Microsoft" },
    VerifiedAppSpec { exe_names: &["soffice.bin"], display_name: "LibreOffice", category: ActivityCategory::Writing, role: AppRole::Application, publisher: "The Document Foundation" },
    VerifiedAppSpec { exe_names: &["obsidian.exe"], display_name: "Obsidian", category: ActivityCategory::Writing, role: AppRole::Application, publisher: "Obsidian" },
    VerifiedAppSpec { exe_names: &["notion.exe"], display_name: "Notion", category: ActivityCategory::Writing, role: AppRole::Application, publisher: "Notion Labs" },
    // Creative
    VerifiedAppSpec { exe_names: &["blender.exe"], display_name: "Blender", category: ActivityCategory::Creative, role: AppRole::Application, publisher: "Blender Foundation" },
    VerifiedAppSpec { exe_names: &["figma.exe"], display_name: "Figma", category: ActivityCategory::Creative, role: AppRole::Application, publisher: "Figma" },
    VerifiedAppSpec { exe_names: &["photoshop.exe"], display_name: "Adobe Photoshop", category: ActivityCategory::Creative, role: AppRole::Application, publisher: "Adobe" },
    VerifiedAppSpec { exe_names: &["resolve.exe"], display_name: "DaVinci Resolve", category: ActivityCategory::Creative, role: AppRole::Application, publisher: "Blackmagic Design" },
    VerifiedAppSpec { exe_names: &["godot.exe"], display_name: "Godot Engine", category: ActivityCategory::Creative, role: AppRole::Application, publisher: "Godot" },
    VerifiedAppSpec { exe_names: &["unity.exe"], display_name: "Unity Editor", category: ActivityCategory::Creative, role: AppRole::Application, publisher: "Unity Technologies" },
    VerifiedAppSpec { exe_names: &["obs64.exe"], display_name: "OBS Studio", category: ActivityCategory::Creative, role: AppRole::Application, publisher: "OBS Project" },
    // Communication
    VerifiedAppSpec { exe_names: &["discord.exe"], display_name: "Discord", category: ActivityCategory::Communication, role: AppRole::Application, publisher: "Discord Inc." },
    VerifiedAppSpec { exe_names: &["slack.exe"], display_name: "Slack", category: ActivityCategory::Communication, role: AppRole::Application, publisher: "Salesforce" },
    VerifiedAppSpec { exe_names: &["teams.exe", "ms-teams.exe"], display_name: "Microsoft Teams", category: ActivityCategory::Communication, role: AppRole::Application, publisher: "Microsoft" },
    VerifiedAppSpec { exe_names: &["zoom.exe"], display_name: "Zoom", category: ActivityCategory::Communication, role: AppRole::Application, publisher: "Zoom" },
    VerifiedAppSpec { exe_names: &["telegram.exe"], display_name: "Telegram Desktop", category: ActivityCategory::Communication, role: AppRole::Application, publisher: "Telegram" },
    VerifiedAppSpec { exe_names: &["whatsapp.exe"], display_name: "WhatsApp", category: ActivityCategory::Communication, role: AppRole::Application, publisher: "Meta" },
    // Media
    VerifiedAppSpec { exe_names: &["spotify.exe"], display_name: "Spotify", category: ActivityCategory::Media, role: AppRole::Application, publisher: "Spotify AB" },
    VerifiedAppSpec { exe_names: &["vlc.exe"], display_name: "VLC Media Player", category: ActivityCategory::Media, role: AppRole::Application, publisher: "VideoLAN" },
    VerifiedAppSpec { exe_names: &["mpv.exe"], display_name: "mpv", category: ActivityCategory::Media, role: AppRole::Application, publisher: "mpv" },
    // System
    VerifiedAppSpec { exe_names: &["explorer.exe"], display_name: "File Explorer", category: ActivityCategory::General, role: AppRole::System, publisher: "Microsoft" },
    VerifiedAppSpec { exe_names: &["taskmgr.exe"], display_name: "Task Manager", category: ActivityCategory::General, role: AppRole::System, publisher: "Microsoft" },
    VerifiedAppSpec { exe_names: &["friday-desktop.exe"], display_name: "Friday Desktop", category: ActivityCategory::General, role: AppRole::System, publisher: "AOI" },
];

const HELPER_PROCESS_SUBSTRINGS: &[&str] = &[
    "conhost.exe",
    "werfault.exe",
    "crashhandler",
    "steamwebhelper.exe",
    "epicwebhelper.exe",
    "nvcontainer.exe",
    "shellexperiencehost.exe",
    "startmenuexperiencehost.exe",
    "searchhost.exe",
    "textinputhost.exe",
    "dllhost.exe",
    "rundll32.exe",
    "svchost.exe",
    "dwm.exe",
    "sihost.exe",
    "ctfmon.exe",
    "smartscreen.exe",
    "applicationframehost.exe",
];

const GENERIC_META_NAMES: &[&str] = &[
    "",
    "bootstrap",
    "bootstrapper",
    "launcher",
    "client",
    "game",
    "app",
    "application",
    "win64",
    "win32",
    "binaries",
    "shipping",
    "unreal engine",
    "microsoft® windows® operating system",
    "microsoft windows operating system",
    "electron",
    "node.js",
    "chromium",
];

fn fnv1a64(input: &str) -> String {
    let mut hash: u64 = 0xcbf29ce484222325;
    for b in input.as_bytes() {
        hash ^= *b as u64;
        hash = hash.wrapping_mul(0x100000001b3);
    }
    format!("app_{hash:016x}")
}

/// Generates a stable canonical app_id that distinguishes unrelated executables sharing a filename.
pub fn compute_app_id(exe_path: &str, exe_name: &str, product_name: &str) -> String {
    let norm_path = exe_path.trim().replace('/', "\\").to_lowercase();
    let norm_name = exe_name.trim().to_lowercase();
    let norm_prod = product_name.trim().to_lowercase();
    let key = if !norm_path.is_empty() {
        format!("{norm_path}|{norm_prod}")
    } else {
        format!("{norm_name}|{norm_prod}")
    };
    fnv1a64(&key)
}

pub fn is_helper_process(exe_name_lower: &str) -> bool {
    if exe_name_lower.is_empty() {
        return true;
    }
    HELPER_PROCESS_SUBSTRINGS
        .iter()
        .any(|pat| exe_name_lower == *pat || exe_name_lower.contains(pat))
}

fn is_generic_label(label: &str) -> bool {
    let norm = label.trim().to_lowercase();
    norm.len() < 2
        || GENERIC_META_NAMES.iter().any(|g| *g == norm)
        || norm.ends_with(".exe")
}

fn clean_display_name(raw: &str) -> String {
    let trimmed = raw
        .trim()
        .trim_end_matches(".exe")
        .trim_end_matches(".EXE")
        .trim();
    trimmed.chars().take(80).collect()
}

fn humanize_exe_fallback(exe_name_raw: &str) -> String {
    let stripped_ext = if exe_name_raw.len() >= 4 && exe_name_raw[exe_name_raw.len() - 4..].eq_ignore_ascii_case(".exe") {
        &exe_name_raw[..exe_name_raw.len() - 4]
    } else {
        exe_name_raw
    };
    let stem = stripped_ext
        .trim_end_matches("-win64-shipping")
        .trim_end_matches("-win32-shipping")
        .trim_end_matches("-Win64-Shipping")
        .trim();
    if stem.is_empty() {
        return "Unknown App".to_string();
    }
    // Split camelCase / PascalCase boundaries and underscores/hyphens safely
    let mut spaced = String::with_capacity(stem.len() + 6);
    let chars: Vec<char> = stem.chars().collect();
    for i in 0..chars.len() {
        let c = chars[i];
        if c == '_' || c == '-' {
            spaced.push(' ');
            continue;
        }
        if i > 0 && c.is_uppercase() && chars[i - 1].is_lowercase() {
            spaced.push(' ');
        }
        spaced.push(c);
    }
    let words: Vec<String> = spaced
        .split_whitespace()
        .map(|w| {
            let mut ch = w.chars();
            match ch.next() {
                None => String::new(),
                Some(f) => f.to_uppercase().collect::<String>() + ch.as_str(),
            }
        })
        .collect();
    if words.is_empty() {
        "Unknown App".to_string()
    } else {
        words.join(" ")
    }
}

fn infer_category_from_metadata(display: &str, publisher: &str, role: &AppRole) -> ActivityCategory {
    if *role == AppRole::Game || *role == AppRole::GameClient {
        return ActivityCategory::Gaming;
    }
    if *role == AppRole::Launcher || *role == AppRole::System {
        return ActivityCategory::General;
    }
    let hay = format!("{} {}", display.to_lowercase(), publisher.to_lowercase());
    if ["riot", "valve", "hoyoverse", "epic games", "blizzard", "ubisoft", "electronic arts", "steam"]
        .iter()
        .any(|k| hay.contains(k))
        && !hay.contains("launcher")
    {
        return ActivityCategory::Gaming;
    }
    if ["visual studio", "jetbrains", "intellij", "pycharm", "terminal", "compiler", "docker", "github", "postman"]
        .iter()
        .any(|k| hay.contains(k))
    {
        return ActivityCategory::Development;
    }
    if ["blender", "photoshop", "figma", "resolve", "premiere", "illustrator", "unity", "godot", "unreal"]
        .iter()
        .any(|k| hay.contains(k))
    {
        return ActivityCategory::Creative;
    }
    if ["word", "obsidian", "notion", "libreoffice", "excel", "powerpoint", "writer"]
        .iter()
        .any(|k| hay.contains(k))
    {
        return ActivityCategory::Writing;
    }
    if ["chrome", "firefox", "edge", "brave", "safari", "browser", "zotero", "acrobat"]
        .iter()
        .any(|k| hay.contains(k))
    {
        return ActivityCategory::Research;
    }
    if ["discord", "slack", "teams", "zoom", "telegram", "whatsapp", "outlook", "mail"]
        .iter()
        .any(|k| hay.contains(k))
    {
        return ActivityCategory::Communication;
    }
    if ["spotify", "vlc", "music", "media player", "mpv", "plex"]
        .iter()
        .any(|k| hay.contains(k))
    {
        return ActivityCategory::Media;
    }
    ActivityCategory::Unknown
}

fn title_hint_display(window_title: &str) -> Option<String> {
    let raw = window_title.trim();
    if raw.is_empty() {
        return None;
    }
    let tail = raw.rsplit(&['-', '—', '–', '|'][..]).next()?.trim();
    if tail.len() >= 3 && tail.len() <= 48 && !is_generic_label(tail) {
        Some(tail.to_string())
    } else {
        None
    }
}

/// Reads PE VersionInfo strings (`ProductName`, `FileDescription`, `CompanyName`, `FileVersion`)
/// on Windows via native `version.dll` (zero external crates).
#[cfg(windows)]
pub fn read_pe_version_info(exe_path: &str) -> ExecutableMetadata {
    use std::ffi::c_void;
    use std::os::windows::ffi::OsStrExt;

    #[link(name = "version")]
    extern "system" {
        fn GetFileVersionInfoSizeW(lptstrfilename: *const u16, lpdwhandle: *mut u32) -> u32;
        fn GetFileVersionInfoW(
            lptstrfilename: *const u16,
            dwhandle: u32,
            dwlen: u32,
            lpdata: *mut c_void,
        ) -> i32;
        fn VerQueryValueW(
            pblock: *const c_void,
            lpsubblock: *const u16,
            lplpbuffer: *mut *mut c_void,
            pulen: *mut u32,
        ) -> i32;
    }

    if exe_path.trim().is_empty() || !Path::new(exe_path).is_file() {
        return ExecutableMetadata {
            source: "none".to_string(),
            ..Default::default()
        };
    }

    let wide_path: Vec<u16> = std::ffi::OsStr::new(exe_path)
        .encode_wide()
        .chain(std::iter::once(0))
        .collect();

    unsafe {
        let mut handle: u32 = 0;
        let size = GetFileVersionInfoSizeW(wide_path.as_ptr(), &mut handle);
        if size == 0 || size > 4 * 1024 * 1024 {
            return ExecutableMetadata {
                source: "none".to_string(),
                ..Default::default()
            };
        }
        let mut buf = vec![0u8; size as usize];
        if GetFileVersionInfoW(
            wide_path.as_ptr(),
            0,
            size,
            buf.as_mut_ptr() as *mut c_void,
        ) == 0
        {
            return ExecutableMetadata {
                source: "none".to_string(),
                ..Default::default()
            };
        }

        let query_str = |sub: &str| -> String {
            let wide_sub: Vec<u16> = std::ffi::OsStr::new(sub)
                .encode_wide()
                .chain(std::iter::once(0))
                .collect();
            let mut ptr: *mut c_void = std::ptr::null_mut();
            let mut len: u32 = 0;
            if VerQueryValueW(
                buf.as_ptr() as *const c_void,
                wide_sub.as_ptr(),
                &mut ptr,
                &mut len,
            ) == 0
                || ptr.is_null()
                || len == 0
            {
                return String::new();
            }
            let slice = std::slice::from_raw_parts(ptr as *const u16, len as usize);
            let end = slice.iter().position(|c| *c == 0).unwrap_or(slice.len());
            String::from_utf16_lossy(&slice[..end]).trim().to_string()
        };

        let mut langs: Vec<String> = Vec::new();
        let trans_sub: Vec<u16> = std::ffi::OsStr::new(r"\VarFileInfo\Translation")
            .encode_wide()
            .chain(std::iter::once(0))
            .collect();
        let mut tptr: *mut c_void = std::ptr::null_mut();
        let mut tlen: u32 = 0;
        if VerQueryValueW(
            buf.as_ptr() as *const c_void,
            trans_sub.as_ptr(),
            &mut tptr,
            &mut tlen,
        ) != 0
            && !tptr.is_null()
            && tlen >= 4
        {
            let pairs = (tlen as usize) / 4;
            let words = std::slice::from_raw_parts(tptr as *const u16, pairs * 2);
            for idx in 0..pairs.min(4) {
                langs.push(format!("{:04X}{:04X}", words[idx * 2], words[idx * 2 + 1]));
            }
        }
        for fallback in ["040904B0", "040904E4", "000004B0"] {
            if !langs.iter().any(|l| l.eq_ignore_ascii_case(fallback)) {
                langs.push(fallback.to_string());
            }
        }

        let pick = |field: &str| -> String {
            for lang in &langs {
                let val = query_str(&format!(r"\StringFileInfo\{lang}\{field}"));
                if !val.is_empty() {
                    return val;
                }
            }
            String::new()
        };

        let product_name = pick("ProductName");
        let file_description = pick("FileDescription");
        let company_name = pick("CompanyName");
        let file_version = pick("FileVersion");
        let found = !product_name.is_empty() || !file_description.is_empty() || !company_name.is_empty();
        ExecutableMetadata {
            product_name,
            file_description,
            company_name,
            file_version,
            source: if found { "pe_version_info" } else { "none" }.to_string(),
        }
    }
}

#[cfg(not(windows))]
pub fn read_pe_version_info(_exe_path: &str) -> ExecutableMetadata {
    ExecutableMetadata {
        source: "none".to_string(),
        ..Default::default()
    }
}

/// Pure multi-signal resolution function (testable without Windows APIs).
pub fn resolve_identity_with_metadata(
    exe_name: &str,
    exe_path: &str,
    window_title: &str,
    meta: &ExecutableMetadata,
    user_mappings: &[AppIdentityMapping],
    custom_rules_csv: &str,
) -> ResolvedAppIdentity {
    let exe_lower = exe_name.trim().to_lowercase();
    let path_lower = exe_path.trim().replace('/', "\\").to_lowercase();
    let helper = is_helper_process(&exe_lower);

    let verified = VERIFIED_APPS
        .iter()
        .find(|spec| spec.exe_names.iter().any(|n| *n == exe_lower));

    let product_clean = clean_display_name(&meta.product_name);
    let desc_clean = clean_display_name(&meta.file_description);
    let publisher = if !meta.company_name.trim().is_empty() {
        meta.company_name.trim().to_string()
    } else {
        verified.map(|v| v.publisher.to_string()).unwrap_or_default()
    };

    let app_id = compute_app_id(&path_lower, &exe_lower, &product_clean);

    // Priority 1: Explicit user-defined identity mapping (path match wins over filename match)
    let matched_mapping = user_mappings
        .iter()
        .find(|m| !path_lower.is_empty() && m.match_key.trim().replace('/', "\\").to_lowercase() == path_lower)
        .or_else(|| {
            user_mappings.iter().find(|m| {
                let k = m.match_key.trim().to_lowercase();
                !k.is_empty() && (k == exe_lower || k.trim_end_matches(".exe") == exe_lower.trim_end_matches(".exe"))
            })
        });

    let custom_cat = parse_custom_rules(custom_rules_csv)
        .into_iter()
        .find(|(k, _)| k == &exe_lower || k.trim_end_matches(".exe") == exe_lower.trim_end_matches(".exe"))
        .map(|(_, c)| c);

    if let Some(mapping) = matched_mapping {
        let cat = ActivityCategory::from_label(&mapping.category)
            .or(custom_cat)
            .or_else(|| verified.map(|v| v.category))
            .unwrap_or_else(|| infer_category_from_metadata(&mapping.display_name, &publisher, &AppRole::Application));
        let role = if cat == ActivityCategory::Gaming {
            AppRole::Game
        } else {
            verified.map(|v| v.role.clone()).unwrap_or(AppRole::Application)
        };
        return ResolvedAppIdentity {
            app_id,
            display_name: mapping.display_name.trim().to_string(),
            exe_name: exe_lower,
            exe_path: exe_path.to_string(),
            product_name: meta.product_name.clone(),
            publisher,
            file_version: meta.file_version.clone(),
            category: cat,
            role,
            confidence: ActivityConfidence::High,
            identity_source: "user_mapping".to_string(),
            is_helper_process: helper,
        };
    }

    // Priority 2: Verified application-specific identity (handles clients vs launchers vs games cleanly)
    if let Some(spec) = verified {
        let cat = custom_cat.unwrap_or(spec.category);
        return ResolvedAppIdentity {
            app_id,
            display_name: spec.display_name.to_string(),
            exe_name: exe_lower,
            exe_path: exe_path.to_string(),
            product_name: if product_clean.is_empty() {
                spec.display_name.to_string()
            } else {
                meta.product_name.clone()
            },
            publisher,
            file_version: meta.file_version.clone(),
            category: cat,
            role: spec.role.clone(),
            confidence: if spec.category == ActivityCategory::Research {
                ActivityConfidence::Medium
            } else {
                ActivityConfidence::High
            },
            identity_source: "verified_signature".to_string(),
            is_helper_process: helper,
        };
    }

    // Priority 3: Reliable PE VersionInfo metadata (ProductName -> FileDescription)
    let pe_label = if !is_generic_label(&product_clean) {
        Some(product_clean.clone())
    } else if !is_generic_label(&desc_clean) {
        Some(desc_clean.clone())
    } else {
        None
    };

    if let Some(label) = pe_label {
        let role = if custom_cat == Some(ActivityCategory::Gaming) {
            AppRole::Game
        } else if label.to_lowercase().contains("launcher") {
            AppRole::Launcher
        } else if helper {
            AppRole::Helper
        } else {
            AppRole::Application
        };
        let cat = custom_cat.unwrap_or_else(|| infer_category_from_metadata(&label, &publisher, &role));
        return ResolvedAppIdentity {
            app_id,
            display_name: label,
            exe_name: exe_lower,
            exe_path: exe_path.to_string(),
            product_name: meta.product_name.clone(),
            publisher,
            file_version: meta.file_version.clone(),
            category: cat,
            role,
            confidence: if cat == ActivityCategory::Unknown {
                ActivityConfidence::Medium
            } else {
                ActivityConfidence::High
            },
            identity_source: "pe_metadata".to_string(),
            is_helper_process: helper,
        };
    }

    // Priority 4: Contextual window-title tail hint (title itself is never stored!)
    if let Some(hint) = title_hint_display(window_title) {
        let role = if custom_cat == Some(ActivityCategory::Gaming) {
            AppRole::Game
        } else if helper {
            AppRole::Helper
        } else {
            AppRole::Application
        };
        let cat = custom_cat.unwrap_or_else(|| infer_category_from_metadata(&hint, &publisher, &role));
        return ResolvedAppIdentity {
            app_id,
            display_name: hint,
            exe_name: exe_lower,
            exe_path: exe_path.to_string(),
            product_name: meta.product_name.clone(),
            publisher,
            file_version: meta.file_version.clone(),
            category: cat,
            role,
            confidence: ActivityConfidence::Medium,
            identity_source: "contextual_title".to_string(),
            is_helper_process: helper,
        };
    }

    // Priority 5: Graceful executable name fallback (never parent folder like "Win64" or "Binaries")
    let fallback = humanize_exe_fallback(exe_name.trim());
    let role = if helper { AppRole::Helper } else { AppRole::Application };
    let cat = custom_cat.unwrap_or(ActivityCategory::Unknown);
    ResolvedAppIdentity {
        app_id,
        display_name: fallback,
        exe_name: exe_lower,
        exe_path: exe_path.to_string(),
        product_name: meta.product_name.clone(),
        publisher,
        file_version: meta.file_version.clone(),
        category: cat,
        role,
        confidence: ActivityConfidence::Low,
        identity_source: "exe_fallback".to_string(),
        is_helper_process: helper,
    }
}

/// Caching resolver so PE VersionInfo disk reads occur at most once per executable path.
pub struct AppIdentityResolver {
    meta_cache: Mutex<HashMap<String, ExecutableMetadata>>,
}

impl AppIdentityResolver {
    pub fn new() -> Self {
        Self {
            meta_cache: Mutex::new(HashMap::new()),
        }
    }

    pub fn resolve(
        &self,
        exe_name: &str,
        exe_path: &str,
        window_title: &str,
        user_mappings: &[AppIdentityMapping],
        custom_rules_csv: &str,
    ) -> ResolvedAppIdentity {
        let cache_key = if !exe_path.trim().is_empty() {
            exe_path.trim().to_lowercase()
        } else {
            exe_name.trim().to_lowercase()
        };
        let meta = {
            let cached = self.meta_cache.lock().unwrap().get(&cache_key).cloned();
            if let Some(m) = cached {
                m
            } else {
                let loaded = read_pe_version_info(exe_path);
                let mut guard = self.meta_cache.lock().unwrap();
                if guard.len() > 256 {
                    guard.clear();
                }
                guard.insert(cache_key, loaded.clone());
                loaded
            }
        };
        resolve_identity_with_metadata(
            exe_name,
            exe_path,
            window_title,
            &meta,
            user_mappings,
            custom_rules_csv,
        )
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn resolves_games_clients_launchers_and_productivity_accurately() {
        let empty = ExecutableMetadata::default();
        let val = resolve_identity_with_metadata("playValorant.exe", r"C:\Riot Games\VALORANT\live\playValorant.exe", "", &empty, &[], "");
        assert_eq!(val.display_name, "VALORANT");
        assert_eq!(val.role, AppRole::Game);
        assert_eq!(val.category, ActivityCategory::Gaming);

        let riot = resolve_identity_with_metadata("RiotClientServices.exe", r"C:\Riot Games\Riot Client\RiotClientServices.exe", "", &empty, &[], "");
        assert_eq!(riot.display_name, "Riot Client");
        assert_eq!(riot.role, AppRole::Launcher);
        assert_ne!(riot.category, ActivityCategory::Gaming);

        let lol_client = resolve_identity_with_metadata("LeagueClient.exe", "", "", &empty, &[], "");
        assert_eq!(lol_client.display_name, "League of Legends Client");
        assert_eq!(lol_client.role, AppRole::GameClient);

        let wu = resolve_identity_with_metadata("Wuthering Waves.exe", "", "", &empty, &[], "");
        assert_eq!(wu.display_name, "Wuthering Waves");
        assert_eq!(wu.role, AppRole::Game);

        let code = resolve_identity_with_metadata("Code.exe", "", "", &empty, &[], "");
        assert_eq!(code.display_name, "Visual Studio Code");
        assert_eq!(code.category, ActivityCategory::Development);

        let idea = resolve_identity_with_metadata("idea64.exe", "", "", &empty, &[], "");
        assert_eq!(idea.display_name, "IntelliJ IDEA");

        let chrome = resolve_identity_with_metadata("chrome.exe", "", "", &empty, &[], "");
        assert_eq!(chrome.display_name, "Google Chrome");
        assert_eq!(chrome.confidence, ActivityConfidence::Medium);

        let ff = resolve_identity_with_metadata("firefox.exe", "", "", &empty, &[], "");
        assert_eq!(ff.display_name, "Mozilla Firefox");
    }

    #[test]
    fn pe_metadata_beats_generic_exe_names_and_user_mapping_wins_all() {
        let meta = ExecutableMetadata {
            product_name: "Godot Engine 4".to_string(),
            file_description: "Godot".to_string(),
            company_name: "Godot Foundation".to_string(),
            file_version: "4.3.0".to_string(),
            source: "pe_version_info".to_string(),
        };
        let pe = resolve_identity_with_metadata("custom_editor_bin.exe", r"D:\Tools\Win64\custom_editor_bin.exe", "", &meta, &[], "");
        assert_eq!(pe.display_name, "Godot Engine 4");
        assert_eq!(pe.identity_source, "pe_metadata");
        assert_eq!(pe.category, ActivityCategory::Creative);

        let mapping = vec![AppIdentityMapping {
            match_key: r"D:\Tools\Win64\custom_editor_bin.exe".to_string(),
            display_name: "Thesis Level Editor".to_string(),
            category: "development".to_string(),
            excluded: false,
            updated_at_ms: 1000,
        }];
        let mapped = resolve_identity_with_metadata("custom_editor_bin.exe", r"D:\Tools\Win64\custom_editor_bin.exe", "", &meta, &mapping, "");
        assert_eq!(mapped.display_name, "Thesis Level Editor");
        assert_eq!(mapped.identity_source, "user_mapping");
        assert_eq!(mapped.category, ActivityCategory::Development);
    }

    #[test]
    fn distinguishes_unrelated_executables_sharing_filename_and_ignores_helpers() {
        let empty = ExecutableMetadata::default();
        let a = resolve_identity_with_metadata("app.exe", r"C:\SuiteA\Binaries\Win64\app.exe", "", &empty, &[], "");
        let b = resolve_identity_with_metadata("app.exe", r"C:\SuiteB\Binaries\Win64\app.exe", "", &empty, &[], "");
        assert_ne!(a.app_id, b.app_id);
        assert_ne!(a.display_name, "Win64");
        assert!(is_helper_process("steamwebhelper.exe"));
        assert!(is_helper_process("conhost.exe"));
        assert!(!is_helper_process("dota2.exe"));
    }

    #[test]
    fn falls_back_gracefully_with_title_hint_without_storing_generic_folder_name() {
        let empty = ExecutableMetadata::default();
        let hinted = resolve_identity_with_metadata(
            "launcher_bin.exe",
            r"D:\Games\Binaries\Win64\launcher_bin.exe",
            "Main Menu - Hollow Knight",
            &empty,
            &[],
            "",
        );
        assert_eq!(hinted.display_name, "Hollow Knight");
        assert_eq!(hinted.identity_source, "contextual_title");
    }
}
