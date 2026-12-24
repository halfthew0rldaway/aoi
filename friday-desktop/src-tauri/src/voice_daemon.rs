//! Loopback proxy & SSE bridge to the optional local MiniSkydive Voice & Acoustic Wake Daemon
//! (`127.0.0.1:18792`).
//!
//! Security:
//! - Strictly loopback URL (`127.0.0.1:18792`).
//! - Bearer token loaded from `FRIDAY_VOICE_LOCAL_TOKEN` or `.runtime/voice_token` and kept
//!   strictly inside Rust — never exposed to the frontend bundle.
//! - Zero background connection attempts until the frontend explicitly starts the listener.

use base64::Engine as _;
use futures_util::StreamExt;
use serde::{Deserialize, Serialize};
use std::path::PathBuf;
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::Arc;
use std::time::Duration;
use tauri::{AppHandle, Emitter};

const VOICE_DAEMON_BASE: &str = "http://127.0.0.1:18792";

#[derive(Debug, Clone, Serialize, Deserialize, Default)]
#[serde(rename_all = "camelCase")]
pub struct VoiceDaemonHealth {
    pub reachable: bool,
    pub state: String,
    pub mic_open: bool,
    pub kws_ready: bool,
    pub asr_ready: bool,
    pub tts_primary: String,
    pub wake_enabled: bool,
    pub mic_enabled: bool,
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

pub struct VoiceDaemonBridge {
    client: reqwest::Client,
    sse_running: Arc<AtomicBool>,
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
            sse_running: Arc::new(AtomicBool::new(false)),
        }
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
        match self.client.get(&url).timeout(Duration::from_millis(800)).send().await {
            Ok(resp) if resp.status().is_success() => {
                if let Ok(v) = resp.json::<serde_json::Value>().await {
                    return VoiceDaemonHealth {
                        reachable: true,
                        state: v.get("state").and_then(|x| x.as_str()).unwrap_or("idle").to_string(),
                        mic_open: v.get("mic_open").and_then(|x| x.as_bool()).unwrap_or(false),
                        kws_ready: v.get("kws_ready").and_then(|x| x.as_bool()).unwrap_or(false),
                        asr_ready: v.get("asr_ready").and_then(|x| x.as_bool()).unwrap_or(false),
                        tts_primary: v.get("tts_primary").and_then(|x| x.as_str()).unwrap_or("none").to_string(),
                        wake_enabled: v.get("wake_enabled").and_then(|x| x.as_bool()).unwrap_or(false),
                        mic_enabled: v.get("mic_enabled").and_then(|x| x.as_bool()).unwrap_or(false),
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
            | "/control/speaking"
            | "/control/emergency-stop" => path,
            _ => return Err("Unsupported voice daemon path".to_string()),
        };
        let tok = Self::load_token().ok_or_else(|| "Voice daemon token unavailable".to_string())?;
        let resp = self
            .client
            .post(format!("{VOICE_DAEMON_BASE}{safe_path}"))
            .bearer_auth(tok)
            .json(&body)
            .timeout(Duration::from_secs(4))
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

    pub fn start_event_stream(&self, app: AppHandle) {
        if self
            .sse_running
            .compare_exchange(false, true, Ordering::SeqCst, Ordering::SeqCst)
            .is_err()
        {
            return;
        }
        let running = self.sse_running.clone();
        let client = reqwest::Client::builder()
            .connect_timeout(Duration::from_millis(800))
            .build()
            .unwrap_or_else(|_| reqwest::Client::new());

        tauri::async_runtime::spawn(async move {
            let mut backoff_ms: u64 = 800;
            while running.load(Ordering::SeqCst) {
                let Some(tok) = Self::load_token() else {
                    let _ = app.emit(
                        "voice-daemon-event",
                        serde_json::json!({ "type": "daemon_unavailable", "reason": "missing_token" }),
                    );
                    tokio::time::sleep(Duration::from_millis(backoff_ms)).await;
                    backoff_ms = (backoff_ms * 2).min(8000);
                    continue;
                };
                match client
                    .get(format!("{VOICE_DAEMON_BASE}/events"))
                    .bearer_auth(tok)
                    .send()
                    .await
                {
                    Ok(resp) if resp.status().is_success() => {
                        backoff_ms = 800;
                        let mut stream = resp.bytes_stream();
                        let mut buf = String::new();
                        while running.load(Ordering::SeqCst) {
                            match stream.next().await {
                                Some(Ok(chunk)) => {
                                    buf.push_str(&String::from_utf8_lossy(&chunk));
                                    while let Some(pos) = buf.find("\n\n") {
                                        let frame = buf[..pos].to_string();
                                        buf.drain(..pos + 2);
                                        for line in frame.lines() {
                                            if let Some(json_str) = line.strip_prefix("data:") {
                                                if let Ok(val) = serde_json::from_str::<serde_json::Value>(json_str.trim()) {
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
                        let _ = app.emit(
                            "voice-daemon-event",
                            serde_json::json!({ "type": "daemon_unavailable", "reason": "unreachable" }),
                        );
                    }
                }
                if !running.load(Ordering::SeqCst) {
                    break;
                }
                tokio::time::sleep(Duration::from_millis(backoff_ms)).await;
                backoff_ms = (backoff_ms * 2).min(8000);
            }
        });
    }

    pub fn stop_event_stream(&self) {
        self.sse_running.store(false, Ordering::SeqCst);
    }
}

impl Drop for VoiceDaemonBridge {
    fn drop(&mut self) {
        self.stop_event_stream();
    }
}
