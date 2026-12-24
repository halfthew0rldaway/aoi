//! Local high-performance streaming STT sidecar manager (`faster-whisper` on CUDA/CPU)
//! and adaptive local-first + AOI cloud fallback router.

use serde::{Deserialize, Serialize};
use std::net::{SocketAddr, TcpStream};
use std::path::PathBuf;
use std::process::{Child, Command, Stdio};
use std::sync::{Mutex, OnceLock};
use std::time::Duration;

#[cfg(target_os = "windows")]
use std::os::windows::process::CommandExt;

const STT_PORT: u16 = 18791;
const STT_BASE: &str = "http://127.0.0.1:18791";

fn is_port_open(port: u16) -> bool {
    let addr = SocketAddr::from(([127, 0, 0, 1], port));
    TcpStream::connect_timeout(&addr, Duration::from_millis(120)).is_ok()
}

fn system_python_has_faster_whisper() -> bool {
    static HAS_FW: OnceLock<bool> = OnceLock::new();
    *HAS_FW.get_or_init(|| {
        let mut cmd = Command::new("python");
        cmd.args([
            "-c",
            "import importlib.util, sys; sys.exit(0 if importlib.util.find_spec('faster_whisper') else 1)",
        ])
        .stdout(Stdio::null())
        .stderr(Stdio::null());
        #[cfg(target_os = "windows")]
        {
            const CREATE_NO_WINDOW: u32 = 0x0800_0000;
            cmd.creation_flags(CREATE_NO_WINDOW);
        }
        matches!(cmd.status(), Ok(s) if s.success())
    })
}

#[derive(Debug, Clone, Serialize, Deserialize, Default)]
#[serde(rename_all = "camelCase")]
pub struct AudioDiagnostics {
    #[serde(default, alias = "duration_ms")]
    pub duration_ms: u64,
    #[serde(default, alias = "sample_rate")]
    pub sample_rate: u32,
    #[serde(default)]
    pub rms: f32,
    #[serde(default, alias = "rms_db")]
    pub rms_db: f32,
    #[serde(default)]
    pub peak: f32,
    #[serde(default)]
    pub clipped: bool,
    #[serde(default, alias = "snr_db")]
    pub snr_db: f32,
    #[serde(default, alias = "has_speech")]
    pub has_speech: bool,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct SttHealthStatus {
    pub available: bool,
    pub ready: bool,
    pub loading: bool,
    pub profile: String,
    pub model: String,
    pub device: String,
    pub compute_type: String,
    pub error: Option<String>,
}

impl Default for SttHealthStatus {
    fn default() -> Self {
        Self {
            available: false,
            ready: false,
            loading: false,
            profile: "balanced".to_string(),
            model: String::new(),
            device: "cpu".to_string(),
            compute_type: String::new(),
            error: None,
        }
    }
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct SttTranscribeResult {
    pub ok: bool,
    pub text: String,
    pub error: Option<String>,
    pub language: String,
    pub confidence: f32,
    pub engine: String,
    pub device: String,
    pub latency_ms: u64,
    pub is_partial: bool,
    pub used_fallback: bool,
    pub audio_diagnostics: Option<AudioDiagnostics>,
}

pub struct LocalSttSupervisor {
    child: Mutex<Option<Child>>,
    client: reqwest::Client,
}

impl LocalSttSupervisor {
    pub fn new() -> Self {
        let client = reqwest::Client::builder()
            .timeout(Duration::from_secs(18))
            .connect_timeout(Duration::from_millis(600))
            .build()
            .unwrap_or_else(|_| reqwest::Client::new());
        Self {
            child: Mutex::new(None),
            client,
        }
    }

