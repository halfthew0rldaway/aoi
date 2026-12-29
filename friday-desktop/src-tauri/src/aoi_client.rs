use futures_util::StreamExt;
use reqwest::Client;
use serde::{Deserialize, Serialize};
use serde_json::{json, Value};
use std::sync::OnceLock;
use std::time::Duration;
use tauri::{AppHandle, Emitter};

static AOI_HTTP_CLIENT: OnceLock<Client> = OnceLock::new();
static AOI_STREAM_CLIENT: OnceLock<Client> = OnceLock::new();

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct AoiChatMessage {
    pub role: String,
    pub content: String,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct AoiChatAttachment {
    pub name: String,
    pub mime_type: String,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub data_base64: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub text_content: Option<String>,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct AoiStreamChunk {
    pub request_id: String,
    pub event: String,
    pub data: Value,
}

/// Shared pooled HTTP client for standard AOI JSON/media requests (45s request timeout).
fn build_client() -> Result<&'static Client, String> {
    Ok(AOI_HTTP_CLIENT.get_or_init(|| {
        Client::builder()
            .timeout(Duration::from_secs(45))
            .connect_timeout(Duration::from_secs(8))
            .tcp_keepalive(Some(Duration::from_secs(30)))
            .user_agent("FridayDesktop/0.3.0")
            .build()
            .unwrap_or_else(|_| Client::new())
    }))
}

/// Shared pooled HTTP client for long-lived SSE streams (no total request timeout; read timeouts applied per-chunk).
fn stream_client() -> &'static Client {
    AOI_STREAM_CLIENT.get_or_init(|| {
        Client::builder()
            .connect_timeout(Duration::from_secs(10))
            .tcp_keepalive(Some(Duration::from_secs(30)))
            .user_agent("FridayDesktop/0.3.0")
            .build()
            .unwrap_or_else(|_| Client::new())
    })
}

fn clean_base(base_url: &str) -> String {
    base_url.trim().trim_end_matches('/').to_string()
}

pub async fn fetch_aoi_json(
    base_url: &str,
    bearer_token: &str,
    path: &str,
) -> Result<Value, String> {
    let client = build_client()?;
    let url = format!("{}{}", clean_base(base_url), path);
    let mut req = client.get(&url);
    if !bearer_token.trim().is_empty() {
        req = req.bearer_auth(bearer_token.trim());
    }
    let resp = req.send().await.map_err(|e| e.to_string())?;
    let status = resp.status();
    let text = resp.text().await.map_err(|e| e.to_string())?;
    if !status.is_success() {
        return Err(format!("AOI HTTP {}: {}", status.as_u16(), text.chars().take(200).collect::<String>()));
    }
    serde_json::from_str::<Value>(&text).map_err(|e| e.to_string())
}

pub async fn delete_aoi_json(
    base_url: &str,
    bearer_token: &str,
    path: &str,
) -> Result<Value, String> {
    let client = build_client()?;
    let url = format!("{}{}", clean_base(base_url), path);
    let mut req = client.delete(&url);
    if !bearer_token.trim().is_empty() {
        req = req.bearer_auth(bearer_token.trim());
    }
    let resp = req.send().await.map_err(|e| e.to_string())?;
    let status = resp.status();
    let text = resp.text().await.map_err(|e| e.to_string())?;
    if !status.is_success() {
        return Err(format!("AOI HTTP {}: {}", status.as_u16(), text.chars().take(200).collect::<String>()));
    }
    serde_json::from_str::<Value>(&text).unwrap_or_else(|_| json!({ "ok": true }))
        .pipe_ok()
}

trait PipeOk: Sized {
    fn pipe_ok(self) -> Result<Self, String> {
        Ok(self)
    }
}
impl PipeOk for Value {}

pub async fn upload_aoi_bytes(
    base_url: &str,
    bearer_token: &str,
    path: &str,
    bytes: Vec<u8>,
    mime_type: &str,
) -> Result<Value, String> {
    let client = build_client()?;
    let url = format!("{}{}", clean_base(base_url), path);
    let mut req = client
        .post(&url)
        .header(
            "Content-Type",
            if mime_type.trim().is_empty() {
                "application/octet-stream"
            } else {
                mime_type.trim()
            },
        )
        .body(bytes);
    if !bearer_token.trim().is_empty() {
        req = req.bearer_auth(bearer_token.trim());
    }
    let resp = req.send().await.map_err(|e| e.to_string())?;
    let status = resp.status();
    let text = resp.text().await.map_err(|e| e.to_string())?;
    if !status.is_success() {
        return Err(format!("AOI HTTP {}: {}", status.as_u16(), text.chars().take(200).collect::<String>()));
    }
    serde_json::from_str::<Value>(&text).map_err(|e| e.to_string())
}

