use serde::{Deserialize, Serialize};
use std::collections::HashMap;
use std::fs;
use std::path::{Path, PathBuf};
use std::process::Command;
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Arc, Mutex};
use std::time::{Instant, SystemTime, UNIX_EPOCH};

#[cfg(windows)]
use std::os::windows::process::CommandExt;

#[cfg(windows)]
const CREATE_NO_WINDOW: u32 = 0x0800_0000;

fn default_app_type() -> String {
    "shortcut".to_string()
}

fn default_launch_mechanism() -> String {
    "shell_execute".to_string()
}

fn default_true() -> bool {
    true
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct AppEntry {
    pub id: String,
    pub display_name: String,
    pub target_path: String,
    pub source: String, // "start_menu" | "registry_app_paths" | "packaged_uwp" | "custom_dir" | "custom_entry" | "system_builtin"
    #[serde(default)]
    pub aliases: Vec<String>,
    #[serde(default)]
    pub discovered_at_sec: u64,
    #[serde(default = "default_true")]
    pub valid: bool,
    // Backward-compatible Phase 1A extensions
    #[serde(default = "default_app_type")]
    pub app_type: String, // "shortcut" | "win32" | "packaged" | "builtin" | "custom"
    #[serde(default = "default_launch_mechanism")]
    pub launch_mechanism: String, // "shell_execute" | "apps_folder" | "direct_spawn"
    #[serde(default)]
    pub aumid: Option<String>,
    #[serde(default)]
    pub arguments: Option<String>,
    #[serde(default)]
    pub working_dir: Option<String>,
    #[serde(default)]
    pub icon_key: Option<String>,
    #[serde(default)]
    pub launch_count: u32,
    #[serde(default)]
    pub last_launched_sec: u64,
}

#[derive(Debug, Clone, Serialize, Deserialize, Default)]
#[serde(rename_all = "camelCase")]
pub struct CustomAppConfig {
    #[serde(default)]
    pub custom_entries: Vec<CustomAppEntry>,
    #[serde(default)]
    pub custom_dirs: Vec<String>,
    #[serde(default)]
    pub custom_aliases: HashMap<String, Vec<String>>, // app_id -> extra aliases
    #[serde(default)]
    pub pinned_app_ids: Vec<String>, // explicit user-pinned launcher apps (preserves pin order)
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct CustomAppEntry {
    pub id: String,
    pub display_name: String,
    pub target_path: String,
    #[serde(default)]
    pub aliases: Vec<String>,
    #[serde(default)]
    pub arguments: Option<String>,
}

#[derive(Debug, Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct RegistryStatus {
    pub total_apps: usize,
    pub by_source: HashMap<String, usize>,
    pub indexing: bool,
    pub last_refreshed_sec: u64,
    pub loaded_from_cache: bool,
    pub custom_dirs: Vec<String>,
    pub custom_entries: Vec<CustomAppEntry>,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct ActionExecutionResult {
    pub ok: bool,
    pub status: String, // "launched" | "not_found" | "ambiguous" | "invalid_target" | "permission_denied" | "confirmation_required" | "failed"
    pub message: String,
    pub capability_id: String,
    pub provider: String,
    pub resolved_target: Option<String>,
    pub candidates: Vec<AppEntry>,
    pub resolve_ms: u64,
    pub exec_ms: u64,
    pub total_ms: u64,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct ExecutionAuditEntry {
    pub timestamp_sec: u64,
    pub intent: String,
    pub tier: u8,
    pub provider: String,
    pub capability_id: String,
    pub status: String,
    pub resolve_ms: u64,
    pub exec_ms: u64,
    pub total_ms: u64,
    pub detail: String,
}

fn now_sec() -> u64 {
    SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map(|d| d.as_secs())
        .unwrap_or(0)
}

fn app_data_root() -> PathBuf {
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

fn cache_file_path() -> PathBuf {
    app_data_root().join("app_registry_cache.json")
}

fn custom_config_path() -> PathBuf {
    app_data_root().join("custom_apps.json")
}

fn icons_cache_dir() -> PathBuf {
    app_data_root().join("app_icons")
}

fn sanitize_icon_key(id: &str) -> String {
    id.chars()
        .map(|c| if c.is_ascii_alphanumeric() { c } else { '_' })
        .take(64)
        .collect()
}

/// Safe Windows native launcher using ShellExecuteW (no cmd.exe shell-string concatenation!).
#[cfg(windows)]
fn shell_open_target(target: &str, args: Option<&str>, work_dir: Option<&str>) -> Result<(), String> {
    use std::ffi::OsStr;
    use std::os::windows::ffi::OsStrExt;
    use windows::core::PCWSTR;
    use windows::Win32::Foundation::HWND;
    use windows::Win32::UI::Shell::ShellExecuteW;
    use windows::Win32::UI::WindowsAndMessaging::SW_SHOWNORMAL;

    let to_wide = |s: &str| -> Vec<u16> { OsStr::new(s).encode_wide().chain(Some(0)).collect() };
    let verb = to_wide("open");
    let file = to_wide(target);
    let params = args.map(to_wide);
    let dir = work_dir.map(to_wide);

    let res = unsafe {
        ShellExecuteW(
            HWND(std::ptr::null_mut()),
            PCWSTR(verb.as_ptr()),
            PCWSTR(file.as_ptr()),
            params
                .as_ref()
                .map(|p| PCWSTR(p.as_ptr()))
                .unwrap_or(PCWSTR::null()),
            dir.as_ref()
                .map(|d| PCWSTR(d.as_ptr()))
                .unwrap_or(PCWSTR::null()),
            SW_SHOWNORMAL,
        )
    };

    // ShellExecuteW returns an HINSTANCE > 32 on success
    let code = res.0 as isize;
    if code > 32 {
        Ok(())
    } else {
        Err(format!("Windows ShellExecuteW rejected launch (code {code})"))
    }
}

#[cfg(not(windows))]
fn shell_open_target(target: &str, _args: Option<&str>, _work_dir: Option<&str>) -> Result<(), String> {
    Command::new("xdg-open")
        .arg(target)
        .spawn()
        .map(|_| ())
        .map_err(|e| e.to_string())
}

fn make_entry(
    id: String,
    display_name: String,
    target_path: String,
    source: &str,
    app_type: &str,
    launch_mechanism: &str,
    aliases: Vec<String>,
    ts: u64,
) -> AppEntry {
    let icon_key = Some(sanitize_icon_key(&id));
    AppEntry {
        id,
        display_name,
        target_path,
        source: source.to_string(),
        aliases,
        discovered_at_sec: ts,
        valid: true,
        app_type: app_type.to_string(),
        launch_mechanism: launch_mechanism.to_string(),
        aumid: None,
        arguments: None,
        working_dir: None,
        icon_key,
        launch_count: 0,
        last_launched_sec: 0,
    }
}

fn builtin_entries(ts: u64) -> Vec<AppEntry> {
    vec![
        make_entry(
            "builtin:calculator".to_string(),
            "Calculator".to_string(),
            "calc.exe".to_string(),
            "system_builtin",
            "builtin",
            "direct_spawn",
            vec!["calc".into(), "calculator".into(), "kalkulator".into()],
            ts,
        ),
        make_entry(
            "builtin:notepad".to_string(),
            "Notepad".to_string(),
            "notepad.exe".to_string(),
            "system_builtin",
            "builtin",
            "direct_spawn",
            vec!["notepad".into()],
            ts,
        ),
        make_entry(
            "builtin:explorer".to_string(),
            "File Explorer".to_string(),
            "explorer.exe".to_string(),
            "system_builtin",
            "builtin",
            "direct_spawn",
            vec!["explorer".into(), "file explorer".into(), "files".into()],
            ts,
        ),
        make_entry(
            "builtin:terminal".to_string(),
            "Windows Terminal".to_string(),
            "wt.exe".to_string(),
            "system_builtin",
            "builtin",
            "direct_spawn",
            vec!["terminal".into(), "wt".into(), "windows terminal".into()],
            ts,
        ),
        make_entry(
            "builtin:taskmgr".to_string(),
            "Task Manager".to_string(),
            "taskmgr.exe".to_string(),
            "system_builtin",
            "builtin",
            "direct_spawn",
            vec!["task manager".into(), "taskmgr".into()],
            ts,
        ),
        make_entry(
            "builtin:settings".to_string(),
            "Windows Settings".to_string(),
            "ms-settings:".to_string(),
            "system_builtin",
            "builtin",
            "shell_execute",
            vec!["windows settings".into(), "win settings".into(), "settings".into(), "system settings".into()],
            ts,
        ),
    ]
}

fn enrich_common_aliases(display_lower: &str, aliases: &mut Vec<String>) {
    let pairs: &[(&str, &[&str])] = &[
        ("google chrome", &["chrome"]),
        ("visual studio code", &["vscode", "vs code", "code"]),
        ("antigravity", &["antigravity", "agy"]),
        ("microsoft edge", &["edge", "msedge"]),
        ("mozilla firefox", &["firefox"]),
        ("microsoft word", &["word", "ms word", "winword"]),
        ("microsoft excel", &["excel", "ms excel"]),
        ("microsoft powerpoint", &["powerpoint", "ms powerpoint", "ppt"]),
        ("file explorer", &["explorer", "files"]),
        ("notepad", &["notepad"]),
        ("spotify", &["spotify"]),
        ("discord", &["discord"]),
        ("steam", &["steam"]),
        ("blender", &["blender"]),
        ("whatsapp", &["whatsapp", "wa"]),
        ("telegram", &["telegram", "tg"]),
        ("obs studio", &["obs"]),
        ("vlc media player", &["vlc"]),
        ("adobe photoshop", &["photoshop", "ps"]),
        ("figma", &["figma"]),
        ("notion", &["notion"]),
        ("slack", &["slack"]),
    ];
    for (needle, extras) in pairs {
        if display_lower.contains(needle) {
            for e in *extras {
                if !aliases.iter().any(|a| a == e) {
                    aliases.push((*e).to_string());
                }
            }
        }
    }
}

fn scan_start_menu_dir(dir: &Path, ts: u64, out: &mut Vec<AppEntry>, depth: u8) {
    if depth > 3 || !dir.is_dir() {
        return;
    }
    let Ok(read_dir) = fs::read_dir(dir) else {
        return;
    };
    for entry in read_dir.flatten() {
        let path = entry.path();
        if path.is_dir() {
            scan_start_menu_dir(&path, ts, out, depth + 1);
            continue;
        }
        let ext = path
            .extension()
            .and_then(|e| e.to_str())
            .unwrap_or("")
            .to_lowercase();
        if ext != "lnk" && ext != "appref-ms" {
            continue;
        }
        let Some(stem) = path.file_stem().and_then(|s| s.to_str()) else {
            continue;
        };
        let display = stem.trim().to_string();
        let lower = display.to_lowercase();
        if display.is_empty()
            || lower.contains("uninstall")
            || lower.contains("readme")
            || lower.contains("help")
            || lower.contains("license")
            || lower.contains("website")
        {
            continue;
        }
        let mut aliases = vec![lower.clone()];
        enrich_common_aliases(&lower, &mut aliases);
        let id = format!("lnk:{}", lower.replace(' ', "_"));
        out.push(make_entry(
            id,
            display,
            path.to_string_lossy().to_string(),
            "start_menu",
            "shortcut",
            "shell_execute",
            aliases,
            ts,
        ));
    }
}

/// Source C: Native Win32 Registry `App Paths` (HKCU & HKLM) — zero subprocesses!
#[cfg(windows)]
fn discover_registry_app_paths(ts: u64) -> Vec<AppEntry> {
    use std::ffi::OsStr;
    use std::os::windows::ffi::OsStrExt;
    use windows::core::PCWSTR;
    use windows::Win32::System::Registry::{
        RegCloseKey, RegEnumKeyExW, RegOpenKeyExW, RegQueryValueExW, HKEY, HKEY_CURRENT_USER,
        HKEY_LOCAL_MACHINE, KEY_READ, REG_EXPAND_SZ, REG_SZ, REG_VALUE_TYPE,
    };

    let mut out = Vec::new();
    let subkey: Vec<u16> = OsStr::new(r"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths")
        .encode_wide()
        .chain(Some(0))
        .collect();

    for root in [HKEY_CURRENT_USER, HKEY_LOCAL_MACHINE] {
        let mut hkey = HKEY::default();
        let opened = unsafe { RegOpenKeyExW(root, PCWSTR(subkey.as_ptr()), 0, KEY_READ, &mut hkey) };
        if opened.is_err() {
            continue;
        }
        let mut index: u32 = 0;
        loop {
            let mut name_buf = [0u16; 260];
            let mut name_len = name_buf.len() as u32;
            let enum_res = unsafe {
                RegEnumKeyExW(
                    hkey,
                    index,
                    windows::core::PWSTR(name_buf.as_mut_ptr()),
                    &mut name_len,
                    None,
                    windows::core::PWSTR::null(),
                    None,
                    None,
                )
            };
            if enum_res.is_err() {
                break;
            }
            index += 1;
            let key_name = String::from_utf16_lossy(&name_buf[..name_len as usize]);
            if !key_name.to_lowercase().ends_with(".exe") {
                continue;
            }
            let child_wide: Vec<u16> = OsStr::new(&key_name)
                .encode_wide()
                .chain(Some(0))
                .collect();
            let mut child_key = HKEY::default();
            if unsafe { RegOpenKeyExW(hkey, PCWSTR(child_wide.as_ptr()), 0, KEY_READ, &mut child_key) }
                .is_err()
            {
                continue;
            }
            let mut val_buf = vec![0u8; 1024];
            let mut val_len = val_buf.len() as u32;
            let mut val_type = REG_VALUE_TYPE(0);
            let qres = unsafe {
                RegQueryValueExW(
                    child_key,
                    PCWSTR::null(),
                    None,
                    Some(&mut val_type),
                    Some(val_buf.as_mut_ptr()),
                    Some(&mut val_len),
                )
            };
            unsafe {
                let _ = RegCloseKey(child_key);
            }
            if qres.is_err() || (val_type != REG_SZ && val_type != REG_EXPAND_SZ) || val_len < 2 {
                continue;
            }
            let u16_slice: Vec<u16> = val_buf[..val_len as usize]
                .chunks_exact(2)
                .map(|c| u16::from_le_bytes([c[0], c[1]]))
                .collect();
            let raw_path = String::from_utf16_lossy(&u16_slice)
                .trim_end_matches('\0')
                .trim()
                .trim_matches('"')
                .to_string();
            let expanded = expand_env_vars(&raw_path);
            let p = Path::new(&expanded);
            if expanded.is_empty() || !p.is_file() {
                continue;
            }
            let parent_dir = p.parent().map(|d| d.to_string_lossy().to_string());
            let stem = key_name.trim_end_matches(".exe").trim_end_matches(".EXE");
            let display = prettify_exe_name(stem);
            let lower = display.to_lowercase();
            let mut aliases = vec![lower.clone(), stem.to_lowercase()];
            enrich_common_aliases(&lower, &mut aliases);
            let id = format!("reg:{}", stem.to_lowercase());
            let mut entry = make_entry(
                id,
                display,
                expanded,
                "registry_app_paths",
                "win32",
                "shell_execute",
                aliases,
                ts,
            );
            entry.working_dir = parent_dir;
            out.push(entry);
        }
        unsafe {
            let _ = RegCloseKey(hkey);
        }
    }
    out
}

#[cfg(not(windows))]
fn discover_registry_app_paths(_ts: u64) -> Vec<AppEntry> {
    Vec::new()
}

fn expand_env_vars(raw: &str) -> String {
    let mut out = raw.to_string();
    for var in ["ProgramFiles", "ProgramFiles(x86)", "LOCALAPPDATA", "APPDATA", "SystemRoot", "WINDIR"] {
        let token = format!("%{var}%");
        if out.to_lowercase().contains(&token.to_lowercase()) {
            if let Ok(val) = std::env::var(var) {
                // Case-insensitive replace
                let low = out.to_lowercase();
                let tok_low = token.to_lowercase();
                if let Some(idx) = low.find(&tok_low) {
                    out.replace_range(idx..idx + token.len(), &val);
                }
            }
        }
    }
    out
}

fn prettify_exe_name(stem: &str) -> String {
    let mut chars = stem.chars();
    match chars.next() {
        Some(first) => first.to_uppercase().collect::<String>() + chars.as_str(),
        None => stem.to_string(),
    }
}

/// Source B: Windows Packaged Applications (UWP / MSIX / Microsoft Store) via `Get-StartApps`.
/// Runs only during background discovery (never on the launch path).
#[cfg(windows)]
fn discover_packaged_uwp_apps(ts: u64) -> Vec<AppEntry> {
    let out = Command::new("powershell.exe")
        .args([
            "-NoProfile",
            "-NonInteractive",
            "-Command",
            "Get-StartApps | Where-Object { $_.AppID -like '*!*' } | ForEach-Object { ($_.Name -replace '[\\r\\n\\t]+',' ') + \"`t\" + $_.AppID }",
        ])
        .creation_flags(CREATE_NO_WINDOW)
        .output();

    let Ok(output) = out else {
        return Vec::new();
    };
    if !output.status.success() {
        return Vec::new();
    }
    let text = String::from_utf8_lossy(&output.stdout);
    let mut results = Vec::new();
    for line in text.lines() {
        let Some((raw_name, raw_aumid)) = line.split_once('\t') else {
            continue;
        };
        let name = raw_name.trim().to_string();
        let aumid = raw_aumid.trim().to_string();
        if name.is_empty() || aumid.is_empty() {
            continue;
        }
        let lower = name.to_lowercase();
        if lower.contains("uninstall") || lower.contains("get help") {
            continue;
        }
        let mut aliases = vec![lower.clone()];
        enrich_common_aliases(&lower, &mut aliases);
        let id = format!("uwp:{}", sanitize_icon_key(&aumid));
        let mut entry = make_entry(
            id,
            name,
            format!("shell:AppsFolder\\{aumid}"),
            "packaged_uwp",
            "packaged",
            "apps_folder",
            aliases,
            ts,
        );
        entry.aumid = Some(aumid);
        results.push(entry);
    }
    results
}

#[cfg(not(windows))]
fn discover_packaged_uwp_apps(_ts: u64) -> Vec<AppEntry> {
    Vec::new()
}

/// Source D: Shallow scan (depth <= 2) of user-configured custom directories (never crawls full disks).
fn scan_custom_dir(dir: &Path, ts: u64, out: &mut Vec<AppEntry>, depth: u8) {
    if depth > 2 || !dir.is_dir() {
        return;
    }
    let Ok(read_dir) = fs::read_dir(dir) else {
        return;
    };
    for entry in read_dir.flatten() {
        let path = entry.path();
        if path.is_dir() {
            scan_custom_dir(&path, ts, out, depth + 1);
            continue;
        }
        let ext = path
            .extension()
            .and_then(|e| e.to_str())
            .unwrap_or("")
            .to_lowercase();
        if ext != "exe" && ext != "lnk" {
            continue;
        }
        let Some(stem) = path.file_stem().and_then(|s| s.to_str()) else {
            continue;
        };
        let lower = stem.to_lowercase();
        if lower.contains("unins") || lower.contains("setup") || lower.contains("crash") || lower.contains("updater") {
            continue;
        }
        let display = prettify_exe_name(stem);
        let mut aliases = vec![lower.clone()];
        enrich_common_aliases(&lower, &mut aliases);
        let id = format!("cdir:{}", sanitize_icon_key(&path.to_string_lossy()));
        out.push(make_entry(
            id,
            display,
            path.to_string_lossy().to_string(),
            "custom_dir",
            if ext == "exe" { "win32" } else { "shortcut" },
            "shell_execute",
            aliases,
            ts,
        ));
    }
}

fn load_custom_config() -> CustomAppConfig {
    fs::read_to_string(custom_config_path())
        .ok()
        .and_then(|raw| serde_json::from_str::<CustomAppConfig>(&raw).ok())
        .unwrap_or_default()
}

fn save_custom_config(cfg: &CustomAppConfig) -> Result<(), String> {
    let path = custom_config_path();
    if let Some(parent) = path.parent() {
        fs::create_dir_all(parent).map_err(|e| e.to_string())?;
    }
    let tmp = path.with_extension("json.tmp");
    let json = serde_json::to_string_pretty(cfg).map_err(|e| e.to_string())?;
    fs::write(&tmp, json).map_err(|e| e.to_string())?;
    fs::rename(&tmp, &path).map_err(|e| e.to_string())
}

fn discover_installed_apps(
    custom_cfg: &CustomAppConfig,
    prev_entries: &[AppEntry],
    include_packaged: bool,
) -> Vec<AppEntry> {
    let ts = now_sec();
    let prev_stats: HashMap<String, (u32, u64)> = prev_entries
        .iter()
        .map(|e| (e.id.clone(), (e.launch_count, e.last_launched_sec)))
        .collect();

    let mut entries: Vec<AppEntry> = Vec::new();
    let mut seen_name: HashMap<String, usize> = HashMap::new();
    let mut seen_alias: HashMap<String, usize> = HashMap::new();

    let mut push_dedup = |mut item: AppEntry| {
        if let Some((cnt, last)) = prev_stats.get(&item.id) {
            item.launch_count = *cnt;
            item.last_launched_sec = *last;
        }
        if let Some(extra_aliases) = custom_cfg.custom_aliases.get(&item.id) {
            for a in extra_aliases {
                let al = a.trim().to_lowercase();
                if !al.is_empty() && !item.aliases.contains(&al) {
                    item.aliases.push(al);
                }
            }
        }
        let key = item.display_name.trim().to_lowercase();
        // Deduplicate by display_name AND prevent lower-priority Registry App Paths / UWP stubs
        // (e.g. `reg:chrome` vs Start Menu `Google Chrome`) from causing false launch ambiguity.
        let existing_idx = seen_name.get(&key).copied().or_else(|| {
            if item.source == "registry_app_paths" || item.source == "packaged_uwp" {
                seen_alias.get(&key).copied().or_else(|| {
                    item.aliases.iter().find_map(|a| seen_alias.get(a).copied())
                })
            } else {
                None
            }
        });
        if let Some(idx) = existing_idx {
            // Merge aliases into the higher-priority entry
            for a in item.aliases {
                if !entries[idx].aliases.contains(&a) {
                    entries[idx].aliases.push(a.clone());
                }
                seen_alias.entry(a).or_insert(idx);
            }
            seen_name.entry(key).or_insert(idx);
        } else {
            let idx = entries.len();
            seen_name.insert(key.clone(), idx);
            seen_alias.entry(key).or_insert(idx);
            for a in &item.aliases {
                seen_alias.entry(a.clone()).or_insert(idx);
            }
            entries.push(item);
        }
    };

    // Priority order: Custom entries > Builtins > Start Menu > Registry App Paths > Custom Dirs > Packaged UWP
    for c in &custom_cfg.custom_entries {
        let mut aliases = vec![c.display_name.to_lowercase()];
        for a in &c.aliases {
            let al = a.trim().to_lowercase();
            if !al.is_empty() && !aliases.contains(&al) {
                aliases.push(al);
            }
        }
        let mut entry = make_entry(
            c.id.clone(),
            c.display_name.clone(),
            c.target_path.clone(),
            "custom_entry",
            "custom",
            "shell_execute",
            aliases,
            ts,
        );
        entry.arguments = c.arguments.clone();
        entry.valid = Path::new(&c.target_path).exists() || c.target_path.starts_with("shell:");
        push_dedup(entry);
    }

    for b in builtin_entries(ts) {
        push_dedup(b);
    }

    let mut roots: Vec<PathBuf> = Vec::new();
    if let Ok(appdata) = std::env::var("APPDATA") {
        roots.push(PathBuf::from(appdata).join("Microsoft\\Windows\\Start Menu\\Programs"));
    }
    if let Ok(progdata) = std::env::var("PROGRAMDATA") {
        roots.push(PathBuf::from(progdata).join("Microsoft\\Windows\\Start Menu\\Programs"));
    }
    let mut start_menu = Vec::new();
    for root in roots {
        scan_start_menu_dir(&root, ts, &mut start_menu, 0);
    }
    for item in start_menu {
        push_dedup(item);
    }

    for reg_item in discover_registry_app_paths(ts) {
        push_dedup(reg_item);
    }

    let mut cdir_items = Vec::new();
    for dir in &custom_cfg.custom_dirs {
        let p = Path::new(dir);
        if p.is_dir() {
            scan_custom_dir(p, ts, &mut cdir_items, 0);
        }
    }
    for item in cdir_items {
        push_dedup(item);
    }

    if include_packaged {
        for uwp in discover_packaged_uwp_apps(ts) {
            push_dedup(uwp);
        }
    }

    entries.sort_by(|a, b| a.display_name.to_lowercase().cmp(&b.display_name.to_lowercase()));
    entries
}

/// Lightweight deterministic + fuzzy scoring (zero allocations on hot path).
pub fn score_app_match(entry: &AppEntry, query_lower: &str) -> Option<i32> {
    if !entry.valid {
        return None;
    }
    let name_low = entry.display_name.to_lowercase();
    let recency_boost = (entry.launch_count.min(20) as i32) * 5;

    if name_low == query_lower || entry.aliases.iter().any(|a| a == query_lower) {
        return Some(1000 + recency_boost);
    }
    if name_low.starts_with(query_lower) || entry.aliases.iter().any(|a| a.starts_with(query_lower)) {
        return Some(750 + recency_boost);
    }
    if name_low.contains(query_lower) || entry.aliases.iter().any(|a| a.contains(query_lower)) {
        return Some(500 + recency_boost);
    }
    // Ordered subsequence fuzzy match (e.g., "vsc" -> "visual studio code", "spt" -> "spotify")
    if query_lower.len() >= 2 && is_subsequence(query_lower, &name_low) {
        return Some(250 + recency_boost);
    }
    None
}

fn is_subsequence(needle: &str, haystack: &str) -> bool {
    let mut h_chars = haystack.chars();
    for n in needle.chars() {
        if !h_chars.any(|h| h == n) {
            return false;
        }
    }
    true
}

#[derive(Debug, Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct RunningWindow {
    pub hwnd: isize,
    pub pid: u32,
    pub title: String,
    pub exe_path: String,
    pub exe_name: String,
    pub minimized: bool,
}

/// Enumerate visible, top-level application windows via Win32 `EnumWindows` + `QueryFullProcessImageNameW`.
#[cfg(windows)]
pub fn enumerate_visible_windows() -> Vec<RunningWindow> {
    use windows::core::PWSTR;
    use windows::Win32::Foundation::{BOOL, CloseHandle, HWND, LPARAM};
    use windows::Win32::Graphics::Dwm::{DwmGetWindowAttribute, DWMWA_CLOAKED};
    use windows::Win32::System::Threading::{
        OpenProcess, QueryFullProcessImageNameW, PROCESS_NAME_WIN32,
        PROCESS_QUERY_LIMITED_INFORMATION,
    };
    use windows::Win32::UI::WindowsAndMessaging::{
        EnumWindows, GetAncestor, GetWindowTextLengthW, GetWindowTextW, GetWindowThreadProcessId,
        IsIconic, IsWindowVisible, GA_ROOT,
    };

    unsafe extern "system" fn enum_proc(hwnd: HWND, lparam: LPARAM) -> BOOL {
        let list = &mut *(lparam.0 as *mut Vec<RunningWindow>);
        if !IsWindowVisible(hwnd).as_bool() {
            return BOOL(1);
        }
        if GetAncestor(hwnd, GA_ROOT) != hwnd {
            return BOOL(1);
        }
        // Skip DWM-cloaked background UWP / other-virtual-desktop windows (e.g. dormant Settings/Calculator shells).
        let mut cloaked: u32 = 0;
        let _ = DwmGetWindowAttribute(
            hwnd,
            DWMWA_CLOAKED,
            &mut cloaked as *mut u32 as *mut std::ffi::c_void,
            std::mem::size_of::<u32>() as u32,
        );
        if cloaked != 0 {
            return BOOL(1);
        }
        let len = GetWindowTextLengthW(hwnd);
        if len <= 0 {
            return BOOL(1);
        }
        let mut title_buf = vec![0u16; (len + 1) as usize];
        let copied = GetWindowTextW(hwnd, &mut title_buf);
        if copied <= 0 {
            return BOOL(1);
        }
        let title = String::from_utf16_lossy(&title_buf[..copied as usize]).trim().to_string();
        if title.is_empty()
            || title == "Program Manager"
            || title == "Windows Input Experience"
            || title.starts_with("Friday Desktop")
        {
            return BOOL(1);
        }

        let mut pid: u32 = 0;
        GetWindowThreadProcessId(hwnd, Some(&mut pid));
        if pid == 0 {
            return BOOL(1);
        }

        let mut exe_path = String::new();
        if let Ok(proc_handle) = OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, false, pid) {
            let mut path_buf = vec![0u16; 520];
            let mut size = path_buf.len() as u32;
            if QueryFullProcessImageNameW(
                proc_handle,
                PROCESS_NAME_WIN32,
                PWSTR(path_buf.as_mut_ptr()),
                &mut size,
            )
            .is_ok()
            {
                exe_path = String::from_utf16_lossy(&path_buf[..size as usize]);
            }
            let _ = CloseHandle(proc_handle);
        }

        let exe_name = Path::new(&exe_path)
            .file_stem()
            .and_then(|s| s.to_str())
            .unwrap_or("")
            .to_lowercase();
        if exe_name == "friday-desktop" || exe_name == "friday_desktop" || exe_name == "applicationframehost" && title.is_empty() {
            return BOOL(1);
        }

        let minimized = IsIconic(hwnd).as_bool();
        list.push(RunningWindow {
            hwnd: hwnd.0 as isize,
            pid,
            title,
            exe_path,
            exe_name,
            minimized,
        });
        BOOL(1)
    }

    let mut windows_out: Vec<RunningWindow> = Vec::new();
    unsafe {
        let _ = EnumWindows(Some(enum_proc), LPARAM(&mut windows_out as *mut _ as isize));
    }
    windows_out
}

#[cfg(not(windows))]
pub fn enumerate_visible_windows() -> Vec<RunningWindow> {
    Vec::new()
}

/// Multi-signal window-to-app matcher (exact exe path > exe stem > display name/alias in title).
pub fn find_matching_window(entry: &AppEntry, windows: &[RunningWindow]) -> Option<RunningWindow> {
    let target_low = entry.target_path.to_lowercase();
    let target_exe_stem = Path::new(&entry.target_path)
        .file_stem()
        .and_then(|s| s.to_str())
        .unwrap_or("")
        .to_lowercase();
    let display_low = entry.display_name.to_lowercase();

    let mut best: Option<(i32, &RunningWindow)> = None;
    for w in windows {
        let mut score = 0i32;
        if !w.exe_path.is_empty() && target_low.ends_with(".exe") && w.exe_path.to_lowercase() == target_low {
            score = 100;
        } else if !w.exe_name.is_empty()
            && ((target_low.ends_with(".exe") && w.exe_name == target_exe_stem)
                || w.exe_name == display_low.replace(' ', "")
                || entry.aliases.iter().any(|a| a.len() >= 3 && w.exe_name == *a))
        {
            score = 75;
        } else {
            let title_low = w.title.to_lowercase();
            if title_low == display_low
                || title_low.contains(&display_low)
                || entry.aliases.iter().any(|a| a.len() >= 4 && title_low.contains(a))
            {
                score = 50;
            }
        }
        if score > 0 {
            if best.map(|(b, _)| score > b).unwrap_or(true) {
                best = Some((score, w));
            }
        }
    }
    best.map(|(_, w)| w.clone())
}

/// Safely restore & bring an existing window to the foreground using `AttachThreadInput`
/// so Windows foreground focus lock does not silently deny activation.
#[cfg(windows)]
fn focus_hwnd(hwnd_raw: isize) -> Result<bool, String> {
    use windows::Win32::Foundation::HWND;
    let hwnd = HWND(hwnd_raw as *mut _);
    Ok(crate::window_manager::force_foreground_window(hwnd))
}

#[cfg(not(windows))]
fn focus_hwnd(_hwnd_raw: isize) -> Result<bool, String> {
    Ok(false)
}

/// Gracefully request an application window to close via `WM_CLOSE` (never force-kills!).
#[cfg(windows)]
fn graceful_close_hwnd(hwnd_raw: isize) -> Result<(), String> {
    use windows::Win32::Foundation::{HWND, LPARAM, WPARAM};
    use windows::Win32::UI::WindowsAndMessaging::{PostMessageW, WM_CLOSE};
    let hwnd = HWND(hwnd_raw as *mut _);
    unsafe { PostMessageW(hwnd, WM_CLOSE, WPARAM(0), LPARAM(0)).map_err(|e| e.to_string()) }
}

#[cfg(not(windows))]
fn graceful_close_hwnd(_hwnd_raw: isize) -> Result<(), String> {
    Ok(())
}

/// Extract a 32x32 32-bit BGRA BMP icon from a Windows file/shortcut via native `SHGetFileInfoW` + `GetDIBits`,
/// caching it separately on disk in `%APPDATA%\friday-desktop\app_icons\<key>.bmp` (zero extra crates!).
#[cfg(windows)]
pub(crate) fn extract_and_cache_icon_bmp(target_path: &str, icon_key: &str) -> Option<String> {
    use base64::{engine::general_purpose::STANDARD as B64, Engine as _};
    use std::ffi::OsStr;
    use std::os::windows::ffi::OsStrExt;
    use windows::core::PCWSTR;
    use windows::Win32::Graphics::Gdi::{
        CreateCompatibleDC, DeleteDC, DeleteObject, GetDIBits, GetObjectW, BITMAP, BITMAPINFO,
        BITMAPINFOHEADER, BI_RGB, DIB_RGB_COLORS,
    };
    use windows::Win32::UI::Shell::{SHGetFileInfoW, SHFILEINFOW, SHGFI_ICON, SHGFI_LARGEICON};
    use windows::Win32::UI::WindowsAndMessaging::{DestroyIcon, GetIconInfo, ICONINFO};

    let dir = icons_cache_dir();
    let cache_file = dir.join(format!("{icon_key}.bmp"));
    if let Ok(bytes) = fs::read(&cache_file) {
        if bytes.len() > 54 {
            return Some(format!("data:image/bmp;base64,{}", B64.encode(bytes)));
        }
    }

    if !Path::new(target_path).exists() {
        return None;
    }

    let wide: Vec<u16> = OsStr::new(target_path).encode_wide().chain(Some(0)).collect();
    let mut shfi = SHFILEINFOW::default();
    let res = unsafe {
        SHGetFileInfoW(
            PCWSTR(wide.as_ptr()),
            windows::Win32::Storage::FileSystem::FILE_FLAGS_AND_ATTRIBUTES(0),
            Some(&mut shfi),
            std::mem::size_of::<SHFILEINFOW>() as u32,
            SHGFI_ICON | SHGFI_LARGEICON,
        )
    };
    if res == 0 || shfi.hIcon.0.is_null() {
        return None;
    }

    let bmp_bytes = unsafe {
        let mut icon_info = ICONINFO::default();
        let out = if GetIconInfo(shfi.hIcon, &mut icon_info).is_ok() && !icon_info.hbmColor.0.is_null() {
            let mut bm = BITMAP::default();
            let got_obj = GetObjectW(
                icon_info.hbmColor,
                std::mem::size_of::<BITMAP>() as i32,
                Some(&mut bm as *mut BITMAP as *mut _),
            );
            let pixels_bmp = if got_obj > 0 && bm.bmWidth > 0 && bm.bmHeight > 0 {
                let w = bm.bmWidth.min(48) as u32;
                let h = bm.bmHeight.min(48) as u32;
                let mut bmi = BITMAPINFO {
                    bmiHeader: BITMAPINFOHEADER {
                        biSize: std::mem::size_of::<BITMAPINFOHEADER>() as u32,
                        biWidth: w as i32,
                        biHeight: h as i32, // bottom-up BMP
                        biPlanes: 1,
                        biBitCount: 32,
                        biCompression: BI_RGB.0,
                        biSizeImage: w * h * 4,
                        ..Default::default()
                    },
                    ..Default::default()
                };
                let mut pixels = vec![0u8; (w * h * 4) as usize];
                let hdc = CreateCompatibleDC(None);
                let lines = GetDIBits(
                    hdc,
                    icon_info.hbmColor,
                    0,
                    h,
                    Some(pixels.as_mut_ptr() as *mut _),
                    &mut bmi,
                    DIB_RGB_COLORS,
                );
                let _ = DeleteDC(hdc);
                if lines > 0 {
                    let file_size = 54 + pixels.len() as u32;
                    let mut bmp = Vec::with_capacity(file_size as usize);
                    // 14-byte BITMAPFILEHEADER
                    bmp.extend_from_slice(b"BM");
                    bmp.extend_from_slice(&file_size.to_le_bytes());
                    bmp.extend_from_slice(&0u32.to_le_bytes());
                    bmp.extend_from_slice(&54u32.to_le_bytes());
                    // 40-byte BITMAPINFOHEADER
                    bmp.extend_from_slice(&40u32.to_le_bytes());
                    bmp.extend_from_slice(&(w as i32).to_le_bytes());
                    bmp.extend_from_slice(&(h as i32).to_le_bytes());
                    bmp.extend_from_slice(&1u16.to_le_bytes());
                    bmp.extend_from_slice(&32u16.to_le_bytes());
                    bmp.extend_from_slice(&0u32.to_le_bytes());
                    bmp.extend_from_slice(&(pixels.len() as u32).to_le_bytes());
                    bmp.extend_from_slice(&0i32.to_le_bytes());
                    bmp.extend_from_slice(&0i32.to_le_bytes());
                    bmp.extend_from_slice(&0u32.to_le_bytes());
                    bmp.extend_from_slice(&0u32.to_le_bytes());
                    bmp.extend_from_slice(&pixels);
                    Some(bmp)
                } else {
                    None
                }
            } else {
                None
            };
            if !icon_info.hbmColor.0.is_null() {
                let _ = DeleteObject(icon_info.hbmColor);
            }
            if !icon_info.hbmMask.0.is_null() {
                let _ = DeleteObject(icon_info.hbmMask);
            }
            pixels_bmp
        } else {
            None
        };
        let _ = DestroyIcon(shfi.hIcon);
        out
    }?;

    let _ = fs::create_dir_all(&dir);
    let _ = fs::write(&cache_file, &bmp_bytes);
    Some(format!("data:image/bmp;base64,{}", B64.encode(&bmp_bytes)))
}

#[cfg(not(windows))]
pub(crate) fn extract_and_cache_icon_bmp(_target_path: &str, _icon_key: &str) -> Option<String> {
    None
}

pub struct LocalActionEngine {
    registry: Arc<Mutex<Vec<AppEntry>>>,
    custom_cfg: Arc<Mutex<CustomAppConfig>>,
    audit_log: Mutex<Vec<ExecutionAuditEntry>>,
    indexing: Arc<AtomicBool>,
    last_refreshed_sec: Arc<Mutex<u64>>,
    loaded_from_cache: bool,
}

impl LocalActionEngine {
    pub fn new() -> Self {
        let custom_cfg = load_custom_config();
        let (initial, loaded_from_cache) = Self::load_cache_from_disk(&cache_file_path(), &custom_cfg);
        let last_ts = initial.iter().map(|e| e.discovered_at_sec).max().unwrap_or(0);

        let engine = Self {
            registry: Arc::new(Mutex::new(initial)),
            custom_cfg: Arc::new(Mutex::new(custom_cfg)),
            audit_log: Mutex::new(Vec::new()),
            indexing: Arc::new(AtomicBool::new(false)),
            last_refreshed_sec: Arc::new(Mutex::new(last_ts)),
            loaded_from_cache,
        };

        // Non-blocking background refresh on startup: launcher is immediately usable from cache!
        engine.refresh_registry_async();
        engine
    }

    fn load_cache_from_disk(path: &Path, custom_cfg: &CustomAppConfig) -> (Vec<AppEntry>, bool) {
        let cached = fs::read_to_string(path)
            .ok()
            .and_then(|raw| serde_json::from_str::<Vec<AppEntry>>(&raw).ok())
            .filter(|list| !list.is_empty());

        match cached {
            Some(mut list) => {
                // Backward-compatible migration & stale cleanup for cached entries
                for e in &mut list {
                    if e.icon_key.is_none() {
                        e.icon_key = Some(sanitize_icon_key(&e.id));
                    }
                    if e.source == "system_builtin" {
                        e.app_type = "builtin".to_string();
                    }
                }
                (list, true)
            }
            None => {
                // Fast initial seed (Start Menu + Registry + Builtins — zero blocking PowerShell!)
                let fast_seed = discover_installed_apps(custom_cfg, &[], false);
                Self::persist_cache_to_path(path, &fast_seed);
                (fast_seed, false)
            }
        }
    }

    fn persist_cache(entries: &[AppEntry]) {
        Self::persist_cache_to_path(&cache_file_path(), entries);
    }

    fn persist_cache_to_path(path: &Path, entries: &[AppEntry]) {
        if let Some(parent) = path.parent() {
            let _ = fs::create_dir_all(parent);
        }
        let tmp = path.with_extension("json.tmp");
        if let Ok(json) = serde_json::to_string(entries) {
            if fs::write(&tmp, json).is_ok() {
                let _ = fs::rename(&tmp, path);
            }
        }
    }

    fn record_audit(&self, entry: ExecutionAuditEntry) {
        let mut log = self.audit_log.lock().unwrap();
        log.push(entry);
        if log.len() > 100 {
            let drain = log.len() - 100;
            log.drain(0..drain);
        }
    }

    pub fn get_audit_log(&self) -> Vec<ExecutionAuditEntry> {
        let log = self.audit_log.lock().unwrap();
        log.iter().rev().take(30).cloned().collect()
    }

    pub fn get_registry_status(&self) -> RegistryStatus {
        let guard = self.registry.lock().unwrap();
        let mut by_source: HashMap<String, usize> = HashMap::new();
        let mut valid_count = 0usize;
        for e in guard.iter() {
            if e.valid {
                valid_count += 1;
                *by_source.entry(e.source.clone()).or_insert(0) += 1;
            }
        }
        let cfg = self.custom_cfg.lock().unwrap().clone();
        RegistryStatus {
            total_apps: valid_count,
            by_source,
            indexing: self.indexing.load(Ordering::SeqCst),
            last_refreshed_sec: *self.last_refreshed_sec.lock().unwrap(),
            loaded_from_cache: self.loaded_from_cache,
            custom_dirs: cfg.custom_dirs,
            custom_entries: cfg.custom_entries,
        }
    }

    pub fn refresh_registry_async(&self) {
        if self
            .indexing
            .compare_exchange(false, true, Ordering::SeqCst, Ordering::SeqCst)
            .is_err()
        {
            return;
        }
        let reg = Arc::clone(&self.registry);
        let cfg_arc = Arc::clone(&self.custom_cfg);
        let flag = Arc::clone(&self.indexing);
        let ts_arc = Arc::clone(&self.last_refreshed_sec);

        std::thread::spawn(move || {
            let cfg = cfg_arc.lock().unwrap().clone();
            let prev = reg.lock().unwrap().clone();
            let fresh = discover_installed_apps(&cfg, &prev, true);
            Self::persist_cache(&fresh);
            if let Ok(mut guard) = reg.lock() {
                *guard = fresh;
            }
            if let Ok(mut t) = ts_arc.lock() {
                *t = now_sec();
            }
            flag.store(false, Ordering::SeqCst);
        });
    }

    pub fn refresh_registry(&self) -> Vec<AppEntry> {
        let cfg = self.custom_cfg.lock().unwrap().clone();
        let prev = self.registry.lock().unwrap().clone();
        let fresh = discover_installed_apps(&cfg, &prev, true);
        Self::persist_cache(&fresh);
        {
            let mut guard = self.registry.lock().unwrap();
            *guard = fresh.clone();
        }
        *self.last_refreshed_sec.lock().unwrap() = now_sec();
        fresh
    }

    pub fn add_custom_app(
        &self,
        display_name: String,
        target_path: String,
        aliases: Vec<String>,
    ) -> Result<RegistryStatus, String> {
        let name = display_name.trim().to_string();
        let target = target_path.trim().trim_matches('"').to_string();
        if name.is_empty() || target.is_empty() {
            return Err("Display name and target path are required.".to_string());
        }
        if !target.starts_with("shell:") && !Path::new(&target).exists() {
            return Err(format!("Path does not exist: {target}"));
        }
        let id = format!("custom:{}", sanitize_icon_key(&name.to_lowercase()));
        {
            let mut cfg = self.custom_cfg.lock().unwrap();
            cfg.custom_entries.retain(|e| e.id != id);
            cfg.custom_entries.push(CustomAppEntry {
                id,
                display_name: name,
                target_path: target,
                aliases: aliases
                    .into_iter()
                    .map(|a| a.trim().to_lowercase())
                    .filter(|a| !a.is_empty())
                    .collect(),
                arguments: None,
            });
            save_custom_config(&cfg)?;
        }
        self.refresh_registry_async();
        // Also immediately rebuild fast subset so UI sees it right away
        let cfg = self.custom_cfg.lock().unwrap().clone();
        let prev = self.registry.lock().unwrap().clone();
        let merged = discover_installed_apps(&cfg, &prev, false);
        Self::persist_cache(&merged);
        *self.registry.lock().unwrap() = merged;
        Ok(self.get_registry_status())
    }

    pub fn remove_custom_app(&self, id: &str) -> Result<RegistryStatus, String> {
        {
            let mut cfg = self.custom_cfg.lock().unwrap();
            cfg.custom_entries.retain(|e| e.id != id);
            save_custom_config(&cfg)?;
        }
        {
            let mut guard = self.registry.lock().unwrap();
            guard.retain(|e| e.id != id);
            Self::persist_cache(&guard);
        }
        Ok(self.get_registry_status())
    }

    pub fn add_custom_dir(&self, dir_path: String) -> Result<RegistryStatus, String> {
        let trimmed = dir_path.trim().trim_matches('"').to_string();
        if trimmed.is_empty() || !Path::new(&trimmed).is_dir() {
            return Err(format!("Directory does not exist: {trimmed}"));
        }
        {
            let mut cfg = self.custom_cfg.lock().unwrap();
            if !cfg.custom_dirs.iter().any(|d| d.eq_ignore_ascii_case(&trimmed)) {
                cfg.custom_dirs.push(trimmed);
            }
            save_custom_config(&cfg)?;
        }
        self.refresh_registry_async();
        Ok(self.get_registry_status())
    }

    pub fn remove_custom_dir(&self, dir_path: &str) -> Result<RegistryStatus, String> {
        {
            let mut cfg = self.custom_cfg.lock().unwrap();
            cfg.custom_dirs.retain(|d| !d.eq_ignore_ascii_case(dir_path));
            save_custom_config(&cfg)?;
        }
        self.refresh_registry_async();
        Ok(self.get_registry_status())
    }

    pub fn add_alias(&self, app_id: &str, alias: &str) -> Result<RegistryStatus, String> {
        let al = alias.trim().to_lowercase();
        if al.is_empty() {
            return Err("Alias cannot be empty.".to_string());
        }
        {
            let mut cfg = self.custom_cfg.lock().unwrap();
            let list = cfg.custom_aliases.entry(app_id.to_string()).or_default();
            if !list.contains(&al) {
                list.push(al.clone());
            }
            save_custom_config(&cfg)?;
        }
        {
            let mut guard = self.registry.lock().unwrap();
            if let Some(slot) = guard.iter_mut().find(|e| e.id == app_id) {
                if !slot.aliases.contains(&al) {
                    slot.aliases.push(al);
                }
            }
            Self::persist_cache(&guard);
        }
        Ok(self.get_registry_status())
    }

    pub fn get_app_icon(&self, app_id: &str) -> Option<String> {
        let entry = self
            .registry
            .lock()
            .unwrap()
            .iter()
            .find(|e| e.id == app_id)
            .cloned()?;
        let key = entry.icon_key.unwrap_or_else(|| sanitize_icon_key(&entry.id));
        extract_and_cache_icon_bmp(&entry.target_path, &key)
    }

    pub fn list_running_windows(&self) -> Vec<RunningWindow> {
        enumerate_visible_windows()
    }

    /// Gracefully close an already-running application window (exact match only, sends WM_CLOSE).
    pub fn close_app(&self, query: &str) -> ActionExecutionResult {
        let t0 = Instant::now();
        let q = query.trim().to_lowercase();
        let exact: Vec<AppEntry> = {
            let guard = self.registry.lock().unwrap();
            guard
                .iter()
                .filter(|e| score_app_match(e, &q).map(|s| s >= 1000).unwrap_or(false))
                .cloned()
                .collect()
        };
        let resolve_ms = t0.elapsed().as_millis() as u64;
        if exact.len() != 1 {
            return ActionExecutionResult {
                ok: false,
                status: if exact.is_empty() { "not_found" } else { "ambiguous" }.to_string(),
                message: format!("Exact application match required before closing '{query}'."),
                capability_id: "local.close_app".to_string(),
                provider: "native_local".to_string(),
                resolved_target: None,
                candidates: exact.into_iter().take(5).collect(),
                resolve_ms,
                exec_ms: 0,
                total_ms: t0.elapsed().as_millis() as u64,
            };
        }
        let chosen = &exact[0];
        let windows = enumerate_visible_windows();
        let Some(win) = find_matching_window(chosen, &windows) else {
            return ActionExecutionResult {
                ok: false,
                status: "not_found".to_string(),
                message: format!("{} is not currently running.", chosen.display_name),
                capability_id: "local.close_app".to_string(),
                provider: "native_local".to_string(),
                resolved_target: None,
                candidates: vec![],
                resolve_ms,
                exec_ms: 0,
                total_ms: t0.elapsed().as_millis() as u64,
            };
        };
        let t_exec = Instant::now();
        let outcome = graceful_close_hwnd(win.hwnd);
        let exec_ms = t_exec.elapsed().as_millis() as u64;
        let total_ms = t0.elapsed().as_millis() as u64;
        let res = match outcome {
            Ok(()) => ActionExecutionResult {
                ok: true,
                status: "closed".to_string(),
                message: format!("Requested {} to close gracefully", chosen.display_name),
                capability_id: "local.close_app".to_string(),
                provider: "native_local".to_string(),
                resolved_target: Some(win.title),
                candidates: vec![],
                resolve_ms,
                exec_ms,
                total_ms,
            },
            Err(err) => ActionExecutionResult {
                ok: false,
                status: "failed".to_string(),
                message: format!("Could not close {}: {err}", chosen.display_name),
                capability_id: "local.close_app".to_string(),
                provider: "native_local".to_string(),
                resolved_target: None,
                candidates: vec![],
                resolve_ms,
                exec_ms,
                total_ms,
            },
        };
        self.record_audit(ExecutionAuditEntry {
            timestamp_sec: now_sec(),
            intent: format!("close:{query}"),
            tier: 1,
            provider: "native_local".to_string(),
            capability_id: "local.close_app".to_string(),
            status: res.status.clone(),
            resolve_ms,
            exec_ms,
            total_ms,
            detail: res.message.clone(),
        });
        res
    }

    pub fn list_pinned_apps(&self) -> Vec<String> {
        self.custom_cfg.lock().unwrap().pinned_app_ids.clone()
    }

    pub fn toggle_pin_app(&self, app_id: &str) -> Result<Vec<String>, String> {
        let id = app_id.trim();
        if id.is_empty() {
            return Err("App id cannot be empty.".to_string());
        }
        let mut cfg = self.custom_cfg.lock().unwrap();
        if let Some(pos) = cfg.pinned_app_ids.iter().position(|p| p == id) {
            cfg.pinned_app_ids.remove(pos);
        } else {
            if cfg.pinned_app_ids.len() >= 16 {
                return Err("Maximum 16 pinned applications supported.".to_string());
            }
            cfg.pinned_app_ids.push(id.to_string());
        }
        save_custom_config(&cfg)?;
        Ok(cfg.pinned_app_ids.clone())
    }

    pub fn list_apps(&self, query: Option<&str>) -> Vec<AppEntry> {
        let guard = self.registry.lock().unwrap();
        let q = query.unwrap_or("").trim().to_lowercase();
        if q.is_empty() {
            let mut all: Vec<AppEntry> = guard.iter().filter(|e| e.valid).cloned().collect();
            all.sort_by(|a, b| {
                b.launch_count
                    .cmp(&a.launch_count)
                    .then_with(|| a.display_name.to_lowercase().cmp(&b.display_name.to_lowercase()))
            });
            return all.into_iter().take(600).collect();
        }
        let mut scored: Vec<(i32, AppEntry)> = guard
            .iter()
            .filter_map(|e| score_app_match(e, &q).map(|sc| (sc, e.clone())))
            .collect();
        scored.sort_by(|a, b| b.0.cmp(&a.0).then_with(|| a.1.display_name.cmp(&b.1.display_name)));
        scored.into_iter().take(40).map(|(_, e)| e).collect()
    }

    /// Launch or focus a specific verified registry entry directly by stable `app_id` (zero ambiguity).
    pub fn launch_app_by_id(&self, app_id: &str) -> ActionExecutionResult {
        let t0 = Instant::now();
        let trimmed = app_id.trim();
        if trimmed.is_empty() {
            return ActionExecutionResult {
                ok: false,
                status: "not_found".to_string(),
                message: "Application identifier is empty.".to_string(),
                capability_id: "local.launch_app".to_string(),
                provider: "native_local".to_string(),
                resolved_target: None,
                candidates: vec![],
                resolve_ms: 0,
                exec_ms: 0,
                total_ms: 0,
            };
        }
        let found = {
            let guard = self.registry.lock().unwrap();
            guard.iter().find(|e| e.id == trimmed).cloned()
        };
        let resolve_ms = t0.elapsed().as_millis() as u64;
        let Some(chosen) = found else {
            return ActionExecutionResult {
                ok: false,
                status: "not_found".to_string(),
                message: format!("Application '{trimmed}' is not in the current registry."),
                capability_id: "local.launch_app".to_string(),
                provider: "native_local".to_string(),
                resolved_target: None,
                candidates: vec![],
                resolve_ms,
                exec_ms: 0,
                total_ms: t0.elapsed().as_millis() as u64,
            };
        };
        let label = chosen.display_name.clone();
        self.execute_verified_entry(chosen, None, &label, t0, resolve_ms)
    }

    /// Resolve and launch an installed application deterministically (zero LLM round trip!).
    pub fn launch_app(&self, query: &str, folder_arg: Option<&str>) -> ActionExecutionResult {
        let t0 = Instant::now();
        let q = query.trim().to_lowercase();
        if q.is_empty() {
            return ActionExecutionResult {
                ok: false,
                status: "not_found".to_string(),
                message: "Application name is empty.".to_string(),
                capability_id: "local.launch_app".to_string(),
                provider: "native_local".to_string(),
                resolved_target: None,
                candidates: vec![],
                resolve_ms: 0,
                exec_ms: 0,
                total_ms: 0,
            };
        }

        // Validate optional folder argument (prevent path traversal or shell injection)
        let validated_arg: Option<String> = match folder_arg {
            Some(raw) if !raw.trim().is_empty() => match resolve_safe_folder(raw.trim()) {
                Ok(p) => Some(p.to_string_lossy().to_string()),
                Err(err) => {
                    return ActionExecutionResult {
                        ok: false,
                        status: "invalid_target".to_string(),
                        message: err,
                        capability_id: "local.launch_app".to_string(),
                        provider: "native_local".to_string(),
                        resolved_target: None,
                        candidates: vec![],
                        resolve_ms: t0.elapsed().as_millis() as u64,
                        exec_ms: 0,
                        total_ms: t0.elapsed().as_millis() as u64,
                    };
                }
            },
            _ => None,
        };

        let (exact, partial): (Vec<AppEntry>, Vec<AppEntry>) = {
            let guard = self.registry.lock().unwrap();
            let mut ex = Vec::new();
            let mut pa: Vec<(i32, AppEntry)> = Vec::new();
            for entry in guard.iter() {
                if let Some(sc) = score_app_match(entry, &q) {
                    if sc >= 1000 {
                        ex.push(entry.clone());
                    } else {
                        pa.push((sc, entry.clone()));
                    }
                }
            }
            pa.sort_by(|a, b| b.0.cmp(&a.0));
            (ex, pa.into_iter().map(|(_, e)| e).collect())
        };

        let resolve_ms = t0.elapsed().as_millis() as u64;

        let source_rank = |src: &str| -> u8 {
            match src {
                "custom_entry" => 5,
                "start_menu" => 4,
                "system_builtin" => 3,
                "custom_dir" => 2,
                "registry_app_paths" => 1,
                _ => 0,
            }
        };

        let chosen = if exact.len() == 1 {
            exact[0].clone()
        } else if exact.len() > 1 {
            let mut ranked = exact;
            ranked.sort_by(|a, b| {
                source_rank(&b.source)
                    .cmp(&source_rank(&a.source))
                    .then_with(|| b.launch_count.cmp(&a.launch_count))
                    .then_with(|| a.display_name.len().cmp(&b.display_name.len()))
            });
            // If the top candidate strictly outranks the runner-up by discovery priority
            // (e.g. Start Menu `Google Chrome` vs Registry stub `chrome`), launch it directly!
            if source_rank(&ranked[0].source) > source_rank(&ranked[1].source)
                || ranked[0].launch_count > ranked[1].launch_count.saturating_add(2)
            {
                ranked[0].clone()
            } else {
                return ActionExecutionResult {
                    ok: false,
                    status: "ambiguous".to_string(),
                    message: format!("Multiple applications match '{query}'. Pick one:"),
                    capability_id: "local.launch_app".to_string(),
                    provider: "native_local".to_string(),
                    resolved_target: None,
                    candidates: ranked.into_iter().take(5).collect(),
                    resolve_ms,
                    exec_ms: 0,
                    total_ms: t0.elapsed().as_millis() as u64,
                };
            }
        } else if partial.len() == 1 {
            partial[0].clone()
        } else if partial.len() > 1 {
            return ActionExecutionResult {
                ok: false,
                status: "ambiguous".to_string(),
                message: format!("Multiple applications match '{query}'. Pick one:"),
                capability_id: "local.launch_app".to_string(),
                provider: "native_local".to_string(),
                resolved_target: None,
                candidates: partial.into_iter().take(5).collect(),
                resolve_ms,
                exec_ms: 0,
                total_ms: t0.elapsed().as_millis() as u64,
            };
        } else {
            return ActionExecutionResult {
                ok: false,
                status: "not_found".to_string(),
                message: format!("No installed application matched '{query}'. Try refreshing the app registry."),
                capability_id: "local.launch_app".to_string(),
                provider: "native_local".to_string(),
                resolved_target: None,
                candidates: vec![],
                resolve_ms,
                exec_ms: 0,
                total_ms: t0.elapsed().as_millis() as u64,
            };
        };

        self.execute_verified_entry(chosen, validated_arg, query, t0, resolve_ms)
    }

    fn execute_verified_entry(
        &self,
        chosen: AppEntry,
        validated_arg: Option<String>,
        query: &str,
        t0: Instant,
        resolve_ms: u64,
    ) -> ActionExecutionResult {
        // Validate shortcut/executable still exists on disk (skip builtins & packaged shell:AppsFolder)
        let is_fs_target = chosen.source != "system_builtin"
            && chosen.launch_mechanism != "apps_folder"
            && !chosen.target_path.starts_with("shell:")
            && !chosen.target_path.starts_with("ms-settings:");

        if is_fs_target && !Path::new(&chosen.target_path).exists() {
            {
                let mut guard = self.registry.lock().unwrap();
                if let Some(slot) = guard.iter_mut().find(|e| e.id == chosen.id) {
                    slot.valid = false;
                }
                Self::persist_cache(&guard);
            }
            return ActionExecutionResult {
                ok: false,
                status: "invalid_target".to_string(),
                message: format!(
                    "'{}' was moved or uninstalled ({}). Entry invalidated.",
                    chosen.display_name, chosen.target_path
                ),
                capability_id: "local.launch_app".to_string(),
                provider: "native_local".to_string(),
                resolved_target: Some(chosen.target_path),
                candidates: vec![],
                resolve_ms,
                exec_ms: 0,
                total_ms: t0.elapsed().as_millis() as u64,
            };
        }

        // Phase 1B Launch-or-Focus: if no folder argument was requested and the app already has a visible window,
        // restore & focus it instead of spawning a duplicate instance!
        if validated_arg.is_none() {
            let t_focus = Instant::now();
            let running = enumerate_visible_windows();
            if let Some(existing_win) = find_matching_window(&chosen, &running) {
                let focus_res = focus_hwnd(existing_win.hwnd);
                let exec_ms = t_focus.elapsed().as_millis() as u64;
                let total_ms = t0.elapsed().as_millis() as u64;
                if let Ok(fg_granted) = focus_res {
                    {
                        let mut guard = self.registry.lock().unwrap();
                        if let Some(slot) = guard.iter_mut().find(|e| e.id == chosen.id) {
                            slot.launch_count = slot.launch_count.saturating_add(1);
                            slot.last_launched_sec = now_sec();
                        }
                        Self::persist_cache(&guard);
                    }
                    let status = if fg_granted { "focused" } else { "restored" }.to_string();
                    let msg = format!(
                        "Switched to {} ({})",
                        chosen.display_name,
                        existing_win.title.chars().take(48).collect::<String>()
                    );
                    let res = ActionExecutionResult {
                        ok: true,
                        status: status.clone(),
                        message: msg.clone(),
                        capability_id: "local.launch_app".to_string(),
                        provider: "native_local".to_string(),
                        resolved_target: Some(existing_win.exe_path),
                        candidates: vec![],
                        resolve_ms,
                        exec_ms,
                        total_ms,
                    };
                    self.record_audit(ExecutionAuditEntry {
                        timestamp_sec: now_sec(),
                        intent: format!("focus:{query}"),
                        tier: 1,
                        provider: "native_local".to_string(),
                        capability_id: "local.launch_app".to_string(),
                        status,
                        resolve_ms,
                        exec_ms,
                        total_ms,
                        detail: msg,
                    });
                    return res;
                }
            }
        }

        let t_exec = Instant::now();
        let launch_res = if chosen.launch_mechanism == "apps_folder" {
            let apps_uri = chosen
                .aumid
                .as_ref()
                .map(|a| format!("shell:AppsFolder\\{a}"))
                .unwrap_or_else(|| chosen.target_path.clone());
            shell_open_target("explorer.exe", Some(&apps_uri), None)
        } else if chosen.launch_mechanism == "direct_spawn" {
            let mut cmd = Command::new(&chosen.target_path);
            if let Some(ref arg) = validated_arg {
                cmd.arg(arg);
            }
            cmd.spawn().map(|_| ()).map_err(|e| e.to_string())
        } else {
            let arg_eff = validated_arg.as_deref().or(chosen.arguments.as_deref());
            shell_open_target(&chosen.target_path, arg_eff, chosen.working_dir.as_deref())
        };
        let exec_ms = t_exec.elapsed().as_millis() as u64;
        let total_ms = t0.elapsed().as_millis() as u64;

        let res = match launch_res {
            Ok(()) => {
                // Record launch statistics in cache
                {
                    let mut guard = self.registry.lock().unwrap();
                    if let Some(slot) = guard.iter_mut().find(|e| e.id == chosen.id) {
                        slot.launch_count = slot.launch_count.saturating_add(1);
                        slot.last_launched_sec = now_sec();
                    }
                    Self::persist_cache(&guard);
                }
                ActionExecutionResult {
                    ok: true,
                    status: "launched".to_string(),
                    message: match validated_arg {
                        Some(ref a) => format!("Opened {} ({a})", chosen.display_name),
                        None => format!("Opened {}", chosen.display_name),
                    },
                    capability_id: "local.launch_app".to_string(),
                    provider: "native_local".to_string(),
                    resolved_target: Some(chosen.target_path),
                    candidates: vec![],
                    resolve_ms,
                    exec_ms,
                    total_ms,
                }
            }
            Err(err) => ActionExecutionResult {
                ok: false,
                status: "failed".to_string(),
                message: format!("Failed to open {}: {err}", chosen.display_name),
                capability_id: "local.launch_app".to_string(),
                provider: "native_local".to_string(),
                resolved_target: Some(chosen.target_path),
                candidates: vec![],
                resolve_ms,
                exec_ms,
                total_ms,
            },
        };

        self.record_audit(ExecutionAuditEntry {
            timestamp_sec: now_sec(),
            intent: format!("launch:{query}"),
            tier: if validated_arg.is_some() { 2 } else { 1 },
            provider: "native_local".to_string(),
            capability_id: "local.launch_app".to_string(),
            status: res.status.clone(),
            resolve_ms,
            exec_ms,
            total_ms,
            detail: res.message.clone(),
        });
        res
    }

    /// Open a validated http:// or https:// URL in the default Windows browser.
    pub fn open_url(&self, raw_url: &str) -> ActionExecutionResult {
        let t0 = Instant::now();
        let trimmed = raw_url.trim();
        let normalized = if trimmed.starts_with("http://") || trimmed.starts_with("https://") {
            trimmed.to_string()
        } else if trimmed.contains('.') && !trimmed.contains(' ') && !trimmed.contains(':') {
            format!("https://{trimmed}")
        } else {
            return ActionExecutionResult {
                ok: false,
                status: "invalid_target".to_string(),
                message: "Only http:// and https:// URLs are permitted.".to_string(),
                capability_id: "local.open_url".to_string(),
                provider: "native_local".to_string(),
                resolved_target: None,
                candidates: vec![],
                resolve_ms: 0,
                exec_ms: 0,
                total_ms: 0,
            };
        };

        let resolve_ms = t0.elapsed().as_millis() as u64;
        let t_exec = Instant::now();
        let outcome = shell_open_target(&normalized, None, None);
        let exec_ms = t_exec.elapsed().as_millis() as u64;
        let total_ms = t0.elapsed().as_millis() as u64;

        let res = match outcome {
            Ok(()) => ActionExecutionResult {
                ok: true,
                status: "launched".to_string(),
                message: format!("Opened {normalized}"),
                capability_id: "local.open_url".to_string(),
                provider: "native_local".to_string(),
                resolved_target: Some(normalized.clone()),
                candidates: vec![],
                resolve_ms,
                exec_ms,
                total_ms,
            },
            Err(err) => ActionExecutionResult {
                ok: false,
                status: "failed".to_string(),
                message: format!("Failed to open URL: {err}"),
                capability_id: "local.open_url".to_string(),
                provider: "native_local".to_string(),
                resolved_target: Some(normalized),
                candidates: vec![],
                resolve_ms,
                exec_ms,
                total_ms,
            },
        };

        self.record_audit(ExecutionAuditEntry {
            timestamp_sec: now_sec(),
            intent: format!("open_url:{raw_url}"),
            tier: 1,
            provider: "native_local".to_string(),
            capability_id: "local.open_url".to_string(),
            status: res.status.clone(),
            resolve_ms,
            exec_ms,
            total_ms,
            detail: res.message.clone(),
        });
        res
    }

    /// Inspect which allowlisted native desktop URI protocols (e.g. `spotify:`, `discord:`, `vscode:`)
    /// are actually registered on this host. Zero subprocesses.
    pub fn registered_app_protocols(&self) -> Vec<String> {
        const SCHEMES: &[&str] = &["spotify", "discord", "vscode", "steam", "notion"];
        SCHEMES
            .iter()
            .filter(|s| is_uri_protocol_registered(s))
            .map(|s| format!("{s}:"))
            .collect()
    }

    /// Open a strictly allowlisted native application URI (e.g. `spotify:track:<id>`,
    /// `spotify:search:<query>`, `discord:`, `vscode:`) directly in its registered desktop app.
    /// Never silently opens a web browser if the app protocol handler is missing.
    pub fn open_app_uri(&self, raw_uri: &str) -> ActionExecutionResult {
        let t0 = Instant::now();
        let (scheme, normalized) = match validate_app_uri(raw_uri) {
            Ok(v) => v,
            Err(err) => {
                return ActionExecutionResult {
                    ok: false,
                    status: "invalid_target".to_string(),
                    message: err,
                    capability_id: "local.open_app_uri".to_string(),
                    provider: "native_local".to_string(),
                    resolved_target: None,
                    candidates: vec![],
                    resolve_ms: 0,
                    exec_ms: 0,
                    total_ms: 0,
                };
            }
        };

        if !is_uri_protocol_registered(scheme) {
            return ActionExecutionResult {
                ok: false,
                status: "not_installed".to_string(),
                message: format!("The {scheme} desktop app protocol is not installed on this PC."),
                capability_id: "local.open_app_uri".to_string(),
                provider: "native_local".to_string(),
                resolved_target: Some(normalized),
                candidates: vec![],
                resolve_ms: t0.elapsed().as_millis() as u64,
                exec_ms: 0,
                total_ms: t0.elapsed().as_millis() as u64,
            };
        }

        let resolve_ms = t0.elapsed().as_millis() as u64;
        let t_exec = Instant::now();
        let outcome = shell_open_target(&normalized, None, None);
        let exec_ms = t_exec.elapsed().as_millis() as u64;
        let total_ms = t0.elapsed().as_millis() as u64;

        let res = match outcome {
            Ok(()) => ActionExecutionResult {
                ok: true,
                status: "launched".to_string(),
                message: format!("Opened in {scheme} desktop app."),
                capability_id: "local.open_app_uri".to_string(),
                provider: "native_local".to_string(),
                resolved_target: Some(normalized.clone()),
                candidates: vec![],
                resolve_ms,
                exec_ms,
                total_ms,
            },
            Err(err) => ActionExecutionResult {
                ok: false,
                status: "failed".to_string(),
                message: format!("Could not open {scheme} URI: {err}"),
                capability_id: "local.open_app_uri".to_string(),
                provider: "native_local".to_string(),
                resolved_target: Some(normalized),
                candidates: vec![],
                resolve_ms,
                exec_ms,
                total_ms,
            },
        };

        self.record_audit(ExecutionAuditEntry {
            timestamp_sec: now_sec(),
            intent: format!("open_app_uri:{scheme}"),
            tier: 1,
            provider: "native_local".to_string(),
            capability_id: "local.open_app_uri".to_string(),
            status: res.status.clone(),
            resolve_ms,
            exec_ms,
            total_ms,
            detail: res.message.clone(),
        });
        res
    }

    /// Open a validated local directory or configured project alias in File Explorer.
    pub fn open_folder(&self, raw_folder: &str) -> ActionExecutionResult {
        let t0 = Instant::now();
        let resolved = match resolve_safe_folder(raw_folder) {
            Ok(p) => p,
            Err(err) => {
                return ActionExecutionResult {
                    ok: false,
                    status: "invalid_target".to_string(),
                    message: err,
                    capability_id: "local.open_folder".to_string(),
                    provider: "native_local".to_string(),
                    resolved_target: None,
                    candidates: vec![],
                    resolve_ms: t0.elapsed().as_millis() as u64,
                    exec_ms: 0,
                    total_ms: t0.elapsed().as_millis() as u64,
                };
            }
        };
        let resolve_ms = t0.elapsed().as_millis() as u64;
        let t_exec = Instant::now();
        let target_str = resolved.to_string_lossy().to_string();
        let outcome = shell_open_target(&target_str, None, None);
        let exec_ms = t_exec.elapsed().as_millis() as u64;
        let total_ms = t0.elapsed().as_millis() as u64;

        let res = match outcome {
            Ok(()) => ActionExecutionResult {
                ok: true,
                status: "launched".to_string(),
                message: format!("Opened folder {target_str}"),
                capability_id: "local.open_folder".to_string(),
                provider: "native_local".to_string(),
                resolved_target: Some(target_str),
                candidates: vec![],
                resolve_ms,
                exec_ms,
                total_ms,
            },
            Err(err) => ActionExecutionResult {
                ok: false,
                status: "failed".to_string(),
                message: format!("Failed to open folder: {err}"),
                capability_id: "local.open_folder".to_string(),
                provider: "native_local".to_string(),
                resolved_target: Some(target_str),
                candidates: vec![],
                resolve_ms,
                exec_ms,
                total_ms,
            },
        };

        self.record_audit(ExecutionAuditEntry {
            timestamp_sec: now_sec(),
            intent: format!("open_folder:{raw_folder}"),
            tier: 1,
            provider: "native_local".to_string(),
            capability_id: "local.open_folder".to_string(),
            status: res.status.clone(),
            resolve_ms,
            exec_ms,
            total_ms,
            detail: res.message.clone(),
        });
        res
    }
}

/// Resolve known user folder aliases & validate paths against traversal (`..`).
fn resolve_safe_folder(raw: &str) -> Result<PathBuf, String> {
    let trimmed = raw.trim();
    if trimmed.contains("..") {
        return Err("Path traversal ('..') is blocked for security.".to_string());
    }
    let low = trimmed.to_lowercase();
    let user_profile = std::env::var("USERPROFILE")
        .or_else(|_| std::env::var("HOME"))
        .unwrap_or_else(|_| ".".to_string());

    let candidate = match low.as_str() {
        "downloads" | "download" => PathBuf::from(&user_profile).join("Downloads"),
        "documents" | "docs" => PathBuf::from(&user_profile).join("Documents"),
        "desktop" => PathBuf::from(&user_profile).join("Desktop"),
        "aoi" | "aoi project" | "my aoi project" | "current aoi project" => {
            let nested = PathBuf::from(r"d:\dev\aoi\aoi");
            if nested.is_dir() { nested } else { PathBuf::from(r"d:\dev\aoi") }
        }
        "friday" | "friday project" | "my friday project" | "friday desktop" | "friday-desktop" => {
            let nested = PathBuf::from(r"d:\dev\aoi\aoi\friday-desktop");
            if nested.is_dir() { nested } else { PathBuf::from(r"d:\dev\aoi\friday-desktop") }
        }
        _ => PathBuf::from(trimmed),
    };

    if !candidate.exists() {
        return Err(format!("Folder not found: {}", candidate.display()));
    }
    if !candidate.is_dir() {
        return Err(format!("Target is not a directory: {}", candidate.display()));
    }
    Ok(candidate)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn test_legacy_cache_migration_and_corruption_recovery() {
        let tmp_dir = std::env::temp_dir().join(format!("friday_p1a_test_{}", now_sec()));
        let _ = fs::create_dir_all(&tmp_dir);

        // 1. Legacy v1 cache (missing Phase 1A fields) must deserialize cleanly
        let legacy_path = tmp_dir.join("legacy_cache.json");
        let legacy_json = r#"[{"id":"lnk:spotify","displayName":"Spotify","targetPath":"C:\\Spotify.lnk","source":"start_menu","aliases":["spotify"],"discoveredAtSec":1700000000,"valid":true}]"#;
        fs::write(&legacy_path, legacy_json).unwrap();

        let (loaded, from_cache) = LocalActionEngine::load_cache_from_disk(&legacy_path, &CustomAppConfig::default());
        assert!(from_cache);
        assert_eq!(loaded.len(), 1);
        assert_eq!(loaded[0].app_type, "shortcut");
        assert_eq!(loaded[0].launch_mechanism, "shell_execute");
        assert!(loaded[0].icon_key.is_some());

        // 2. Corrupted JSON cache must recover gracefully without panicking
        let corrupt_path = tmp_dir.join("corrupt_cache.json");
        fs::write(&corrupt_path, "{broken json!!!").unwrap();
        let (recovered, from_corrupt) = LocalActionEngine::load_cache_from_disk(&corrupt_path, &CustomAppConfig::default());
        assert!(!from_corrupt);
        assert!(!recovered.is_empty());

        let _ = fs::remove_dir_all(&tmp_dir);
    }

    #[test]
    fn test_fuzzy_and_alias_ranking() {
        let ts = now_sec();
        let vsc = make_entry(
            "lnk:vsc".into(),
            "Visual Studio Code".into(),
            "C:\\code.lnk".into(),
            "start_menu",
            "shortcut",
            "shell_execute",
            vec!["visual studio code".into(), "vscode".into(), "code".into()],
            ts,
        );
        assert!(score_app_match(&vsc, "vscode").unwrap() >= 1000);
        assert!(score_app_match(&vsc, "visual").unwrap() >= 750);
        assert!(score_app_match(&vsc, "studio").unwrap() >= 500);
        assert!(score_app_match(&vsc, "vsc").unwrap() >= 250);
        assert!(score_app_match(&vsc, "zzzz").is_none());
    }

    #[test]
    fn test_discovery_sources_and_real_benchmarks() {
        let cfg = CustomAppConfig::default();

        // Measure fast discovery (Builtins + Start Menu + Registry App Paths)
        let t_fast = Instant::now();
        let fast_apps = discover_installed_apps(&cfg, &[], false);
        let fast_ms = t_fast.elapsed().as_secs_f64() * 1000.0;

        // Measure full discovery (+ Packaged UWP / MSIX)
        let t_full = Instant::now();
        let full_apps = discover_installed_apps(&cfg, &[], true);
        let full_ms = t_full.elapsed().as_secs_f64() * 1000.0;

        // Measure cache write + warm cache load
        let tmp_cache = std::env::temp_dir().join(format!("friday_bench_{}.json", now_sec()));
        LocalActionEngine::persist_cache_to_path(&tmp_cache, &full_apps);
        let t_warm = Instant::now();
        let (warm_apps, hit) = LocalActionEngine::load_cache_from_disk(&tmp_cache, &cfg);
        let warm_ms = t_warm.elapsed().as_secs_f64() * 1000.0;
        let _ = fs::remove_file(&tmp_cache);

        assert!(hit);
        assert_eq!(warm_apps.len(), full_apps.len());

        // Measure exact & fuzzy in-memory lookup (average over 100 iterations)
        let t_exact = Instant::now();
        for _ in 0..100 {
            let _ = warm_apps.iter().filter_map(|e| score_app_match(e, "calculator")).count();
        }
        let exact_us = t_exact.elapsed().as_micros() as f64 / 100.0;

        let t_fuzzy = Instant::now();
        for _ in 0..100 {
            let _ = warm_apps.iter().filter_map(|e| score_app_match(e, "vsc")).count();
        }
        let fuzzy_us = t_fuzzy.elapsed().as_micros() as f64 / 100.0;

        let mut by_src: HashMap<String, usize> = HashMap::new();
        for a in &full_apps {
            *by_src.entry(a.source.clone()).or_insert(0) += 1;
        }
        println!(
            "PHASE1A_BENCH: fast_discovery_ms={:.2} fast_count={} full_discovery_ms={:.2} full_count={} warm_cache_ms={:.2} exact_lookup_us={:.1} fuzzy_lookup_us={:.1} sources={:?}",
            fast_ms, fast_apps.len(), full_ms, full_apps.len(), warm_ms, exact_us, fuzzy_us, by_src
        );

        assert!(by_src.get("system_builtin").copied().unwrap_or(0) >= 5);
        #[cfg(windows)]
        {
            assert!(by_src.get("start_menu").copied().unwrap_or(0) > 0);
            assert!(by_src.get("registry_app_paths").copied().unwrap_or(0) > 0);
            assert!(by_src.get("packaged_uwp").copied().unwrap_or(0) > 0);
        }
    }

    #[test]
    fn test_window_enumeration_and_matching_benchmark() {
        let t_enum = Instant::now();
        let windows = enumerate_visible_windows();
        let enum_ms = t_enum.elapsed().as_secs_f64() * 1000.0;

        let ts = now_sec();
        let fake_win = RunningWindow {
            hwnd: 12345,
            pid: 999,
            title: "Visual Studio Code - aoi".to_string(),
            exe_path: r"C:\Users\bleu\AppData\Local\Programs\Microsoft VS Code\Code.exe".to_string(),
            exe_name: "code".to_string(),
            minimized: false,
        };
        let vsc_entry = make_entry(
            "lnk:vsc".into(),
            "Visual Studio Code".into(),
            r"C:\Users\bleu\AppData\Local\Programs\Microsoft VS Code\Code.exe".into(),
            "registry_app_paths",
            "win32",
            "shell_execute",
            vec!["vscode".into(), "code".into()],
            ts,
        );

        let t_match = Instant::now();
        let matched = find_matching_window(&vsc_entry, std::slice::from_ref(&fake_win));
        let match_us = t_match.elapsed().as_micros();

        assert!(matched.is_some());
        assert_eq!(matched.unwrap().hwnd, 12345);

        println!(
            "PHASE1B_BENCH: enum_windows_ms={:.2} visible_window_count={} match_us={}",
            enum_ms,
            windows.len(),
            match_us
        );
    }

    #[cfg(windows)]
    #[test]
    fn test_chrome_deduplicates_without_false_ambiguity() {
        let cfg = CustomAppConfig::default();
        let apps = discover_installed_apps(&cfg, &[], false);
        let exact_chrome: Vec<&AppEntry> = apps
            .iter()
            .filter(|e| score_app_match(e, "chrome").map(|s| s >= 1000).unwrap_or(false))
            .collect();
        assert!(
            exact_chrome.len() <= 1,
            "Expected at most 1 exact 'chrome' match after alias dedup, found {}: {:?}",
            exact_chrome.len(),
            exact_chrome.iter().map(|e| (&e.id, &e.display_name, &e.source)).collect::<Vec<_>>()
        );
    }

    #[test]
    fn test_validate_app_uri_allowlist_and_injection_guard() {
        assert_eq!(
            validate_app_uri("spotify:track:4cOdK2wGLETKBW3PvgPWqT").unwrap(),
            ("spotify", "spotify:track:4cOdK2wGLETKBW3PvgPWqT".to_string())
        );
        assert_eq!(
            validate_app_uri("spotify:search:Alkaleri%20latest%20album").unwrap(),
            ("spotify", "spotify:search:Alkaleri%20latest%20album".to_string())
        );
        assert!(validate_app_uri("javascript:alert(1)").is_err());
        assert!(validate_app_uri("file:///C:/Windows/System32/cmd.exe").is_err());
        assert!(validate_app_uri("https://open.spotify.com/track/123").is_err());
        assert!(validate_app_uri("spotify:search:foo\" & calc.exe").is_err());
        assert!(validate_app_uri("spotify:search:foo\ncalc").is_err());
    }
}

fn validate_app_uri(raw_uri: &str) -> Result<(&'static str, String), String> {
    let trimmed = raw_uri.trim();
    if trimmed.is_empty() || trimmed.len() > 512 {
        return Err("Invalid application URI length.".to_string());
    }
    if trimmed.chars().any(|c| {
        c.is_control()
            || matches!(c, '"' | '\'' | '`' | '$' | '|' | '&' | ';' | '<' | '>' | '\n' | '\r')
    }) {
        return Err("Application URI contains disallowed characters.".to_string());
    }
    let Some((raw_scheme, _rest)) = trimmed.split_once(':') else {
        return Err("Application URI must include a valid protocol scheme.".to_string());
    };
    let scheme_low = raw_scheme.to_ascii_lowercase();
    let allowed: &'static str = match scheme_low.as_str() {
        "spotify" => "spotify",
        "discord" => "discord",
        "vscode" => "vscode",
        "steam" => "steam",
        "notion" => "notion",
        "ms-settings" => "ms-settings",
        _ => return Err(format!("Unsupported application URI scheme '{scheme_low}:'.")),
    };
    Ok((allowed, trimmed.to_string()))
}

#[cfg(windows)]
fn is_uri_protocol_registered(scheme: &str) -> bool {
    use std::ffi::OsStr;
    use std::os::windows::ffi::OsStrExt;
    use windows::core::PCWSTR;
    use windows::Win32::System::Registry::{
        RegCloseKey, RegOpenKeyExW, HKEY, HKEY_CLASSES_ROOT, HKEY_CURRENT_USER, KEY_READ,
    };

    let hkcu_sub: Vec<u16> = OsStr::new(&format!(r"Software\Classes\{scheme}\shell\open\command"))
        .encode_wide()
        .chain(Some(0))
        .collect();
    let hkcr_sub: Vec<u16> = OsStr::new(&format!(r"{scheme}\shell\open\command"))
        .encode_wide()
        .chain(Some(0))
        .collect();

    let mut hkey = HKEY::default();
    if unsafe { RegOpenKeyExW(HKEY_CURRENT_USER, PCWSTR(hkcu_sub.as_ptr()), 0, KEY_READ, &mut hkey) }.is_ok() {
        unsafe {
            let _ = RegCloseKey(hkey);
        }
        return true;
    }
    if unsafe { RegOpenKeyExW(HKEY_CLASSES_ROOT, PCWSTR(hkcr_sub.as_ptr()), 0, KEY_READ, &mut hkey) }.is_ok() {
        unsafe {
            let _ = RegCloseKey(hkey);
        }
        return true;
    }
    false
}

#[cfg(not(windows))]
fn is_uri_protocol_registered(_scheme: &str) -> bool {
    false
}