    fn locate_worker() -> Option<(PathBuf, PathBuf)> {
        let mut candidates: Vec<PathBuf> = Vec::new();
        if let Ok(cwd) = std::env::current_dir() {
            candidates.push(cwd.join("stt-worker"));
            if let Some(parent) = cwd.parent() {
                candidates.push(parent.join("stt-worker"));
            }
        }
        if let Ok(exe) = std::env::current_exe() {
            if let Some(dir) = exe.parent() {
                candidates.push(dir.join("stt-worker"));
                if let Some(p1) = dir.parent() {
                    candidates.push(p1.join("stt-worker"));
                    if let Some(p2) = p1.parent() {
                        candidates.push(p2.join("stt-worker"));
                        if let Some(p3) = p2.parent() {
                            candidates.push(p3.join("stt-worker"));
                        }
                    }
                }
            }
        }
        if let Ok(local_app) = std::env::var("LOCALAPPDATA") {
            let base = PathBuf::from(local_app);
            candidates.push(base.join("friday-desktop").join("stt-worker"));
            candidates.push(base.join("Friday Desktop").join("stt-worker"));
        }

        for dir in candidates {
            let script = dir.join("friday_stt_server.py");
            if !script.is_file() {
                continue;
            }
            let venv_py = dir.join(".venv").join("Scripts").join("python.exe");
            if venv_py.is_file() {
                return Some((venv_py, script));
            }
            // Only use system python if it actually has `faster_whisper` installed —
            // otherwise spawning it leaves port 18791 stuck forever at `loading: true, device: "unloaded"`.
            if system_python_has_faster_whisper() {
                return Some((PathBuf::from("python"), script));
            }
            return None;
        }
        None
    }