/// Download any Beam file from AOI VPS directly to the user's Downloads folder.
pub async fn download_aoi_file(
    base_url: &str,
    bearer_token: &str,
    item_id: &str,
    filename: &str,
) -> Result<String, String> {
    let client = build_client()?;
    let url = format!(
        "{}/api/beam/items/{}/download",
        clean_base(base_url),
        item_id.trim()
    );
    let mut req = client.get(&url);
    if !bearer_token.trim().is_empty() {
        req = req.bearer_auth(bearer_token.trim());
    }
    let resp = req.send().await.map_err(|e| e.to_string())?;
    let status = resp.status();
    if !status.is_success() {
        let text = resp.text().await.unwrap_or_default();
        return Err(format!(
            "Beam download HTTP {}: {}",
            status.as_u16(),
            text.chars().take(180).collect::<String>()
        ));
    }
    let bytes = resp.bytes().await.map_err(|e| e.to_string())?;

    let safe_name: String = filename
        .trim()
        .chars()
        .map(|c| match c {
            '<' | '>' | ':' | '"' | '/' | '\\' | '|' | '?' | '*' => '_',
            _ => c,
        })
        .collect();
    let final_name = if safe_name.is_empty() {
        format!("beam-{}", item_id)
    } else {
        safe_name
    };

    let downloads_dir = std::env::var("USERPROFILE")
        .or_else(|_| std::env::var("HOME"))
        .map(|h| std::path::PathBuf::from(h).join("Downloads"))
        .unwrap_or_else(|_| std::path::PathBuf::from("."));
    let _ = std::fs::create_dir_all(&downloads_dir);

    let mut dest = downloads_dir.join(&final_name);
    if dest.exists() {
        let stem = dest
            .file_stem()
            .map(|s| s.to_string_lossy().to_string())
            .unwrap_or_else(|| "beam".to_string());
        let ext = dest
            .extension()
            .map(|e| format!(".{}", e.to_string_lossy()))
            .unwrap_or_default();
        for idx in 1..100 {
            let candidate = downloads_dir.join(format!("{} ({}){}", stem, idx, ext));
            if !candidate.exists() {
                dest = candidate;
                break;
            }
        }
    }

    std::fs::write(&dest, &bytes).map_err(|e| e.to_string())?;
    Ok(dest.to_string_lossy().to_string())
}

pub async fn post_aoi_json(
    base_url: &str,
    bearer_token: &str,
    path: &str,
    payload: Value,
) -> Result<Value, String> {
    let client = build_client()?;
    let url = format!("{}{}", clean_base(base_url), path);
    let mut req = client.post(&url).json(&payload);
    if !bearer_token.trim().is_empty() {
        req = req.bearer_auth(bearer_token.trim());
    }
    let resp = req.send().await.map_err(|e| e.to_string())?;
    let status = resp.status();
    let text = resp.text().await.map_err(|e| e.to_string())?;
    if !status.is_success() {
        return Err(format!("AOI HTTP {}: {}", status.as_u16(), text.chars().take(200).collect::<String>()));
    }
    serde_json::from_str::<Value>(&text).map_err(|e| e.to_string())
}

