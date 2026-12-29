//! Loopback supervisor, SSE bridge & Windows active-mic privacy monitor for the local
//! Friday Voice 2.0 / MiniSkydive Acoustic Wake & Streaming ASR Daemon (`127.0.0.1:18792`).
//!
//! Security & resource guarantees:
//! - Strictly loopback URL (`127.0.0.1:18792`).
//! - Bearer token loaded from `FRIDAY_VOICE_LOCAL_TOKEN` or `.runtime/voice_token` and kept
//!   strictly inside Rust — never exposed to the frontend bundle.
//! - Single-instance supervision: probes `127.0.0.1:18792` before spawning, and kills the full
//!   process tree (`taskkill /PID /T /F` on Windows) on shutdown so zero orphans survive.
//! - Native Windows `ConsentStore\microphone\NonPackaged` privacy signal detects active Discord
//!   voice capture without UI scraping or reading private Discord data.

use crate::settings::DesktopSettings;
use base64::Engine as _;
use futures_util::StreamExt;
use serde::{Deserialize, Serialize};
use std::net::{SocketAddr, TcpStream};
use std::path::PathBuf;
use std::process::{Child, Command, Stdio};
use std::sync::atomic::{AtomicU64, Ordering};
use std::sync::{Arc, Mutex};
use std::time::Duration;
use tauri::{AppHandle, Emitter, Manager};

#[cfg(target_os = "windows")]
use std::os::windows::process::CommandExt;

const VOICE_DAEMON_PORT: u16 = 18792;
const VOICE_DAEMON_BASE: &str = "http://127.0.0.1:18792";
pub const EXPECTED_DAEMON_VERSION: &str = "2.4.0";

fn is_port_open(port: u16) -> bool {
    let addr = SocketAddr::from(([127, 0, 0, 1], port));
    TcpStream::connect_timeout(&addr, Duration::from_millis(120)).is_ok()
}