    pub fn ensure_started(&self, profile: &str) -> bool {
        let mut guard = match self.child.lock() {
            Ok(g) => g,
            Err(_) => return false,
        };
        if let Some(ref mut ch) = *guard {
            if let Ok(None) = ch.try_wait() {
                return true;
            }
        }
        // Never spawn a duplicate worker when 127.0.0.1:18791 is already served
        // (prevents Windows SO_REUSEADDR multi-bind zombies across app restarts).
        if is_port_open(STT_PORT) {
            return true;
        }
        let Some((py, script)) = Self::locate_worker() else {
            return false;
        };

        let mut cmd = Command::new(&py);
        cmd.env("HF_HUB_DISABLE_XET", "1")
            .arg(&script)
            .arg("--host")
            .arg("127.0.0.1")
            .arg("--port")
            .arg(STT_PORT.to_string())
            .arg("--profile")
            .arg(if profile.is_empty() { "balanced" } else { profile })
            .stdin(Stdio::null())
            .stdout(Stdio::null())
            .stderr(Stdio::null());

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

    pub fn shutdown(&self) {
        if let Ok(mut guard) = self.child.lock() {
            if let Some(mut ch) = guard.take() {
                #[cfg(target_os = "windows")]
                {
                    // Kill entire process tree so the venv trampoline's child python.exe is not orphaned.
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

    /// Non-spawning health check (never boots the heavy Whisper worker on idle/cloud_first status polls).
    pub async fn peek_health(&self, profile: &str) -> SttHealthStatus {
        if !is_port_open(STT_PORT) {
            return SttHealthStatus {
                available: Self::locate_worker().is_some(),
                ready: false,
                loading: false,
                profile: profile.to_string(),
                error: Some("On-demand (idle)".to_string()),
                ..Default::default()
            };
        }
        self.query_health_http(profile, true).await
    }

    pub async fn health(&self, profile: &str) -> SttHealthStatus {
        let spawned = self.ensure_started(profile);
        self.query_health_http(profile, spawned).await
    }

    async fn query_health_http(&self, profile: &str, spawned: bool) -> SttHealthStatus {
        let url = format!("{STT_BASE}/health");
        match self.client.get(&url).timeout(Duration::from_millis(900)).send().await {
            Ok(resp) if resp.status().is_success() => {
                if let Ok(v) = resp.json::<serde_json::Value>().await {
                    return SttHealthStatus {
                        available: true,
                        ready: v.get("ready").and_then(|x| x.as_bool()).unwrap_or(false),
                        loading: v.get("loading").and_then(|x| x.as_bool()).unwrap_or(false),
                        profile: v
                            .get("profile")
                            .and_then(|x| x.as_str())
                            .unwrap_or(profile)
                            .to_string(),
                        model: v.get("model").and_then(|x| x.as_str()).unwrap_or("").to_string(),
                        device: v.get("device").and_then(|x| x.as_str()).unwrap_or("cpu").to_string(),
                        compute_type: v
                            .get("compute_type")
                            .and_then(|x| x.as_str())
                            .unwrap_or("")
                            .to_string(),
                        error: v.get("error").and_then(|x| x.as_str()).map(|s| s.to_string()),
                    };
                }
            }
            _ => {}
        }
        SttHealthStatus {
            available: spawned,
            ready: false,
            loading: spawned,
            profile: profile.to_string(),
            error: if spawned {
                Some("Starting local Whisper engine…".to_string())
            } else {
                Some("Local STT worker not installed".to_string())
            },
            ..Default::default()
        }
    }

    pub async fn set_profile(&self, profile: &str) -> Result<(), String> {
        // Never spawn the heavy Whisper worker solely because initial settings synced a profile name.
        if !is_port_open(STT_PORT) {
            return Ok(());
        }
        let url = format!("{STT_BASE}/profile?profile={}", urlencoding_simple(profile));
        let _ = self.client.post(&url).timeout(Duration::from_secs(3)).send().await;
        Ok(())
    }

    pub async fn unload_gpu(&self, reason: &str) -> bool {
        let url = format!("{STT_BASE}/unload_gpu?reason={}", urlencoding_simple(reason));
        match self.client.post(&url).timeout(Duration::from_secs(3)).send().await {
            Ok(resp) if resp.status().is_success() => resp
                .json::<serde_json::Value>()
                .await
                .ok()
                .and_then(|v| v.get("released").and_then(|x| x.as_bool()))
                .unwrap_or(false),
            _ => false,
        }
    }

    pub async fn transcribe_local(
        &self,
        audio_bytes: Vec<u8>,
        lang: &str,
        hotwords: &str,
        prompt: &str,
        is_partial: bool,
        profile: &str,
        device_hint: Option<&str>,
    ) -> Result<SttTranscribeResult, String> {
        self.ensure_started(profile);
        let url = format!(
            "{STT_BASE}/transcribe?lang={}&hotwords={}&prompt={}&partial={}&profile={}&device_hint={}",
            urlencoding_simple(lang),
            urlencoding_simple(hotwords),
            urlencoding_simple(prompt),
            if is_partial { "1" } else { "0" },
            urlencoding_simple(profile),
            urlencoding_simple(device_hint.unwrap_or("")),
        );
        let timeout = if is_partial {
            Duration::from_secs(4)
        } else {
            Duration::from_secs(20)
        };
        let resp = self
            .client
            .post(&url)
            .timeout(timeout)
            .header("Content-Type", "audio/wav")
            .body(audio_bytes)
            .send()
            .await
            .map_err(|e| format!("Local STT unreachable: {e}"))?;

        let v: serde_json::Value = resp
            .json()
            .await
            .map_err(|e| format!("Local STT invalid JSON: {e}"))?;

        let diag: Option<AudioDiagnostics> = v
            .get("audio_diagnostics")
            .and_then(|d| serde_json::from_value(d.clone()).ok());

        Ok(SttTranscribeResult {
            ok: v.get("ok").and_then(|x| x.as_bool()).unwrap_or(false),
            text: v.get("text").and_then(|x| x.as_str()).unwrap_or("").to_string(),
            error: v
                .get("error")
                .and_then(|x| x.as_str())
                .filter(|s| !s.is_empty())
                .map(|s| s.to_string()),
            language: v.get("language").and_then(|x| x.as_str()).unwrap_or("id").to_string(),
            confidence: v.get("confidence").and_then(|x| x.as_f64()).unwrap_or(0.0) as f32,
            engine: v
                .get("engine")
                .and_then(|x| x.as_str())
                .unwrap_or("faster-whisper")
                .to_string(),
            device: v.get("device").and_then(|x| x.as_str()).unwrap_or("cpu").to_string(),
            latency_ms: v.get("latency_ms").and_then(|x| x.as_u64()).unwrap_or(0),
            is_partial,
            used_fallback: false,
            audio_diagnostics: diag,
        })
    }
}

impl Drop for LocalSttSupervisor {
    fn drop(&mut self) {
        self.shutdown();
    }
}

fn urlencoding_simple(input: &str) -> String {
    let mut out = String::with_capacity(input.len() + 16);
    for b in input.bytes() {
        match b {
            b'A'..=b'Z' | b'a'..=b'z' | b'0'..=b'9' | b'-' | b'_' | b'.' | b'~' => {
                out.push(b as char);
            }
            b' ' => out.push_str("%20"),
            _ => out.push_str(&format!("%{:02X}", b)),
        }
    }
    out
}