/// Stream live SSE responses directly from AOI VPS `/api/chat/stream` so Friday Desktop
/// shares the exact same Hybrid Intelligence, memory, tools, and reasoning as AOI Web.
pub async fn stream_aoi_chat(
    app: AppHandle,
    base_url: String,
    bearer_token: String,
    request_id: String,
    messages: Vec<AoiChatMessage>,
    conversation_id: Option<String>,
    attachments: Option<Vec<AoiChatAttachment>>,
    client_surface: Option<String>,
    voice_mode: Option<bool>,
) -> Result<(), String> {
    let client = build_client()?;
    let url = format!("{}/api/chat/stream", clean_base(&base_url));
    let surface = client_surface
        .filter(|s| !s.trim().is_empty())
        .unwrap_or_else(|| "friday_notch".to_string());
    let device_id = std::env::var("COMPUTERNAME")
        .or_else(|_| std::env::var("HOSTNAME"))
        .unwrap_or_else(|_| "windows-desktop".to_string());
    let mut req = client.post(&url).json(&json!({
        "messages": messages,
        "thread_id": conversation_id,
        "session_id": conversation_id,
        "attachments": attachments.unwrap_or_default(),
        "client_surface": surface,
        "device_id": device_id,
        "voice_mode": voice_mode.unwrap_or(false),
        "persist_to_thread": true,
    }));
    if !bearer_token.trim().is_empty() {
        req = req.bearer_auth(bearer_token.trim());
    }

    let resp = req.send().await.map_err(|e| e.to_string())?;
    if !resp.status().is_success() {
        let code = resp.status().as_u16();
        let body = resp.text().await.unwrap_or_default();
        let err = format!("AOI VPS returned HTTP {code}: {}", body.chars().take(240).collect::<String>());
        let _ = app.emit(
            "aoi-chat-event",
            AoiStreamChunk {
                request_id,
                event: "error".to_string(),
                data: json!({ "error": err }),
            },
        );
        return Err(err);
    }

    let mut stream = resp.bytes_stream();
    let mut buffer = String::new();
    let mut current_event = "message".to_string();

    while let Some(chunk_res) = stream.next().await {
        let bytes = chunk_res.map_err(|e| e.to_string())?;
        let text = String::from_utf8_lossy(&bytes);
        buffer.push_str(&text);

        while let Some(pos) = buffer.find("\n\n") {
            let block = buffer[..pos].to_string();
            buffer = buffer[pos + 2..].to_string();

            let mut ev_name = current_event.clone();
            let mut data_lines: Vec<String> = Vec::new();
            for line in block.lines() {
                if let Some(rest) = line.strip_prefix("event:") {
                    ev_name = rest.trim().to_string();
                } else if let Some(rest) = line.strip_prefix("data:") {
                    data_lines.push(rest.trim().to_string());
                }
            }
            if data_lines.is_empty() {
                continue;
            }
            let joined = data_lines.join("\n");
            let parsed = serde_json::from_str::<Value>(&joined)
                .unwrap_or_else(|_| json!({ "text": joined }));
            let _ = app.emit(
                "aoi-chat-event",
                AoiStreamChunk {
                    request_id: request_id.clone(),
                    event: ev_name.clone(),
                    data: parsed,
                },
            );
            current_event = "message".to_string();
        }
    }

    let _ = app.emit(
        "aoi-chat-event",
        AoiStreamChunk {
            request_id,
            event: "done".to_string(),
            data: json!({ "ok": true }),
        },
    );
    Ok(())
}

/// Phase 3: Persistent authenticated SSE command listener for fast Web -> Desktop execution (zero OpenClaw RPC!).
pub async fn run_desktop_command_stream<F>(
    base_url: String,
    bearer_token: String,
    mut execute_fn: F,
) -> Result<(), String>
where
    F: FnMut(String, Value) -> Value,
{
    let client = stream_client();
    let clean = clean_base(&base_url);
    let stream_url = format!("{clean}/api/desktop/commands/stream");
    let mut req = client.get(&stream_url);
    if !bearer_token.trim().is_empty() {
        req = req.bearer_auth(bearer_token.trim());
    }
    let resp = tokio::time::timeout(Duration::from_secs(15), req.send())
        .await
        .map_err(|_| "Command stream connect timeout".to_string())?
        .map_err(|e| e.to_string())?;
    if !resp.status().is_success() {
        return Err(format!("Command stream HTTP {}", resp.status().as_u16()));
    }

    let mut stream = resp.bytes_stream();
    let mut buffer = String::new();
    let mut seen_nonces: std::collections::VecDeque<String> = std::collections::VecDeque::with_capacity(128);

    while let Some(chunk_res) = tokio::time::timeout(Duration::from_secs(45), stream.next())
        .await
        .map_err(|_| "Command stream keepalive read timeout".to_string())?
    {
        let bytes = chunk_res.map_err(|e| e.to_string())?;
        buffer.push_str(&String::from_utf8_lossy(&bytes));

        while let Some(pos) = buffer.find("\n\n") {
            let block = buffer[..pos].to_string();
            buffer = buffer[pos + 2..].to_string();

            let mut ev_name = String::new();
            let mut data_lines: Vec<String> = Vec::new();
            for line in block.lines() {
                if let Some(rest) = line.strip_prefix("event:") {
                    ev_name = rest.trim().to_string();
                } else if let Some(rest) = line.strip_prefix("data:") {
                    data_lines.push(rest.trim().to_string());
                }
            }
            if ev_name != "command" || data_lines.is_empty() {
                continue;
            }
            let Ok(cmd) = serde_json::from_str::<Value>(&data_lines.join("\n")) else {
                continue;
            };
            let cmd_id = cmd.get("cmdId").and_then(|v| v.as_str()).unwrap_or("").to_string();
            let action = cmd.get("action").and_then(|v| v.as_str()).unwrap_or("").to_string();
            let nonce = cmd.get("nonce").and_then(|v| v.as_str()).unwrap_or("").to_string();
            let expires = cmd.get("expiresAtSec").and_then(|v| v.as_u64()).unwrap_or(0);
            let params = cmd.get("params").cloned().unwrap_or_else(|| json!({}));

            if cmd_id.is_empty() || action.is_empty() {
                continue;
            }

            // Replay & expiry validation
            let now_s = std::time::SystemTime::now()
                .duration_since(std::time::UNIX_EPOCH)
                .map(|d| d.as_secs())
                .unwrap_or(0);
            let result = if expires > 0 && now_s > expires {
                json!({ "ok": false, "status": "expired", "message": "Desktop command expired before execution." })
            } else if !nonce.is_empty() && seen_nonces.iter().any(|n| n == &nonce) {
                json!({ "ok": false, "status": "replayed", "message": "Duplicate command nonce rejected." })
            } else {
                if !nonce.is_empty() {
                    seen_nonces.push_back(nonce);
                    if seen_nonces.len() > 128 {
                        seen_nonces.pop_front();
                    }
                }
                execute_fn(action, params)
            };

            let result_url = format!("{clean}/api/desktop/commands/{cmd_id}/result");
            let mut post = client.post(&result_url).json(&result);
            if !bearer_token.trim().is_empty() {
                post = post.bearer_auth(bearer_token.trim());
            }
            let _ = post.send().await;
        }
    }
    Ok(())
}