#[derive(Debug, Clone, Serialize, Deserialize, Default)]
#[serde(rename_all = "camelCase")]
pub struct VoiceDaemonHealth {
    pub reachable: bool,
    pub daemon_version: String,
    #[serde(default)]
    pub daemon_boot_id: String,
    #[serde(default)]
    pub voice_provider: String,
    #[serde(default)]
    pub stt_provider: String,
    #[serde(default)]
    pub tts_provider: String,
    #[serde(default)]
    pub gemini_voice_status: String,
    #[serde(default)]
    pub deepgram_connected: bool,
    pub state: String,
    pub runtime_initialized: bool,
    pub mic_connected: bool,
    pub audio_frames_arriving: bool,
    pub wake_model_initialized: bool,
    #[serde(default)]
    pub wake_inference_active: bool,
    pub wake_detection_operational: bool,
    #[serde(default)]
    pub recovery_state: String,
    #[serde(default)]
    pub target_subsystem: Option<String>,
    #[serde(default)]
    pub failure_diagnosis: String,
    #[serde(default)]
    pub recovery_attempts: u32,
    #[serde(default)]
    pub next_retry_in_ms: Option<u64>,
    #[serde(default)]
    pub audio_condition: String,
    #[serde(default)]
    pub capture_thread_state: String,
    #[serde(default)]
    pub inference_thread_state: String,
    #[serde(default)]
    pub device_state: String,
    #[serde(default)]
    pub frame_seq: u64,
    #[serde(default)]
    pub processed_seq: u64,
    #[serde(default)]
    pub inference_seq: u64,
    #[serde(default)]
    pub last_frame_age_ms: Option<f64>,
    #[serde(default)]
    pub last_processed_age_ms: Option<f64>,
    #[serde(default)]
    pub last_inference_age_ms: Option<f64>,
    #[serde(default)]
    pub buffer_occupancy: u32,
    #[serde(default)]
    pub dropped_frames: u64,
    #[serde(default)]
    pub buffer_overruns: u64,
    #[serde(default)]
    pub processing_latency_ms: f64,
    #[serde(default)]
    pub preferred_device_missing: bool,
    pub policy_reason: String,
    pub mic_open: bool,
    pub mic_muted: bool,
    pub privacy_paused: bool,
    pub privacy_pause_reason: String,
    pub kws_ready: bool,
    pub asr_ready: bool,
    pub tts_primary: String,
    pub wake_enabled: bool,
    pub mic_enabled: bool,
    pub device_name: String,
    pub sample_rate: u32,
    pub capture_channels: u32,
    pub active_channels: Vec<u32>,
    pub rms_db: f64,
    pub peak_db: f64,
    pub clipping_count: u64,
    pub full_duplex_mode: String,
    pub last_failure_reason: Option<String>,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct WakePolicyDecision {
    pub wants_daemon: bool,
    pub should_pause: bool,
    pub pause_reason: String,
    pub should_mute: bool,
    pub policy_state: String,
}

/// Centralized wake-word & background-listening policy resolver.
/// Single source of truth for normal desktop, muted, lock screen, gaming, and Discord voice.
pub fn resolve_wake_policy(
    settings: &DesktopSettings,
    overlay_mode: &str,
    game_mode_active: bool,
    privacy_sig: &VoicePrivacySignal,
) -> WakePolicyDecision {
    let wants_daemon = settings.voice_enabled
        && settings.permissions.microphone
        && (settings.wake_word_enabled
            || settings.voice_miniskydive_enabled
            || settings.voice_streaming_enabled);

    if !settings.voice_enabled || !settings.permissions.microphone {
        return WakePolicyDecision {
            wants_daemon: false,
            should_pause: false,
            pause_reason: String::new(),
            should_mute: true,
            policy_state: "mic_disabled".to_string(),
        };
    }

    if settings.voice_global_mute {
        return WakePolicyDecision {
            wants_daemon,
            should_pause: false,
            pause_reason: String::new(),
            should_mute: true,
            policy_state: "globally_muted".to_string(),
        };
    }

    if overlay_mode == "suppressed_lock_screen" {
        return WakePolicyDecision {
            wants_daemon,
            should_pause: true,
            pause_reason: "lock_screen".to_string(),
            should_mute: false,
            policy_state: "paused_lock_screen".to_string(),
        };
    }

    let auto_pause = settings.voice_game_mode_auto_pause;
    let manual_override = settings.voice_game_mode_manual_override;

    if privacy_sig.discord_voice_active && auto_pause && !manual_override {
        return WakePolicyDecision {
            wants_daemon,
            should_pause: true,
            pause_reason: "discord_voice".to_string(),
            should_mute: false,
            policy_state: "paused_discord_voice".to_string(),
        };
    }

    if game_mode_active || privacy_sig.game_mic_active {
        let pause_for_game = (!settings.game_mode_voice_enabled) || (auto_pause && !manual_override);
        if pause_for_game {
            let reason = if privacy_sig.game_mic_active {
                "game_voice"
            } else {
                "gaming"
            };
            return WakePolicyDecision {
                wants_daemon,
                should_pause: true,
                pause_reason: reason.to_string(),
                should_mute: false,
                policy_state: format!("paused_{reason}"),
            };
        }
    }

    WakePolicyDecision {
        wants_daemon,
        should_pause: false,
        pause_reason: String::new(),
        should_mute: false,
        policy_state: if settings.wake_word_enabled {
            "active".to_string()
        } else {
            "wake_disabled".to_string()
        },
    }
}

pub fn is_daemon_health_current(health: &VoiceDaemonHealth) -> bool {
    health.reachable && health.daemon_version == EXPECTED_DAEMON_VERSION
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct VoiceDaemonDevice {
    pub index: i32,
    pub name: String,
    pub channels: u32,
    pub sample_rate: f64,
    pub is_default: bool,
}

#[derive(Debug, Clone, Serialize, Deserialize, Default)]
#[serde(rename_all = "camelCase")]
pub struct VoicePrivacySignal {
    pub game_mode_active: bool,
    pub discord_voice_active: bool,
    pub game_mic_active: bool,
    pub active_mic_app: Option<String>,
    pub should_pause: bool,
    pub reason: String,
}

/// Pure classifier for active Windows ConsentStore non-packaged microphone keys.
/// Keys encode paths with `#` instead of `\` (e.g. `C:#Users#...#Discord.exe`).
pub fn classify_active_mic_key(key_name: &str) -> Option<(&'static str, String)> {
    let lower = key_name.to_lowercase();
    let exe = key_name
        .rsplit('#')
        .next()
        .unwrap_or(key_name)
        .trim()
        .to_string();
    // Never treat Voicemeeter / Friday / Python voice workers as a conflicting voice call
    if lower.contains("voicemeeter")
        || lower.contains("friday")
        || lower.contains("python.exe")
        || lower.contains("pythonw.exe")
    {
        return None;
    }
    if lower.contains("discord") && lower.ends_with(".exe") {
        return Some(("discord_voice", exe));
    }
    const GAME_VOICE_MARKERS: &[&str] = &[
        "valorant",
        "dota2.exe",
        "cs2.exe",
        "deadlock.exe",
        "tslgame.exe",
        "bf2042.exe",
        "bf6.exe",
        "bf1.exe",
        "rainbowsix.exe",
        "vrchat.exe",
        "overwatch.exe",
        "r5apex.exe",
        "discovery.exe",
        "discovery-d.exe",
        "marvel-win64-shipping.exe",
        "haloinfinite.exe",
        "left4dead2.exe",
    ];
    if GAME_VOICE_MARKERS.iter().any(|m| lower.contains(m)) {
        return Some(("game_voice", exe));
    }
    None
}

/// Native Windows Registry query for currently active capture sessions in:
/// `HKCU\Software\Microsoft\Windows\CurrentVersion\CapabilityAccessManager\ConsentStore\microphone\NonPackaged`
/// An application is actively holding a microphone capture stream iff `LastUsedTimeStart > 0 && LastUsedTimeStop == 0`.
#[cfg(windows)]
pub fn probe_windows_active_mic_sessions(game_mode_active: bool) -> VoicePrivacySignal {
    use std::ffi::OsStr;
    use std::os::windows::ffi::OsStrExt;
    use windows::core::PCWSTR;
    use windows::Win32::System::Registry::{
        RegCloseKey, RegEnumKeyExW, RegOpenKeyExW, RegQueryValueExW, HKEY, HKEY_CURRENT_USER,
        KEY_READ, REG_QWORD, REG_VALUE_TYPE,
    };

    let mut sig = VoicePrivacySignal {
        game_mode_active,
        ..Default::default()
    };

    let subkey: Vec<u16> = OsStr::new(
        r"Software\Microsoft\Windows\CurrentVersion\CapabilityAccessManager\ConsentStore\microphone\NonPackaged",
    )
    .encode_wide()
    .chain(Some(0))
    .collect();

    let mut root = HKEY::default();
    if unsafe { RegOpenKeyExW(HKEY_CURRENT_USER, PCWSTR(subkey.as_ptr()), 0, KEY_READ, &mut root) }.is_ok() {
        let start_val: Vec<u16> = OsStr::new("LastUsedTimeStart").encode_wide().chain(Some(0)).collect();
        let stop_val: Vec<u16> = OsStr::new("LastUsedTimeStop").encode_wide().chain(Some(0)).collect();

        let mut index: u32 = 0;
        loop {
            let mut name_buf = [0u16; 512];
            let mut name_len = name_buf.len() as u32;
            let enum_res = unsafe {
                RegEnumKeyExW(
                    root,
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
            let Some((kind, exe_name)) = classify_active_mic_key(&key_name) else {
                continue;
            };
            let child_w: Vec<u16> = OsStr::new(&key_name).encode_wide().chain(Some(0)).collect();
            let mut child = HKEY::default();
            if unsafe { RegOpenKeyExW(root, PCWSTR(child_w.as_ptr()), 0, KEY_READ, &mut child) }.is_err() {
                continue;
            }

            let read_qword = |val_w: &[u16]| -> u64 {
                let mut val_type = REG_VALUE_TYPE::default();
                let mut data = [0u8; 8];
                let mut data_len = data.len() as u32;
                let ok = unsafe {
                    RegQueryValueExW(
                        child,
                        PCWSTR(val_w.as_ptr()),
                        None,
                        Some(&mut val_type),
                        Some(data.as_mut_ptr()),
                        Some(&mut data_len),
                    )
                };
                if ok.is_ok() && val_type == REG_QWORD && data_len == 8 {
                    u64::from_le_bytes(data)
                } else {
                    0
                }
            };

            let started = read_qword(&start_val);
            let stopped = read_qword(&stop_val);
            unsafe {
                let _ = RegCloseKey(child);
            }

            if started > 0 && stopped == 0 {
                if kind == "discord_voice" {
                    sig.discord_voice_active = true;
                    sig.active_mic_app = Some(exe_name);
                } else if kind == "game_voice" {
                    sig.game_mic_active = true;
                    if sig.active_mic_app.is_none() {
                        sig.active_mic_app = Some(exe_name);
                    }
                }
            }
        }
        unsafe {
            let _ = RegCloseKey(root);
        }
    }

    if sig.discord_voice_active {
        sig.should_pause = true;
        sig.reason = "discord_voice".to_string();
    } else if sig.game_mode_active {
        sig.should_pause = true;
        sig.reason = "gaming".to_string();
    } else if sig.game_mic_active {
        sig.should_pause = true;
        sig.reason = "game_voice".to_string();
    }
    sig
}

#[cfg(not(windows))]
pub fn probe_windows_active_mic_sessions(game_mode_active: bool) -> VoicePrivacySignal {
    VoicePrivacySignal {
        game_mode_active,
        should_pause: game_mode_active,
        reason: if game_mode_active {
            "gaming".to_string()
        } else {
            String::new()
        },
        ..Default::default()
    }
}

struct OwnedDaemonChild(Mutex<Option<Child>>);

impl OwnedDaemonChild {
    fn kill_and_wait(&self) {
        if let Ok(mut guard) = self.0.lock() {
            if let Some(mut ch) = guard.take() {
                #[cfg(target_os = "windows")]
                {
                    const CREATE_NO_WINDOW: u32 = 0x0800_0000;
                    let killed = Command::new("taskkill")
                        .args(["/PID", &ch.id().to_string(), "/T", "/F"])
                        .stdin(Stdio::null())
                        .stdout(Stdio::null())
                        .stderr(Stdio::null())
                        .creation_flags(CREATE_NO_WINDOW)
                        .status();
                    if !matches!(killed, Ok(s) if s.success()) {
                        let _ = ch.kill();
                    }
                }
                #[cfg(not(target_os = "windows"))]
                {
                    let _ = ch.kill();
                }
                let _ = ch.wait();
            }
        }
    }
}

impl Drop for OwnedDaemonChild {
    fn drop(&mut self) {
        self.kill_and_wait();
    }
}

#[derive(Clone)]
pub struct VoiceDaemonBridge {
    client: reqwest::Client,
    sse_gen: Arc<AtomicU64>,
    child: Arc<OwnedDaemonChild>,
}

impl VoiceDaemonBridge {
    pub fn new() -> Self {
        let client = reqwest::Client::builder()
            .connect_timeout(Duration::from_millis(500))
            .timeout(Duration::from_secs(12))
            .build()
            .unwrap_or_else(|_| reqwest::Client::new());
        Self {
            client,
            sse_gen: Arc::new(AtomicU64::new(0)),
            child: Arc::new(OwnedDaemonChild(Mutex::new(None))),
        }
    }

    /// Locate `(python_exe, repo_root, models_dir_opt)` for the local Sherpa-ONNX Voice Daemon.
    fn locate_daemon() -> Option<(PathBuf, PathBuf, Option<PathBuf>)> {
        let mut roots: Vec<PathBuf> = Vec::new();
        if let Ok(env_root) = std::env::var("FRIDAY_AOI_ROOT") {
            let p = PathBuf::from(env_root.trim());
            if p.is_dir() {
                roots.push(p);
            }
        }
        if let Ok(cwd) = std::env::current_dir() {
            roots.push(cwd.clone());
            if let Some(p1) = cwd.parent() {
                roots.push(p1.to_path_buf());
                if let Some(p2) = p1.parent() {
                    roots.push(p2.join("aoi"));
                    roots.push(p2.join("aoi-miniskydive"));
                }
            }
        }
        if let Ok(exe) = std::env::current_exe() {
            if let Some(dir) = exe.parent() {
                roots.push(dir.to_path_buf());
                if let Some(p1) = dir.parent() {
                    roots.push(p1.to_path_buf());
                    if let Some(p2) = p1.parent() {
                        roots.push(p2.to_path_buf());
                        if let Some(p3) = p2.parent() {
                            roots.push(p3.to_path_buf());
                        }
                    }
                }
            }
        }
        // Known dev workspace roots on Windows (used when launched from installed AppData path)
        for fallback in [r"d:\dev\aoi\aoi", r"d:\dev\aoi\aoi-miniskydive"] {
            let p = PathBuf::from(fallback);
            if p.is_dir() && !roots.contains(&p) {
                roots.push(p);
            }
        }

        let mut repo_root: Option<PathBuf> = None;
        let mut py_exe: Option<PathBuf> = None;
        let mut models_dir: Option<PathBuf> = None;

        for r in &roots {
            let daemon_py = r
                .join("integrations")
                .join("miniskydive")
                .join("voice")
                .join("daemon.py");
            if repo_root.is_none() && daemon_py.is_file() {
                repo_root = Some(r.clone());
            }
            let cand_py = r.join(".venv-voice").join("Scripts").join("python.exe");
            if py_exe.is_none() && cand_py.is_file() {
                py_exe = Some(cand_py);
            }
            let cand_models = r
                .join("integrations")
                .join("miniskydive")
                .join(".runtime")
                .join("models");
            if models_dir.is_none() && cand_models.is_dir() {
                models_dir = Some(cand_models);
            }
        }

        if py_exe.is_none() {
            if let Ok(local_app) = std::env::var("LOCALAPPDATA") {
                let app_py = PathBuf::from(local_app)
                    .join("Friday Desktop")
                    .join("voice-daemon")
                    .join(".venv-voice")
                    .join("Scripts")
                    .join("python.exe");
                if app_py.is_file() {
                    py_exe = Some(app_py);
                }
            }
        }

        match (py_exe, repo_root) {
            (Some(py), Some(root)) => Some((py, root, models_dir)),
            _ => None,
        }
    }

    fn daemon_log_path() -> Option<PathBuf> {
        let local_app = std::env::var("LOCALAPPDATA").ok()?;
        let dir = PathBuf::from(local_app).join("friday-desktop");
        let _ = std::fs::create_dir_all(&dir);
        Some(dir.join("voice_daemon.log"))
    }

    pub fn append_supervisor_log(msg: &str) {
        use std::io::Write;
        if let Some(path) = Self::daemon_log_path() {
            if let Ok(mut f) = std::fs::OpenOptions::new().create(true).append(true).open(&path) {
                let ts = std::time::SystemTime::now()
                    .duration_since(std::time::UNIX_EPOCH)
                    .map(|d| d.as_secs())
                    .unwrap_or(0);
                let _ = writeln!(f, "[supervisor {ts}] {msg}");
            }
        }
    }

    pub fn is_loopback_listening() -> bool {
        is_port_open(VOICE_DAEMON_PORT)
    }

    pub fn log_child_exit_if_any(&self) {
        if let Ok(mut guard) = self.child.0.lock() {
            if let Some(ref mut ch) = *guard {
                if let Ok(Some(status)) = ch.try_wait() {
                    let pid = ch.id();
                    Self::append_supervisor_log(&format!(
                        "daemon_child_exited pid={pid} status={status:?} code={:?}",
                        status.code()
                    ));
                    *guard = None;
                }
            }
        }
    }

    pub fn ensure_started(&self, wake_phrase: &str, silence_timeout_s: f32) -> bool {
        let mut guard = match self.child.0.lock() {
            Ok(g) => g,
            Err(_) => return false,
        };
        if let Some(ref mut ch) = *guard {
            match ch.try_wait() {
                Ok(None) => return true,
                Ok(Some(status)) => {
                    let pid = ch.id();
                    Self::append_supervisor_log(&format!(
                        "daemon_child_exited_before_respawn pid={pid} status={status:?} code={:?}",
                        status.code()
                    ));
                    *guard = None;
                }
                Err(e) => {
                    Self::append_supervisor_log(&format!("daemon_child_wait_err err={e}"));
                }
            }
        }
        if is_port_open(VOICE_DAEMON_PORT) {
            return true;
        }
        let Some((py, root, models_dir)) = Self::locate_daemon() else {
            return false;
        };

        let phrase = if wake_phrase.trim().is_empty() {
            "Hey Friday"
        } else {
            wake_phrase.trim()
        };
        let timeout_clamped = silence_timeout_s.clamp(3.0, 20.0);

        let stderr_cfg = Self::daemon_log_path()
            .and_then(|log_path| {
                // Keep previous logs for post-mortem debugging; only rotate past 2 MB
                let over_cap = std::fs::metadata(&log_path)
                    .map(|m| m.len() > 2 * 1024 * 1024)
                    .unwrap_or(false);
                if over_cap {
                    let _ = std::fs::rename(&log_path, log_path.with_extension("log.prev"));
                }
                std::fs::OpenOptions::new()
                    .create(true)
                    .append(true)
                    .open(&log_path)
                    .ok()
            })
            .map(Stdio::from)
            .unwrap_or_else(Stdio::null);

        let mut cmd = Command::new(&py);
        cmd.current_dir(&root)
            .args([
                "-m",
                "integrations.miniskydive.voice.daemon",
                "--host",
                "127.0.0.1",
                "--port",
                &VOICE_DAEMON_PORT.to_string(),
                "--wake-phrase",
                phrase,
                "--silence-timeout-s",
                &format!("{timeout_clamped:.1}"),
            ])
            .stdin(Stdio::null())
            .stdout(Stdio::null())
            .stderr(stderr_cfg);
        if let Some(mdir) = models_dir {
            cmd.env("FRIDAY_VOICE_MODELS_DIR", mdir);
        }

        #[cfg(target_os = "windows")]
        {
            const CREATE_NO_WINDOW: u32 = 0x0800_0000;
            cmd.creation_flags(CREATE_NO_WINDOW);
        }

        match cmd.spawn() {
            Ok(ch) => {
                *guard = Some(ch);
                true
            }
            Err(_) => false,
        }
    }

    /// Terminate any stale python listener still holding loopback port 18792 (e.g. across reinstalls).
    #[cfg(target_os = "windows")]
    fn terminate_stale_loopback_python_listener() {
        const CREATE_NO_WINDOW: u32 = 0x0800_0000;
        let ps_cmd = format!(
            "$c = Get-NetTCPConnection -LocalPort {} -State Listen -ErrorAction SilentlyContinue | Select-Object -First 1; \
             if ($c) {{ \
               $p = Get-Process -Id $c.OwningProcess -ErrorAction SilentlyContinue; \
               if ($p -and $p.ProcessName -match '^python') {{ \
                 Stop-Process -Id $p.Id -Force -ErrorAction SilentlyContinue \
               }} \
             }}",
            VOICE_DAEMON_PORT
        );
        let _ = Command::new("powershell")
            .args(["-NoProfile", "-NonInteractive", "-Command", &ps_cmd])
            .stdin(Stdio::null())
            .stdout(Stdio::null())
            .stderr(Stdio::null())
            .creation_flags(CREATE_NO_WINDOW)
            .status();
    }

    #[cfg(not(target_os = "windows"))]
    fn terminate_stale_loopback_python_listener() {}

    /// Ensure the local voice daemon is running AND matches `EXPECTED_DAEMON_VERSION`.
    /// Replaces stale/orphan listeners cleanly so upgrades take effect immediately.
    pub async fn ensure_started_and_fresh(&self, wake_phrase: &str, silence_timeout_s: f32) -> bool {
        if is_port_open(VOICE_DAEMON_PORT) {
            let h = self.health().await;
            if is_daemon_health_current(&h) {
                return true;
            }
            // Retry once before killing a live listening daemon in case of a brief scheduling spike
            if !h.reachable {
                tokio::time::sleep(Duration::from_millis(500)).await;
                let h_retry = self.health().await;
                if is_daemon_health_current(&h_retry) {
                    return true;
                }
            }
            Self::append_supervisor_log(&format!(
                "replacing_listener reachable={} version={} boot={} state={} failure={:?}",
                h.reachable, h.daemon_version, h.daemon_boot_id, h.state, h.last_failure_reason
            ));
            // Stale or unhealthy listener on 18792 -> graceful authenticated shutdown first
            let _ = self
                .post_json("/control/shutdown", serde_json::json!({}))
                .await;
            for _ in 0..8 {
                if !is_port_open(VOICE_DAEMON_PORT) {
                    break;
                }
                tokio::time::sleep(Duration::from_millis(80)).await;
            }
            if is_port_open(VOICE_DAEMON_PORT) {
                Self::append_supervisor_log("force_killing_stale_listener");
                let this = self.clone();
                let _ = tokio::task::spawn_blocking(move || {
                    this.kill_owned_child_only();
                    Self::terminate_stale_loopback_python_listener();
                })
                .await;
                for _ in 0..18 {
                    if !is_port_open(VOICE_DAEMON_PORT) {
                        break;
                    }
                    tokio::time::sleep(Duration::from_millis(100)).await;
                }
            }
        }
        Self::append_supervisor_log(&format!("spawning_daemon wake_phrase={wake_phrase:?}"));
        self.ensure_started(wake_phrase, silence_timeout_s)
    }

    fn kill_owned_child_only(&self) {
        self.child.kill_and_wait();
    }

    pub fn shutdown(&self) {
        self.stop_event_stream();
        self.kill_owned_child_only();
    }

    fn load_token() -> Option<String> {
        if let Ok(tok) = std::env::var("FRIDAY_VOICE_LOCAL_TOKEN") {
            let trimmed = tok.trim();
            if !trimmed.is_empty() {
                return Some(trimmed.to_string());
            }
        }
        let mut candidates: Vec<PathBuf> = Vec::new();
        if let Ok(cwd) = std::env::current_dir() {
            candidates.push(cwd.join("integrations").join("miniskydive").join(".runtime").join("voice_token"));
            if let Some(p1) = cwd.parent() {
                candidates.push(p1.join("integrations").join("miniskydive").join(".runtime").join("voice_token"));
                if let Some(p2) = p1.parent() {
                    candidates.push(
                        p2.join("aoi-miniskydive")
                            .join("integrations")
                            .join("miniskydive")
                            .join(".runtime")
                            .join("voice_token"),
                    );
                }
            }
        }
        for dev_root in [r"d:\dev\aoi\aoi", r"d:\dev\aoi\aoi-miniskydive"] {
            candidates.push(
                PathBuf::from(dev_root)
                    .join("integrations")
                    .join("miniskydive")
                    .join(".runtime")
                    .join("voice_token"),
            );
        }
        if let Ok(local_app) = std::env::var("LOCALAPPDATA") {
            candidates.push(PathBuf::from(local_app).join("friday-desktop").join("voice_token"));
        }
        for path in candidates {
            if let Ok(content) = std::fs::read_to_string(&path) {
                let tok = content.trim();
                if tok.len() >= 16 {
                    return Some(tok.to_string());
                }
            }
        }
        None
    }

    pub async fn health(&self) -> VoiceDaemonHealth {
        let url = format!("{VOICE_DAEMON_BASE}/health");
        match self.client.get(&url).timeout(Duration::from_millis(2500)).send().await {
            Ok(resp) if resp.status().is_success() => {
                if let Ok(v) = resp.json::<serde_json::Value>().await {
                    let active_channels = v
                        .get("active_channels")
                        .and_then(|x| x.as_array())
                        .map(|arr| {
                            arr.iter()
                                .filter_map(|n| n.as_u64().map(|u| u as u32))
                                .collect::<Vec<u32>>()
                        })
                        .unwrap_or_default();
                    return VoiceDaemonHealth {
                        reachable: true,
                        daemon_version: v
                            .get("daemon_version")
                            .and_then(|x| x.as_str())
                            .unwrap_or("legacy")
                            .to_string(),
                        daemon_boot_id: v
                            .get("daemon_boot_id")
                            .and_then(|x| x.as_str())
                            .unwrap_or("")
                            .to_string(),
                        voice_provider: v
                            .get("voice_provider")
                            .and_then(|x| x.as_str())
                            .unwrap_or("deepgram")
                            .to_string(),
                        stt_provider: v
                            .get("stt_provider")
                            .and_then(|x| x.as_str())
                            .unwrap_or("deepgram_nova3")
                            .to_string(),
                        tts_provider: v
                            .get("tts_provider")
                            .and_then(|x| x.as_str())
                            .unwrap_or("deepgram_jess")
                            .to_string(),
                        gemini_voice_status: v
                            .get("gemini_voice_status")
                            .and_then(|x| x.as_str())
                            .unwrap_or("disabled_temporarily")
                            .to_string(),
                        deepgram_connected: v
                            .get("deepgram_connected")
                            .and_then(|x| x.as_bool())
                            .unwrap_or(false),
                        state: v.get("state").and_then(|x| x.as_str()).unwrap_or("idle").to_string(),
                        runtime_initialized: v
                            .get("runtime_initialized")
                            .and_then(|x| x.as_bool())
                            .unwrap_or(false),
                        mic_connected: v
                            .get("mic_connected")
                            .and_then(|x| x.as_bool())
                            .unwrap_or_else(|| v.get("mic_open").and_then(|x| x.as_bool()).unwrap_or(false)),
                        audio_frames_arriving: v
                            .get("audio_frames_arriving")
                            .and_then(|x| x.as_bool())
                            .unwrap_or(false),
                        wake_model_initialized: v
                            .get("wake_model_initialized")
                            .and_then(|x| x.as_bool())
                            .unwrap_or_else(|| v.get("kws_ready").and_then(|x| x.as_bool()).unwrap_or(false)),
                        wake_inference_active: v
                            .get("wake_inference_active")
                            .and_then(|x| x.as_bool())
                            .unwrap_or(false),
                        wake_detection_operational: v
                            .get("wake_detection_operational")
                            .and_then(|x| x.as_bool())
                            .unwrap_or(false),
                        recovery_state: v
                            .get("recovery_state")
                            .and_then(|x| x.as_str())
                            .unwrap_or("HEALTHY")
                            .to_string(),
                        target_subsystem: v
                            .get("target_subsystem")
                            .and_then(|x| x.as_str())
                            .map(|s| s.to_string()),
                        failure_diagnosis: v
                            .get("failure_diagnosis")
                            .and_then(|x| x.as_str())
                            .unwrap_or("")
                            .to_string(),
                        recovery_attempts: v
                            .get("recovery_attempts")
                            .and_then(|x| x.as_u64())
                            .unwrap_or(0) as u32,
                        next_retry_in_ms: v.get("next_retry_in_ms").and_then(|x| x.as_u64()),
                        audio_condition: v
                            .get("audio_condition")
                            .and_then(|x| x.as_str())
                            .unwrap_or("")
                            .to_string(),
                        capture_thread_state: v
                            .get("capture_thread_state")
                            .and_then(|x| x.as_str())
                            .unwrap_or("")
                            .to_string(),
                        inference_thread_state: v
                            .get("inference_thread_state")
                            .and_then(|x| x.as_str())
                            .unwrap_or("")
                            .to_string(),
                        device_state: v
                            .get("device_state")
                            .and_then(|x| x.as_str())
                            .unwrap_or("")
                            .to_string(),
                        frame_seq: v.get("frame_seq").and_then(|x| x.as_u64()).unwrap_or(0),
                        processed_seq: v.get("processed_seq").and_then(|x| x.as_u64()).unwrap_or(0),
                        inference_seq: v.get("inference_seq").and_then(|x| x.as_u64()).unwrap_or(0),
                        last_frame_age_ms: v.get("last_frame_age_ms").and_then(|x| x.as_f64()),
                        last_processed_age_ms: v.get("last_processed_age_ms").and_then(|x| x.as_f64()),
                        last_inference_age_ms: v.get("last_inference_age_ms").and_then(|x| x.as_f64()),
                        buffer_occupancy: v
                            .get("buffer_occupancy")
                            .and_then(|x| x.as_u64())
                            .unwrap_or(0) as u32,
                        dropped_frames: v.get("dropped_frames").and_then(|x| x.as_u64()).unwrap_or(0),
                        buffer_overruns: v.get("buffer_overruns").and_then(|x| x.as_u64()).unwrap_or(0),
                        processing_latency_ms: v
                            .get("processing_latency_ms")
                            .and_then(|x| x.as_f64())
                            .unwrap_or(0.0),
                        preferred_device_missing: v
                            .get("preferred_device_missing")
                            .and_then(|x| x.as_bool())
                            .unwrap_or(false),
                        policy_reason: v
                            .get("policy_reason")
                            .and_then(|x| x.as_str())
                            .unwrap_or("")
                            .to_string(),
                        mic_open: v.get("mic_open").and_then(|x| x.as_bool()).unwrap_or(false),
                        mic_muted: v.get("mic_muted").and_then(|x| x.as_bool()).unwrap_or(false),
                        privacy_paused: v.get("privacy_paused").and_then(|x| x.as_bool()).unwrap_or(false),
                        privacy_pause_reason: v
                            .get("privacy_pause_reason")
                            .and_then(|x| x.as_str())
                            .unwrap_or("")
                            .to_string(),
                        kws_ready: v.get("kws_ready").and_then(|x| x.as_bool()).unwrap_or(false),
                        asr_ready: v.get("asr_ready").and_then(|x| x.as_bool()).unwrap_or(false),
                        tts_primary: v.get("tts_primary").and_then(|x| x.as_str()).unwrap_or("none").to_string(),
                        wake_enabled: v.get("wake_enabled").and_then(|x| x.as_bool()).unwrap_or(false),
                        mic_enabled: v.get("mic_enabled").and_then(|x| x.as_bool()).unwrap_or(false),
                        device_name: v
                            .get("device_name")
                            .and_then(|x| x.as_str())
                            .unwrap_or("")
                            .to_string(),
                        sample_rate: v.get("sample_rate").and_then(|x| x.as_u64()).unwrap_or(16000) as u32,
                        capture_channels: v.get("capture_channels").and_then(|x| x.as_u64()).unwrap_or(1) as u32,
                        active_channels,
                        rms_db: v.get("rms_db").and_then(|x| x.as_f64()).unwrap_or(-96.0),
                        peak_db: v.get("peak_db").and_then(|x| x.as_f64()).unwrap_or(-96.0),
                        clipping_count: v.get("clipping_count").and_then(|x| x.as_u64()).unwrap_or(0),
                        full_duplex_mode: v
                            .get("full_duplex_mode")
                            .and_then(|x| x.as_str())
                            .unwrap_or("degraded_half_duplex")
                            .to_string(),
                        last_failure_reason: v
                            .get("last_failure_reason")
                            .and_then(|x| x.as_str())
                            .map(|s| s.to_string()),
                    };
                }
            }
            _ => {}
        }
        VoiceDaemonHealth {
            reachable: false,
            state: "unavailable".to_string(),
            ..Default::default()
        }
    }

    pub async fn status(&self) -> Result<serde_json::Value, String> {
        let tok = Self::load_token().ok_or_else(|| "Voice daemon token unavailable".to_string())?;
        let resp = self
            .client
            .get(format!("{VOICE_DAEMON_BASE}/status"))
            .bearer_auth(tok)
            .timeout(Duration::from_secs(3))
            .send()
            .await
            .map_err(|e| format!("Voice daemon unreachable: {e}"))?;
        if !resp.status().is_success() {
            return Err(format!("Voice daemon HTTP {}", resp.status()));
        }
        resp.json::<serde_json::Value>()
            .await
            .map_err(|e| format!("Invalid JSON: {e}"))
    }

    pub async fn devices(&self) -> Result<Vec<VoiceDaemonDevice>, String> {
        let tok = Self::load_token().ok_or_else(|| "Voice daemon token unavailable".to_string())?;
        let resp = self
            .client
            .get(format!("{VOICE_DAEMON_BASE}/devices"))
            .bearer_auth(tok)
            .timeout(Duration::from_secs(3))
            .send()
            .await
            .map_err(|e| format!("Voice daemon unreachable: {e}"))?;
        if !resp.status().is_success() {
            return Err(format!("Voice daemon HTTP {}", resp.status()));
        }
        let v: serde_json::Value = resp.json().await.map_err(|e| format!("Invalid JSON: {e}"))?;
        let list = v
            .get("devices")
            .and_then(|d| serde_json::from_value::<Vec<VoiceDaemonDevice>>(d.clone()).ok())
            .unwrap_or_default();
        Ok(list)
    }

    pub async fn post_json(&self, path: &str, body: serde_json::Value) -> Result<serde_json::Value, String> {
        let safe_path = match path {
            "/config"
            | "/control/start-listening"
            | "/control/stop-listening"
            | "/control/rearm"
            | "/control/speaking"
            | "/control/executing"
            | "/control/privacy-pause"
            | "/control/mute"
            | "/control/emergency-stop"
            | "/control/cancel-tts"
            | "/control/diagnostic-test"
            | "/control/system-event"
            | "/control/recover"
            | "/control/shutdown" => path,
            _ => return Err("Unsupported voice daemon path".to_string()),
        };
        let timeout_secs = if safe_path == "/control/diagnostic-test" { 10 } else { 4 };
        let tok = Self::load_token().ok_or_else(|| "Voice daemon token unavailable".to_string())?;
        let resp = self
            .client
            .post(format!("{VOICE_DAEMON_BASE}{safe_path}"))
            .bearer_auth(tok)
            .json(&body)
            .timeout(Duration::from_secs(timeout_secs))
            .send()
            .await
            .map_err(|e| format!("Voice daemon unreachable: {e}"))?;
        if !resp.status().is_success() {
            return Err(format!("Voice daemon HTTP {}", resp.status()));
        }
        resp.json::<serde_json::Value>()
            .await
            .map_err(|e| format!("Invalid JSON: {e}"))
    }

    pub async fn tts_data_url(
        &self,
        text: &str,
        voice_id: Option<&str>,
        rate: Option<f32>,
    ) -> Result<String, String> {
        let tok = Self::load_token().ok_or_else(|| "Voice daemon token unavailable".to_string())?;
        let mut payload = serde_json::json!({ "text": text });
        if let Some(vid) = voice_id {
            payload["voice_id"] = serde_json::json!(vid);
        }
        if let Some(r) = rate {
            payload["rate"] = serde_json::json!(r);
        }
        let resp = self
            .client
            .post(format!("{VOICE_DAEMON_BASE}/tts"))
            .bearer_auth(tok)
            .json(&payload)
            .timeout(Duration::from_secs(12))
            .send()
            .await
            .map_err(|e| format!("Voice daemon TTS unreachable: {e}"))?;
        if !resp.status().is_success() {
            return Err(format!("Voice daemon TTS HTTP {}", resp.status()));
        }
        let mime = resp
            .headers()
            .get(reqwest::header::CONTENT_TYPE)
            .and_then(|v| v.to_str().ok())
            .unwrap_or("audio/mpeg")
            .split(';')
            .next()
            .unwrap_or("audio/mpeg")
            .to_string();
        let bytes = resp.bytes().await.map_err(|e| format!("TTS body error: {e}"))?;
        let b64 = base64::engine::general_purpose::STANDARD.encode(&bytes);
        Ok(format!("data:{mime};base64,{b64}"))
    }

    pub async fn stream_tts_pcm(
        &self,
        app: AppHandle,
        stream_id: String,
        text: String,
        response_id: String,
        client_id: String,
        conversation_id: String,
        cancel_gen: Arc<std::sync::atomic::AtomicU64>,
        my_gen: u64,
    ) -> Result<(), String> {
        let emit_chunk = |chunk: crate::aoi_client::AoiTtsStreamChunk| {
            let _ = app.emit("friday-tts-stream-chunk", chunk);
        };
        let Some(tok) = Self::load_token() else {
            emit_chunk(crate::aoi_client::AoiTtsStreamChunk {
                stream_id,
                request_id: String::new(),
                pcm_b64: String::new(),
                sample_rate: 24000,
                done: true,
                cancelled: false,
                error: Some("Local voice daemon token unavailable".to_string()),
                voice_id: "deepgram:jess".to_string(),
                provider: "deepgram".to_string(),
                model: "flux-jess-en".to_string(),
                ttfa_ms: None,
                http_status: None,
            });
            return Ok(());
        };
        let t0 = std::time::Instant::now();
        let resp = match self
            .client
            .post(format!("{VOICE_DAEMON_BASE}/tts/stream"))
            .bearer_auth(&tok)
            .json(&serde_json::json!({
                "text": text,
                "response_id": response_id,
                "conversation_id": conversation_id,
                "client_id": client_id,
            }))
            .timeout(Duration::from_secs(25))
            .send()
            .await
        {
            Ok(r) => r,
            Err(e) => {
                emit_chunk(crate::aoi_client::AoiTtsStreamChunk {
                    stream_id,
                    request_id: String::new(),
                    pcm_b64: String::new(),
                    sample_rate: 24000,
                    done: true,
                    cancelled: false,
                    error: Some(format!("Deepgram voice daemon unreachable: {e}")),
                    voice_id: "deepgram:jess".to_string(),
                    provider: "deepgram".to_string(),
                    model: "flux-jess-en".to_string(),
                    ttfa_ms: None,
                    http_status: None,
                });
                return Ok(());
            }
        };

        let request_id = resp
            .headers()
            .get("X-Friday-Voice-Request-Id")
            .and_then(|v| v.to_str().ok())
            .unwrap_or("")
            .to_string();

        if cancel_gen.load(Ordering::SeqCst) != my_gen {
            drop(resp);
            let _ = self
                .post_json(
                    "/control/cancel-tts",
                    serde_json::json!({
                        "request_id": request_id,
                        "response_id": response_id,
                        "reason": "cancelled_before_audio",
                        "played_audio_duration_ms": 0,
                    }),
                )
                .await;
            emit_chunk(crate::aoi_client::AoiTtsStreamChunk {
                stream_id,
                request_id,
                pcm_b64: String::new(),
                sample_rate: 24000,
                done: true,
                cancelled: true,
                error: None,
                voice_id: "deepgram:jess".to_string(),
                provider: "deepgram".to_string(),
                model: "flux-jess-en".to_string(),
                ttfa_ms: None,
                http_status: None,
            });
            return Ok(());
        }

        let status = resp.status();
        if !status.is_success() {
            let code = status.as_u16();
            let body = resp.text().await.unwrap_or_default();
            emit_chunk(crate::aoi_client::AoiTtsStreamChunk {
                stream_id,
                request_id,
                pcm_b64: String::new(),
                sample_rate: 24000,
                done: true,
                cancelled: false,
                error: Some(format!(
                    "Deepgram TTS unavailable (HTTP {code}): {}",
                    body.chars().take(140).collect::<String>()
                )),
                voice_id: "deepgram:jess".to_string(),
                provider: "deepgram".to_string(),
                model: "flux-jess-en".to_string(),
                ttfa_ms: None,
                http_status: Some(code),
            });
            return Ok(());
        }

        let sample_rate: u32 = resp
            .headers()
            .get("X-Friday-Voice-Sample-Rate")
            .and_then(|v| v.to_str().ok())
            .and_then(|s| s.parse::<u32>().ok())
            .filter(|&sr| sr >= 8000)
            .unwrap_or(24000);
        let voice_id = resp
            .headers()
            .get("X-Friday-Voice-Id")
            .and_then(|v| v.to_str().ok())
            .unwrap_or("deepgram:jess")
            .to_string();
        let provider = resp
            .headers()
            .get("X-Friday-Voice-Provider")
            .and_then(|v| v.to_str().ok())
            .unwrap_or("deepgram")
            .to_string();
        let model = resp
            .headers()
            .get("X-Friday-Voice-Model")
            .and_then(|v| v.to_str().ok())
            .unwrap_or("flux-jess-en")
            .to_string();

        let mut stream = resp.bytes_stream();
        let mut first = true;
        while let Some(item) = stream.next().await {
            if cancel_gen.load(Ordering::SeqCst) != my_gen {
                drop(stream);
                emit_chunk(crate::aoi_client::AoiTtsStreamChunk {
                    stream_id,
                    request_id,
                    pcm_b64: String::new(),
                    sample_rate,
                    done: true,
                    cancelled: true,
                    error: None,
                    voice_id,
                    provider,
                    model,
                    ttfa_ms: None,
                    http_status: None,
                });
                return Ok(());
            }
            match item {
                Ok(bytes) if !bytes.is_empty() => {
                    let ttfa = if first {
                        first = false;
                        Some(t0.elapsed().as_millis() as u64)
                    } else {
                        None
                    };
                    emit_chunk(crate::aoi_client::AoiTtsStreamChunk {
                        stream_id: stream_id.clone(),
                        request_id: request_id.clone(),
                        pcm_b64: base64::engine::general_purpose::STANDARD.encode(&bytes),
                        sample_rate,
                        done: false,
                        cancelled: false,
                        error: None,
                        voice_id: voice_id.clone(),
                        provider: provider.clone(),
                        model: model.clone(),
                        ttfa_ms: ttfa,
                        http_status: None,
                    });
                }
                Ok(_) => {}
                Err(e) => {
                    emit_chunk(crate::aoi_client::AoiTtsStreamChunk {
                        stream_id,
                        request_id,
                        pcm_b64: String::new(),
                        sample_rate,
                        done: true,
                        cancelled: false,
                        error: Some(format!("Deepgram audio stream interrupted: {e}")),
                        voice_id,
                        provider,
                        model,
                        ttfa_ms: None,
                        http_status: None,
                    });
                    return Ok(());
                }
            }
        }
        emit_chunk(crate::aoi_client::AoiTtsStreamChunk {
            stream_id,
            request_id,
            pcm_b64: String::new(),
            sample_rate,
            done: true,
            cancelled: false,
            error: None,
            voice_id,
            provider,
            model,
            ttfa_ms: None,
            http_status: None,
        });
        Ok(())
    }

    pub fn start_event_stream(&self, app: AppHandle) {
        // Monotonic generation token: prevents duplicate concurrent SSE loops if stop+start race!
        if self.sse_gen.load(Ordering::SeqCst) % 2 == 1 {
            return;
        }
        let my_gen = self.sse_gen.fetch_add(1, Ordering::SeqCst) + 1;
        if my_gen % 2 == 0 {
            // Another caller raced us into active state
            return;
        }
        let sse_gen = self.sse_gen.clone();
        let client = reqwest::Client::builder()
            .connect_timeout(Duration::from_millis(2000))
            .build()
            .unwrap_or_else(|_| reqwest::Client::new());

        tauri::async_runtime::spawn(async move {
            let mut backoff_ms: u64 = 800;
            let mut sse_fail_streak: u32 = 0;
            while sse_gen.load(Ordering::SeqCst) == my_gen {
                let Some(tok) = Self::load_token() else {
                    let _ = app.emit(
                        "voice-daemon-event",
                        serde_json::json!({ "type": "daemon_unavailable", "reason": "missing_token" }),
                    );
                    tokio::time::sleep(Duration::from_millis(backoff_ms)).await;
                    backoff_ms = (backoff_ms * 2).min(8000);
                    continue;
                };
                // Header timeout (10s) prevents hanging indefinitely if loopback accepts TCP but stalls headers!
                let send_res = tokio::time::timeout(
                    Duration::from_secs(10),
                    client
                        .get(format!("{VOICE_DAEMON_BASE}/events"))
                        .bearer_auth(tok)
                        .send(),
                )
                .await;
                match send_res {
                    Ok(Ok(resp)) if resp.status().is_success() => {
                        backoff_ms = 800;
                        sse_fail_streak = 0;
                        let mut stream = resp.bytes_stream();
                        let mut buf = String::new();
                        while sse_gen.load(Ordering::SeqCst) == my_gen {
                            // Watchdog read timeout (35s): daemon sends `: keepalive\n\n` every 12s,
                            // so 35s of total silence proves a half-open / stalled loopback SSE socket!
                            let next_item = match tokio::time::timeout(
                                Duration::from_secs(35),
                                stream.next(),
                            )
                            .await
                            {
                                Ok(item) => item,
                                Err(_elapsed) => {
                                    let _ = app.emit(
                                        "voice-daemon-event",
                                        serde_json::json!({
                                            "type": "sse_stalled_reconnecting",
                                            "reason": "sse_keepalive_timeout"
                                        }),
                                    );
                                    break;
                                }
                            };
                            match next_item {
                                Some(Ok(chunk)) => {
                                    buf.push_str(&String::from_utf8_lossy(&chunk));
                                    while let Some(pos) = buf.find("\n\n") {
                                        let frame = buf[..pos].to_string();
                                        buf.drain(..pos + 2);
                                        for line in frame.lines() {
                                            if let Some(json_str) = line.strip_prefix("data:") {
                                                if let Ok(val) = serde_json::from_str::<serde_json::Value>(json_str.trim()) {
                                                    // Keep Notch visible on wake/listening even from hidden/fullscreen standby WITHOUT stealing focus!
                                                    if let Some(evt_type) = val.get("type").and_then(|t| t.as_str()) {
                                                        if evt_type == "wake_detected" || evt_type == "listening" {
                                                            if let Some(st) = app.try_state::<crate::AppState>() {
                                                                let ov = st.overlay.get_state();
                                                                if ov.mode != "suppressed_lock_screen" {
                                                                    st.overlay.set_transient_activity(true);
                                                                    if let Some(island) = app.get_webview_window("island") {
                                                                        let _ = island.show();
                                                                        crate::win_native::ensure_topmost_no_activate(&island);
                                                                    }
                                                                }
                                                            }
                                                        } else if matches!(
                                                            evt_type,
                                                            "session_ended" | "idle" | "stopped" | "globally_muted" | "privacy_paused"
                                                        ) {
                                                            if let Some(st) = app.try_state::<crate::AppState>() {
                                                                st.overlay.set_transient_activity(false);
                                                            }
                                                        }
                                                    }
                                                    let _ = app.emit("voice-daemon-event", val);
                                                }
                                            }
                                        }
                                    }
                                }
                                Some(Err(_)) | None => break,
                            }
                        }
                    }
                    _ => {
                        sse_fail_streak = sse_fail_streak.saturating_add(1);
                        if sse_fail_streak >= 2 {
                            let _ = app.emit(
                                "voice-daemon-event",
                                serde_json::json!({ "type": "daemon_unavailable", "reason": "unreachable" }),
                            );
                        }
                    }
                }
                if sse_gen.load(Ordering::SeqCst) != my_gen {
                    break;
                }
                tokio::time::sleep(Duration::from_millis(backoff_ms)).await;
                backoff_ms = (backoff_ms * 2).min(8000);
            }
        });
    }

    pub fn stop_event_stream(&self) {
        let cur = self.sse_gen.load(Ordering::SeqCst);
        if cur % 2 == 1 {
            let _ = self
                .sse_gen
                .compare_exchange(cur, cur + 1, Ordering::SeqCst, Ordering::SeqCst);
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn classifies_discord_and_games_while_ignoring_voicemeeter_and_friday() {
        assert_eq!(
            classify_active_mic_key(r"C:#Users#bleu#AppData#Local#Discord#app-1.0.9220#Discord.exe"),
            Some(("discord_voice", "Discord.exe".to_string()))
        );
        assert_eq!(
            classify_active_mic_key(r"G:#Riot Games#VALORANT#live#ShooterGame#Binaries#Win64#VALORANT-Win64-Shipping.exe"),
            Some(("game_voice", "VALORANT-Win64-Shipping.exe".to_string()))
        );
        assert_eq!(
            classify_active_mic_key(r"C:#Program Files (x86)#VB#Voicemeeter#voicemeeter.exe"),
            None
        );
        assert_eq!(
            classify_active_mic_key(r"C:#Users#bleu#AppData#Local#Friday Desktop#friday-desktop.exe"),
            None
        );
    }

    #[test]
    fn resolves_centralized_wake_policy_for_all_desktop_modes() {
        let mut cfg = DesktopSettings::default();
        cfg.voice_enabled = true;
        cfg.permissions.microphone = true;
        cfg.wake_word_enabled = true;
        cfg.voice_global_mute = false;
        cfg.voice_game_mode_auto_pause = true;
        cfg.voice_game_mode_manual_override = false;
        cfg.game_mode_voice_enabled = true;

        let clean_sig = VoicePrivacySignal::default();

        // Normal desktop -> active wake
        let d_normal = resolve_wake_policy(&cfg, "desktop", false, &clean_sig);
        assert!(d_normal.wants_daemon);
        assert!(!d_normal.should_pause);
        assert!(!d_normal.should_mute);
        assert_eq!(d_normal.policy_state, "active");

        // Windows Lock Screen -> ALWAYS paused even if manual override is true
        cfg.voice_game_mode_manual_override = true;
        let d_lock = resolve_wake_policy(&cfg, "suppressed_lock_screen", false, &clean_sig);
        assert!(d_lock.should_pause);
        assert_eq!(d_lock.pause_reason, "lock_screen");

        // Game Mode with manual override + game_mode_voice_enabled -> active
        let d_game_ok = resolve_wake_policy(&cfg, "game_mode", true, &clean_sig);
        assert!(!d_game_ok.should_pause);
        assert_eq!(d_game_ok.policy_state, "active");

        // Game Mode with auto_pause and no manual override -> paused
        cfg.voice_game_mode_manual_override = false;
        let d_game_pause = resolve_wake_policy(&cfg, "game_mode", true, &clean_sig);
        assert!(d_game_pause.should_pause);
        assert_eq!(d_game_pause.pause_reason, "gaming");

        // Active Discord voice call -> paused
        let discord_sig = VoicePrivacySignal {
            discord_voice_active: true,
            should_pause: true,
            reason: "discord_voice".to_string(),
            ..Default::default()
        };
        let d_discord = resolve_wake_policy(&cfg, "desktop", false, &discord_sig);
        assert!(d_discord.should_pause);
        assert_eq!(d_discord.pause_reason, "discord_voice");

        // Global mute -> muted
        cfg.voice_global_mute = true;
        let d_muted = resolve_wake_policy(&cfg, "desktop", false, &clean_sig);
        assert!(d_muted.should_mute);
        assert_eq!(d_muted.policy_state, "globally_muted");
    }

    #[test]
    fn detects_stale_daemon_versions() {
        let mut h = VoiceDaemonHealth {
            reachable: true,
            daemon_version: "legacy".to_string(),
            ..Default::default()
        };
        assert!(!is_daemon_health_current(&h));
        h.daemon_version = EXPECTED_DAEMON_VERSION.to_string();
        assert!(is_daemon_health_current(&h));
    }

    #[test]
    fn dropping_cloned_bridge_never_stops_sse_or_kills_shared_owner() {
        let owner = VoiceDaemonBridge::new();
        owner.sse_gen.store(1, Ordering::SeqCst); // Simulate active SSE listener
        let strong_before = Arc::strong_count(&owner.child);
        {
            // Mirrors `let daemon = state.voice_daemon.clone(); tokio::spawn(async move { ... });`
            let cloned = owner.clone();
            assert_eq!(Arc::strong_count(&owner.child), strong_before + 1);
            drop(cloned);
        }
        assert_eq!(Arc::strong_count(&owner.child), strong_before);
        // CRITICAL regression check: dropping a clone MUST NOT call shutdown()/stop_event_stream()!
        assert_eq!(owner.sse_gen.load(Ordering::SeqCst), 1);
    }
}