fn find_sse_delimiter(buf: &[u8]) -> Option<(usize, usize)> {
    for i in 0..buf.len() {
        if i + 1 < buf.len() && buf[i] == b'\n' && buf[i + 1] == b'\n' {
            return Some((i, 2));
        }
        if i + 3 < buf.len()
            && buf[i] == b'\r'
            && buf[i + 1] == b'\n'
            && buf[i + 2] == b'\r'
            && buf[i + 3] == b'\n'
        {
            return Some((i, 4));
        }
    }
    None
}

/// Phase B/H: Persistent authenticated SSE listener for canonical AOI reminders (`/api/reminders/stream`).
/// Bootstraps `last_seq` on cold start, uses TCP keepalive + 60s read timeout (survives OS sleep/wake),
/// raw-byte SSE framing (multi-byte UTF-8 & split `\r\n\r\n` safe), and monotonic `Last-Event-ID`.
pub async fn run_reminder_sync_stream(
    app: AppHandle,
    base_url: String,
    bearer_token: String,
    last_seq: &mut u64,
) -> Result<(), String> {
    let client = stream_client();
    let clean = clean_base(&base_url);

    // Cold-start cursor bootstrap so Desktop does not replay 250 ancient events on every app launch
    if *last_seq == 0 {
        let boot_url = format!("{clean}/api/reminders/events?since_seq=0&limit=1");
        let mut boot_req = client.get(&boot_url).timeout(Duration::from_secs(10));
        if !bearer_token.trim().is_empty() {
            boot_req = boot_req.bearer_auth(bearer_token.trim());
        }
        if let Ok(resp) = boot_req.send().await {
            if resp.status().as_u16() == 401 || resp.status().as_u16() == 403 {
                let _ = app.emit("aoi-reminder-auth-error", json!({ "status": resp.status().as_u16() }));
                return Err(format!("HTTP_401_UNAUTHORIZED: {}", resp.status().as_u16()));
            }
            if resp.status().is_success() {
                if let Ok(val) = resp.json::<Value>().await {
                    if let Some(latest) = val.get("latest_seq").and_then(|v| v.as_u64()) {
                        *last_seq = latest;
                    }
                }
            }
        }
    }

    let stream_url = format!("{clean}/api/reminders/stream?since_seq={}&client=desktop", *last_seq);
    let mut req = client.get(&stream_url).header("Accept", "text/event-stream");
    if *last_seq > 0 {
        req = req.header("Last-Event-ID", last_seq.to_string());
    }
    if !bearer_token.trim().is_empty() {
        req = req.bearer_auth(bearer_token.trim());
    }
    let resp = req.send().await.map_err(|e| e.to_string())?;
    let status_code = resp.status().as_u16();
    if status_code == 401 || status_code == 403 {
        let _ = app.emit("aoi-reminder-auth-error", json!({ "status": status_code }));
        return Err(format!("HTTP_401_UNAUTHORIZED: {status_code}"));
    }
    if !resp.status().is_success() {
        return Err(format!("Reminder stream HTTP {status_code}"));
    }

    let mut stream = resp.bytes_stream();
    let mut raw_buf: Vec<u8> = Vec::with_capacity(4096);
    const MAX_FRAME_BYTES: usize = 262_144;

    loop {
        let next_chunk = tokio::time::timeout(Duration::from_secs(60), stream.next())
            .await
            .map_err(|_| "Reminder SSE read timeout (60s; reconnecting after sleep/stall)".to_string())?;
        let Some(chunk_res) = next_chunk else {
            break;
        };
        let bytes = chunk_res.map_err(|e| e.to_string())?;
        raw_buf.extend_from_slice(&bytes);
        if raw_buf.len() > MAX_FRAME_BYTES {
            return Err("Reminder SSE frame buffer exceeded 256 KB safety cap".to_string());
        }

        while let Some((pos, delim_len)) = find_sse_delimiter(&raw_buf) {
            let block_bytes: Vec<u8> = raw_buf.drain(..pos).collect();
            raw_buf.drain(..delim_len);
            let block = String::from_utf8_lossy(&block_bytes);

            let mut ev_name = String::from("message");
            let mut ev_id: Option<u64> = None;
            let mut data_lines: Vec<String> = Vec::new();
            for line in block.lines() {
                let clean_line = line.trim_end_matches('\r');
                if let Some(rest) = clean_line.strip_prefix("id:") {
                    if let Ok(parsed) = rest.trim().parse::<u64>() {
                        ev_id = Some(parsed);
                    }
                } else if let Some(rest) = clean_line.strip_prefix("event:") {
                    ev_name = rest.trim().to_string();
                } else if let Some(rest) = clean_line.strip_prefix("data:") {
                    data_lines.push(rest.trim().to_string());
                }
            }
            if data_lines.is_empty() {
                continue;
            }
            let Ok(payload) = serde_json::from_str::<Value>(&data_lines.join("\n")) else {
                continue;
            };
            // Never jump *last_seq past events about to be replayed on sync_ready!
            if ev_name == "sync_ready" {
                let replayed = payload.get("replayed_count").and_then(|v| v.as_u64()).unwrap_or(0);
                if replayed == 0 {
                    if let Some(seq) = payload.get("latest_seq").and_then(|v| v.as_u64()) {
                        if seq > *last_seq {
                            *last_seq = seq;
                        }
                    }
                }
            } else if let Some(seq) = ev_id.or_else(|| {
                if ev_name == "heartbeat" {
                    payload.get("latest_seq").and_then(|v| v.as_u64())
                } else {
                    None
                }
            }) {
                if seq > *last_seq {
                    *last_seq = seq;
                }
            }
            if ev_name == "heartbeat" {
                continue;
            }
            let _ = app.emit(
                "aoi-reminder-event",
                json!({
                    "event": ev_name,
                    "seq": ev_id.unwrap_or(*last_seq),
                    "data": payload,
                }),
            );
        }
    }
    Ok(())
}

/// Friday 3.0: Persistent SSE listener for authoritative Conversation Coordinator sync (`/api/conversation/events`).
/// Enables bidirectional Desktop <-> Web real-time task progress, Web-initiated native PC diagnostics,
/// approval sync, playback-owner transfers, and reconnect replay via `since_seq` / `Last-Event-ID`.
pub async fn run_conversation_sync_stream(
    app: AppHandle,
    base_url: String,
    bearer_token: String,
    last_seq: &mut u64,
) -> Result<(), String> {
    let client = stream_client();
    let clean = clean_base(&base_url);
    let stream_url = format!(
        "{clean}/api/conversation/events?since_seq={}&surface=desktop_notch",
        *last_seq
    );
    let mut req = client.get(&stream_url).header("Accept", "text/event-stream");
    if *last_seq > 0 {
        req = req.header("Last-Event-ID", last_seq.to_string());
    }
    if !bearer_token.trim().is_empty() {
        req = req.bearer_auth(bearer_token.trim());
    }
    let resp = req.send().await.map_err(|e| e.to_string())?;
    let status_code = resp.status().as_u16();
    if status_code == 401 || status_code == 403 {
        return Err(format!("HTTP_401_UNAUTHORIZED: {status_code}"));
    }
    if !resp.status().is_success() {
        return Err(format!("Conversation stream HTTP {status_code}"));
    }

    let mut stream = resp.bytes_stream();
    let mut raw_buf: Vec<u8> = Vec::with_capacity(4096);
    const MAX_FRAME_BYTES: usize = 262_144;

    loop {
        let next_chunk = tokio::time::timeout(Duration::from_secs(60), stream.next())
            .await
            .map_err(|_| "Conversation SSE read timeout (60s; reconnecting)".to_string())?;
        let Some(chunk_res) = next_chunk else {
            break;
        };
        let bytes = chunk_res.map_err(|e| e.to_string())?;
        raw_buf.extend_from_slice(&bytes);
        if raw_buf.len() > MAX_FRAME_BYTES {
            return Err("Conversation SSE frame buffer exceeded 256 KB safety cap".to_string());
        }
        while let Some((pos, delim_len)) = find_sse_delimiter(&raw_buf) {
            let block_bytes: Vec<u8> = raw_buf.drain(..pos).collect();
            raw_buf.drain(..delim_len);
            let block = String::from_utf8_lossy(&block_bytes);

            let mut ev_name = String::from("message");
            let mut ev_id: Option<u64> = None;
            let mut data_lines: Vec<String> = Vec::new();
            for line in block.lines() {
                let clean_line = line.trim_end_matches('\r');
                if let Some(rest) = clean_line.strip_prefix("id:") {
                    if let Ok(parsed) = rest.trim().parse::<u64>() {
                        ev_id = Some(parsed);
                    }
                } else if let Some(rest) = clean_line.strip_prefix("event:") {
                    ev_name = rest.trim().to_string();
                } else if let Some(rest) = clean_line.strip_prefix("data:") {
                    data_lines.push(rest.trim().to_string());
                }
            }
            if data_lines.is_empty() {
                continue;
            }
            let Ok(payload) = serde_json::from_str::<Value>(&data_lines.join("\n")) else {
                continue;
            };
            if ev_name == "conversation.snapshot" {
                if let Some(seq) = payload.get("latest_seq").and_then(|v| v.as_u64()) {
                    if seq > *last_seq {
                        *last_seq = seq;
                    }
                }
            } else if let Some(seq) = ev_id.or_else(|| payload.get("seq").and_then(|v| v.as_u64())) {
                if seq > *last_seq {
                    *last_seq = seq;
                }
            }
            let _ = app.emit(
                "aoi-conversation-event",
                json!({
                    "event": ev_name,
                    "seq": ev_id.unwrap_or(*last_seq),
                    "data": payload,
                }),
            );
        }
    }
    Ok(())
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct AoiTtsStreamChunk {
    pub stream_id: String,
    pub request_id: String,
    pub pcm_b64: String,
    pub sample_rate: u32,
    pub done: bool,
    pub cancelled: bool,
    pub error: Option<String>,
    pub voice_id: String,
    pub provider: String,
    pub model: String,
    pub ttfa_ms: Option<u64>,
    pub http_status: Option<u16>,
}

/// Propagate real-time TTS cancellation & measured playback duration directly to AOI Bridge `/api/voice/cancel`.
pub async fn cancel_aoi_tts_remote(
    base_url: &str,
    bearer_token: &str,
    request_id: &str,
    response_id: &str,
    client_id: &str,
    reason: &str,
    played_audio_duration_ms: Option<u64>,
) {
    if base_url.trim().is_empty() {
        return;
    }
    let Ok(client) = build_client() else {
        return;
    };
    let url = format!("{}/api/voice/cancel", clean_base(base_url));
    let mut payload = json!({
        "request_id": request_id,
        "response_id": response_id,
        "client_id": client_id,
        "reason": if reason.is_empty() { "user_stopped" } else { reason },
    });
    if let Some(ms) = played_audio_duration_ms {
        payload["played_audio_duration_ms"] = json!(ms);
    }
    let mut req = client.post(&url).json(&payload).timeout(Duration::from_secs(3));
    if !bearer_token.trim().is_empty() {
        req = req.bearer_auth(bearer_token.trim());
    }
    let _ = req.send().await;
}

/// Synthesize speech via centralized AOI Bridge `/api/voice/tts` (strictly Gemini Aoede · en-GB).
pub async fn fetch_aoi_tts(
    base_url: &str,
    bearer_token: &str,
    text: &str,
    _lang: &str,
    _voice_id: Option<&str>,
    rate: f32,
    response_id: Option<&str>,
    client_id: Option<&str>,
    conversation_id: Option<&str>,
) -> Result<String, String> {
    use base64::{engine::general_purpose::STANDARD as B64, Engine as _};

    let client = build_client()?;
    let url = format!("{}/api/voice/tts", clean_base(base_url));
    let mut req = client.post(&url).json(&json!({
        "text": text,
        "lang": "en-GB",
        "voice_id": "gemini:Aoede",
        "rate": rate.clamp(0.75, 1.5),
        "response_id": response_id.unwrap_or(""),
        "conversation_id": conversation_id.unwrap_or(""),
        "client_id": client_id.unwrap_or("desktop-notch"),
        "surface": "desktop_notch",
        "priority": "interactive",
    }));
    if !bearer_token.trim().is_empty() {
        req = req.bearer_auth(bearer_token.trim());
    }
    let resp = req.send().await.map_err(|e| format!("Gemini Aoede voice unreachable: {e}"))?;
    let status = resp.status();
    if !status.is_success() {
        let body = resp.text().await.unwrap_or_default();
        if let Ok(parsed) = serde_json::from_str::<Value>(&body) {
            if let Some(msg) = parsed.get("message").and_then(|v| v.as_str()) {
                return Err(msg.to_string());
            }
        }
        return Err(format!(
            "Gemini Aoede TTS HTTP {}: {}",
            status.as_u16(),
            body.chars().take(180).collect::<String>()
        ));
    }
    let mime = resp
        .headers()
        .get("content-type")
        .and_then(|v| v.to_str().ok())
        .unwrap_or("audio/wav")
        .split(';')
        .next()
        .unwrap_or("audio/wav")
        .to_string();
    let bytes = resp.bytes().await.map_err(|e| e.to_string())?;
    if bytes.is_empty() {
        return Err("Empty Gemini Aoede TTS audio returned".to_string());
    }
    Ok(format!("data:{mime};base64,{}", B64.encode(bytes)))
}

/// Stream low-latency 24 kHz 16-bit mono PCM chunks from AOI Bridge `/api/voice/tts/stream`
/// (strictly Gemini Aoede · en-GB). Aborts immediately when `cancel_gen` advances (barge-in).
pub async fn stream_aoi_tts_pcm(
    app: AppHandle,
    base_url: String,
    bearer_token: String,
    stream_id: String,
    text: String,
    rate: f32,
    response_id: String,
    client_id: String,
    conversation_id: String,
    cancel_gen: std::sync::Arc<std::sync::atomic::AtomicU64>,
    my_gen: u64,
) -> Result<(), String> {
    use base64::{engine::general_purpose::STANDARD as B64, Engine as _};
    use std::sync::atomic::Ordering;

    let emit_chunk = |chunk: AoiTtsStreamChunk| {
        let _ = app.emit("friday-tts-stream-chunk", chunk);
    };

    let client = build_client()?;
    let url = format!("{}/api/voice/tts/stream", clean_base(&base_url));
    let mut req = client.post(&url).json(&json!({
        "text": text,
        "lang": "",
        "voice_id": "",
        "rate": rate.clamp(0.75, 1.5),
        "response_id": response_id,
        "conversation_id": conversation_id,
        "client_id": client_id,
        "surface": "desktop_notch",
        "priority": "interactive",
    }));
    if !bearer_token.trim().is_empty() {
        req = req.bearer_auth(bearer_token.trim());
    }

    let t0 = std::time::Instant::now();
    let resp = match req.send().await {
        Ok(r) => r,
        Err(e) => {
            emit_chunk(AoiTtsStreamChunk {
                stream_id,
                request_id: String::new(),
                pcm_b64: String::new(),
                sample_rate: 24000,
                done: true,
                cancelled: false,
                error: Some(format!("Friday voice service unreachable: {e}")),
                voice_id: "deepgram:jess".to_string(),
                provider: "deepgram".to_string(),
                model: String::new(),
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
        cancel_aoi_tts_remote(
            &base_url,
            &bearer_token,
            &request_id,
            &response_id,
            &client_id,
            "cancelled_before_audio",
            Some(0),
        )
        .await;
        emit_chunk(AoiTtsStreamChunk {
            stream_id,
            request_id,
            pcm_b64: String::new(),
            sample_rate: 24000,
            done: true,
            cancelled: true,
            error: None,
            voice_id: "gemini:Aoede".to_string(),
            provider: "gemini".to_string(),
            model: String::new(),
            ttfa_ms: None,
            http_status: None,
        });
        return Ok(());
    }

    let status = resp.status();
    if !status.is_success() {
        let code = status.as_u16();
        let body = resp.text().await.unwrap_or_default();
        let msg = serde_json::from_str::<Value>(&body)
            .ok()
            .and_then(|v| v.get("message").and_then(|m| m.as_str()).map(|s| s.to_string()))
            .unwrap_or_else(|| format!("Friday voice service unavailable (HTTP {code})"));
        emit_chunk(AoiTtsStreamChunk {
            stream_id,
            request_id,
            pcm_b64: String::new(),
            sample_rate: 24000,
            done: true,
            cancelled: false,
            error: Some(msg),
            voice_id: "deepgram:jess".to_string(),
            provider: "deepgram".to_string(),
            model: String::new(),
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
            emit_chunk(AoiTtsStreamChunk {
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
                emit_chunk(AoiTtsStreamChunk {
                    stream_id: stream_id.clone(),
                    request_id: request_id.clone(),
                    pcm_b64: B64.encode(&bytes),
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
                emit_chunk(AoiTtsStreamChunk {
                    stream_id,
                    request_id,
                    pcm_b64: String::new(),
                    sample_rate,
                    done: true,
                    cancelled: false,
                    error: Some(format!("Gemini Aoede audio stream interrupted: {e}")),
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

    emit_chunk(AoiTtsStreamChunk {
        stream_id,
        request_id,
        pcm_b64: String::new(),
        sample_rate,
        done: true,
        cancelled: cancel_gen.load(Ordering::SeqCst) != my_gen,
        error: None,
        voice_id,
        provider,
        model,
        ttfa_ms: None,
        http_status: None,
    });
    Ok(())
}

/// Transcribe recorded audio clip via existing AOI Bridge `/api/voice/stt` (supports ID, EN & code-switching).
pub async fn post_aoi_stt(
    base_url: &str,
    bearer_token: &str,
    audio_bytes: Vec<u8>,
    lang: &str,
    hotwords: &str,
) -> Result<(String, String, f32, String), String> {
    let client = build_client()?;
    let eff_lang = if lang.trim().is_empty() { "auto" } else { lang.trim() };
    let mut url = format!("{}/api/voice/stt?lang={eff_lang}", clean_base(base_url));
    if !hotwords.trim().is_empty() {
        let mut enc = String::new();
        for b in hotwords.trim().bytes() {
            match b {
                b'A'..=b'Z' | b'a'..=b'z' | b'0'..=b'9' | b'-' | b'_' | b'.' | b',' => enc.push(b as char),
                b' ' => enc.push_str("%20"),
                _ => enc.push_str(&format!("%{:02X}", b)),
            }
        }
        url.push_str("&hotwords=");
        url.push_str(&enc);
    }
    let mut req = client
        .post(&url)
        .header("Content-Type", "audio/wav")
        .body(audio_bytes);
    if !bearer_token.trim().is_empty() {
        req = req.bearer_auth(bearer_token.trim());
    }
    let resp = req.send().await.map_err(|e| e.to_string())?;
    let status = resp.status();
    let text = resp.text().await.map_err(|e| e.to_string())?;
    if !status.is_success() {
        return Err(format!(
            "AOI STT HTTP {}: {}",
            status.as_u16(),
            text.chars().take(180).collect::<String>()
        ));
    }
    let parsed: Value = serde_json::from_str(&text).map_err(|e| e.to_string())?;
    let transcript = parsed
        .get("text")
        .and_then(|v| v.as_str())
        .unwrap_or("")
        .trim()
        .to_string();
    let det_lang = parsed
        .get("lang")
        .and_then(|v| v.as_str())
        .unwrap_or(eff_lang)
        .to_string();
    let conf = parsed
        .get("confidence")
        .and_then(|v| v.as_f64())
        .unwrap_or(if transcript.is_empty() { 0.0 } else { 0.85 }) as f32;
    let engine = parsed
        .get("engine")
        .and_then(|v| v.as_str())
        .unwrap_or("aoi_cloud")
        .to_string();
    Ok((transcript, det_lang, conf, engine))
}
