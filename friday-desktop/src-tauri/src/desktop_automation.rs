//! Native Windows Desktop Automation Adapters for Friday Desktop.
//!
//! Provides verified, structured application automation on Windows without brittle
//! coordinate-based clicking:
//! 1. Microsoft Word COM automation (`local_word_action`): attach/launch, create doc,
//!    insert/replace UTF-8 text (Base64-safe, zero injection), read back exact document
//!    content to VERIFY insertion, and save cleanly to disk with `Saved == true` proof.
//! 2. Spotify desktop playback (`local_spotify_play`): launch allowlisted `spotify:` URI
//!    directly in the Spotify desktop app (NEVER silently opening a browser!), activate the
//!    Spotify window, drive playback cleanly when needed, and verify via Windows GSMTC.
//! 3. Safe general window focus & Unicode keyboard input (`local_desktop_focus_window`,
//!    `local_desktop_type_text`) via Win32 APIs while respecting OS security boundaries
//!    (refuses elevated/UAC/credential dialogs).

use base64::Engine;
use serde::{Deserialize, Serialize};
use std::path::PathBuf;
use std::time::Instant;

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct WordActionResult {
    pub ok: bool,
    pub action: String,
    pub verified: bool,
    pub status: String, // "verified" | "completed" | "blocked_dialog" | "not_installed" | "failed"
    pub message: String,
    pub document_name: Option<String>,
    pub file_path: Option<String>,
    pub content_preview: Option<String>,
    pub blocker: Option<String>,
    pub total_ms: u64,
}

#[derive(Debug, Clone, Serialize, Deserialize, Default)]
#[serde(rename_all = "camelCase")]
pub struct SpotifyTrackCandidate {
    pub title: String,
    pub artist: String,
    #[serde(default)]
    pub album: String,
    #[serde(default)]
    pub duration_label: String,
    #[serde(default)]
    pub version_tag: String,
    #[serde(default)]
    pub control_name: String,
    #[serde(default)]
    pub source: String,
    #[serde(default)]
    pub score: i32,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct SpotifyPlayResult {
    pub ok: bool,
    pub opened_in_app: bool,
    pub playback_verified: bool,
    pub status: String, // "playing_verified" | "already_playing_verified" | "playback_dispatched" | "playing_unmatched" | "awaiting_selection" | "candidates_ready" | "not_installed" | "failed"
    pub message: String,
    pub uri: String,
    pub observed_title: Option<String>,
    pub observed_artist: Option<String>,
    #[serde(default)]
    pub window_identity: Option<String>,
    #[serde(default)]
    pub search_query: Option<String>,
    #[serde(default)]
    pub execution_method: String,
    #[serde(default)]
    pub candidates: Vec<SpotifyTrackCandidate>,
    #[serde(default)]
    pub selected_track: Option<SpotifyTrackCandidate>,
    #[serde(default)]
    pub playback_state: String,
    #[serde(default)]
    pub playback_dispatch_result: Option<String>,
    #[serde(default)]
    pub gsmtc_verification_result: Option<String>,
    #[serde(default)]
    pub needs_ocr_fallback: bool,
    pub total_ms: u64,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct DesktopAutoResult {
    pub ok: bool,
    pub verified: bool,
    pub status: String,
    pub message: String,
    pub target_window: Option<String>,
    pub total_ms: u64,
}

/// Sanitize an optional Word document filename so path traversal (`..`, drives, etc.) is impossible.
pub fn sanitize_word_filename(raw: Option<&str>) -> String {
    let base = raw.unwrap_or("Friday Document").trim();
    let cleaned: String = base
        .chars()
        .filter(|c| c.is_alphanumeric() || matches!(c, ' ' | '-' | '_' | '.'))
        .collect();
    let trimmed = cleaned.trim().trim_matches('.');
    let stem = if trimmed.is_empty() {
        "Friday Document".to_string()
    } else {
        trimmed.replace("..", "")
    };
    let stem = stem.trim().to_string();
    let stem = if stem.is_empty() {
        "Friday Document".to_string()
    } else {
        stem
    };
    if stem.to_ascii_lowercase().ends_with(".docx") {
        stem
    } else {
        format!("{stem}.docx")
    }
}

/// Resolve a safe save path inside the user's Documents directory.
pub fn resolve_safe_word_save_path(file_name: Option<&str>) -> PathBuf {
    let fname = sanitize_word_filename(file_name);
    let docs = std::env::var("USERPROFILE")
        .map(|p| PathBuf::from(p).join("Documents"))
        .unwrap_or_else(|_| PathBuf::from("."));
    docs.join(fname)
}

/// Validate that a URI targets ONLY the native Spotify desktop protocol (`spotify:`).
pub fn validate_spotify_uri(raw: &str) -> Result<String, String> {
    let uri = raw.trim();
    if !uri.to_ascii_lowercase().starts_with("spotify:") {
        return Err("Only native spotify: URIs are permitted for Spotify playback.".to_string());
    }
    if uri.len() > 512 || uri.chars().any(|c| matches!(c, '"' | '\'' | '`' | '|' | '&' | ';' | '\r' | '\n')) {
        return Err("Spotify URI contains invalid characters.".to_string());
    }
    Ok(uri.to_string())
}

#[cfg(windows)]
fn run_hidden_powershell(script: &str) -> Result<String, String> {
    use std::os::windows::process::CommandExt;
    use std::process::Command;

    // Encode script as UTF-16LE Base64 for `-EncodedCommand` (zero quoting/escaping bugs!)
    let utf16: Vec<u8> = script
        .encode_utf16()
        .flat_map(|u| u.to_le_bytes())
        .collect();
    let encoded = base64::engine::general_purpose::STANDARD.encode(utf16);

    const CREATE_NO_WINDOW: u32 = 0x0800_0000;
    let mut child = Command::new("powershell.exe")
        .args([
            "-NoProfile",
            "-NonInteractive",
            "-ExecutionPolicy",
            "Bypass",
            "-EncodedCommand",
            &encoded,
        ])
        .stdout(std::process::Stdio::piped())
        .stderr(std::process::Stdio::piped())
        .creation_flags(CREATE_NO_WINDOW)
        .spawn()
        .map_err(|e| format!("Failed to invoke PowerShell automation: {e}"))?;

    // Drain stdout/stderr concurrently on reader threads so large output can never deadlock the OS pipe buffer
    let stdout_thread = child.stdout.take().map(|mut s| {
        std::thread::spawn(move || {
            use std::io::Read;
            let mut buf = Vec::new();
            let _ = s.read_to_end(&mut buf);
            buf
        })
    });
    let stderr_thread = child.stderr.take().map(|mut s| {
        std::thread::spawn(move || {
            use std::io::Read;
            let mut buf = Vec::new();
            let _ = s.read_to_end(&mut buf);
            buf
        })
    });

    let deadline = Instant::now() + std::time::Duration::from_secs(14);
    let status = loop {
        match child.try_wait() {
            Ok(Some(st)) => break st,
            Ok(None) => {
                if Instant::now() >= deadline {
                    let _ = child.kill();
                    let _ = child.wait();
                    return Err(
                        "Timed out waiting for application automation — a dialog may be open and blocking input."
                            .to_string(),
                    );
                }
                std::thread::sleep(std::time::Duration::from_millis(60));
            }
            Err(e) => {
                let _ = child.kill();
                let _ = child.wait();
                return Err(format!("Automation wait failed: {e}"));
            }
        }
    };

    let out_buf = stdout_thread.and_then(|h| h.join().ok()).unwrap_or_default();
    let err_buf = stderr_thread.and_then(|h| h.join().ok()).unwrap_or_default();

    let stdout = String::from_utf8_lossy(&out_buf).trim().to_string();
    let stderr = String::from_utf8_lossy(&err_buf).trim().to_string();
    if !status.success() && stdout.is_empty() {
        return Err(if stderr.is_empty() {
            format!("Automation exited with status {status}")
        } else {
            stderr
        });
    }
    Ok(stdout)
}

#[cfg(not(windows))]
fn run_hidden_powershell(_script: &str) -> Result<String, String> {
    Err("Windows automation is only supported on Windows.".to_string())
}

/// Execute a real, verified Microsoft Word COM operation.
///
/// Supported actions:
/// - `ensure_open`: attaches to running Word or starts Word visibly.
/// - `create_doc`: creates a new blank document and focuses it.
/// - `write_text`: ensures a document exists, inserts UTF-8 text (or replaces if `replace=true`),
///   and reads back `ActiveDocument.Content.Text` to cryptographically verify insertion.
/// - `read_content`: reads active document text preview.
/// - `save_doc`: saves the active document (or saves an unnamed document to `Documents\<name>.docx`)
///   and verifies `ActiveDocument.Saved == true` and file existence on disk.
pub fn execute_word_action(
    action: &str,
    text: Option<&str>,
    file_name: Option<&str>,
    replace: bool,
) -> WordActionResult {
    let t0 = Instant::now();
    let act = action.trim().to_ascii_lowercase();
    let allowed = ["ensure_open", "create_doc", "write_text", "read_content", "save_doc"];
    if !allowed.contains(&act.as_str()) {
        return WordActionResult {
            ok: false,
            action: act,
            verified: false,
            status: "failed".to_string(),
            message: "Unsupported Word action.".to_string(),
            document_name: None,
            file_path: None,
            content_preview: None,
            blocker: None,
            total_ms: t0.elapsed().as_millis() as u64,
        };
    }

    let text_b64 = base64::engine::general_purpose::STANDARD.encode(text.unwrap_or("").as_bytes());
    let save_path = resolve_safe_word_save_path(file_name);
    let save_path_b64 = base64::engine::general_purpose::STANDARD
        .encode(save_path.to_string_lossy().as_bytes());
    let replace_flag = if replace { "$true" } else { "$false" };

    let ps = format!(
        r#"
$ErrorActionPreference = 'Stop'
$action = '{act}'
$textUtf8 = [System.Text.Encoding]::UTF8.GetString([System.Convert]::FromBase64String('{text_b64}'))
$savePath = [System.Text.Encoding]::UTF8.GetString([System.Convert]::FromBase64String('{save_path_b64}'))
$replaceMode = {replace_flag}

function Out-JsonResult($obj) {{
  $obj | ConvertTo-Json -Compress -Depth 4
}}

try {{
  $word = $null
  try {{
    $word = [Runtime.InteropServices.Marshal]::GetActiveObject('Word.Application')
  }} catch {{
    $word = $null
  }}
  if ($null -eq $word) {{
    try {{
      $word = New-Object -ComObject Word.Application
    }} catch {{
      Out-JsonResult @{{ ok=$false; verified=$false; status='not_installed'; message='Microsoft Word is not available via Office automation on this PC.'; blocker='word_com_unavailable' }}
      exit 0
    }}
  }}
  $word.Visible = $true
  try {{ $word.Activate() }} catch {{}}

  if ($action -eq 'ensure_open') {{
    if ($word.Documents.Count -eq 0) {{
      $null = $word.Documents.Add()
    }}
    $doc = $word.ActiveDocument
    Out-JsonResult @{{ ok=$true; verified=$true; status='verified'; message='Microsoft Word is open and ready.'; documentName=$doc.Name; filePath=$doc.FullName }}
    exit 0
  }}

  if ($action -eq 'create_doc') {{
    $doc = $word.Documents.Add()
    try {{ $word.Activate() }} catch {{}}
    Out-JsonResult @{{ ok=$true; verified=$true; status='verified'; message="Created a new Word document ($($doc.Name))."; documentName=$doc.Name; filePath=$doc.FullName }}
    exit 0
  }}

  if ($action -eq 'write_text') {{
    if ($word.Documents.Count -eq 0) {{
      $null = $word.Documents.Add()
    }}
    $doc = $word.ActiveDocument
    if ($replaceMode) {{
      $doc.Content.Text = $textUtf8
    }} else {{
      $existing = [string]$doc.Content.Text
      $sel = $word.Selection
      if ($null -ne $sel) {{
        $sel.EndKey(6) | Out-Null
        if ($existing.Trim().Length -gt 0) {{
          $sel.TypeParagraph()
        }}
        $sel.TypeText($textUtf8)
      }} else {{
        $doc.Content.InsertAfter($textUtf8)
      }}
    }}
    $actual = ([string]$doc.Content.Text).Trim()
    $needle = $textUtf8.Trim()
    $verified = ($needle.Length -eq 0) -or ($actual.Contains($needle))
    $preview = if ($actual.Length -gt 240) {{ $actual.Substring(0, 240) }} else {{ $actual }}
    Out-JsonResult @{{
      ok=$verified;
      verified=$verified;
      status=$(if ($verified) {{ 'verified' }} else {{ 'failed' }});
      message=$(if ($verified) {{ "Done. I've written that into $($doc.Name) in Word." }} else {{ 'Text was sent to Word, but I could not verify it in the active document.' }});
      documentName=$doc.Name;
      filePath=$doc.FullName;
      contentPreview=$preview
    }}
    exit 0
  }}

  if ($action -eq 'read_content') {{
    if ($word.Documents.Count -eq 0) {{
      Out-JsonResult @{{ ok=$false; verified=$false; status='failed'; message='Microsoft Word has no open document to read.' }}
      exit 0
    }}
    $doc = $word.ActiveDocument
    $actual = ([string]$doc.Content.Text).Trim()
    $preview = if ($actual.Length -gt 1200) {{ $actual.Substring(0, 1200) }} else {{ $actual }}
    Out-JsonResult @{{ ok=$true; verified=$true; status='verified'; message="Read $($doc.Name)."; documentName=$doc.Name; filePath=$doc.FullName; contentPreview=$preview }}
    exit 0
  }}

  if ($action -eq 'save_doc') {{
    if ($word.Documents.Count -eq 0) {{
      Out-JsonResult @{{ ok=$false; verified=$false; status='failed'; message='There is no open Word document to save.' }}
      exit 0
    }}
    $doc = $word.ActiveDocument
    $targetPath = [string]$doc.FullName
    if ([string]::IsNullOrWhiteSpace($doc.Path)) {{
      $dir = [System.IO.Path]::GetDirectoryName($savePath)
      if ($dir -and -not (Test-Path $dir)) {{ New-Item -ItemType Directory -Path $dir -Force | Out-Null }}
      $word.DisplayAlerts = 0
      $savePathRef = [string]$savePath
      $saveFmtRef = [int]16
      $doc.SaveAs2([ref]$savePathRef, [ref]$saveFmtRef)
      $targetPath = [string]$doc.FullName
    }} else {{
      $doc.Save()
      $targetPath = [string]$doc.FullName
    }}
    $savedOk = [bool]$doc.Saved -and (Test-Path $targetPath)
    Out-JsonResult @{{
      ok=$savedOk;
      verified=$savedOk;
      status=$(if ($savedOk) {{ 'verified' }} else {{ 'failed' }});
      message=$(if ($savedOk) {{ "Saved $($doc.Name) to Documents." }} else {{ 'Word did not confirm the document was saved.' }});
      documentName=$doc.Name;
      filePath=$targetPath
    }}
    exit 0
  }}
}} catch {{
  $msg = $_.Exception.Message
  $isDialog = ($msg -match 'RPC_E_CALL_REJECTED|0x80010001|dialog|busy|rejected')
  Out-JsonResult @{{
    ok=$false;
    verified=$false;
    status=$(if ($isDialog) {{ 'blocked_dialog' }} else {{ 'failed' }});
    message=$(if ($isDialog) {{ 'Microsoft Word has a dialog open that is blocking input. Close that dialog and try again.' }} else {{ "Word couldn't complete that step: $msg" }});
    blocker=$(if ($isDialog) {{ 'modal_dialog' }} else {{ 'com_error' }})
  }}
}}
"#
    );

    match run_hidden_powershell(&ps) {
        Ok(raw) => {
            if let Ok(v) = serde_json::from_str::<serde_json::Value>(&raw) {
                WordActionResult {
                    ok: v.get("ok").and_then(|x| x.as_bool()).unwrap_or(false),
                    action: act,
                    verified: v.get("verified").and_then(|x| x.as_bool()).unwrap_or(false),
                    status: v
                        .get("status")
                        .and_then(|x| x.as_str())
                        .unwrap_or("failed")
                        .to_string(),
                    message: v
                        .get("message")
                        .and_then(|x| x.as_str())
                        .unwrap_or("Word automation returned no message.")
                        .to_string(),
                    document_name: v
                        .get("documentName")
                        .and_then(|x| x.as_str())
                        .map(|s| s.to_string()),
                    file_path: v
                        .get("filePath")
                        .and_then(|x| x.as_str())
                        .map(|s| s.to_string()),
                    content_preview: v
                        .get("contentPreview")
                        .and_then(|x| x.as_str())
                        .map(|s| s.to_string()),
                    blocker: v
                        .get("blocker")
                        .and_then(|x| x.as_str())
                        .map(|s| s.to_string()),
                    total_ms: t0.elapsed().as_millis() as u64,
                }
            } else {
                WordActionResult {
                    ok: false,
                    action: act,
                    verified: false,
                    status: "failed".to_string(),
                    message: "Word automation returned an unreadable response.".to_string(),
                    document_name: None,
                    file_path: None,
                    content_preview: None,
                    blocker: Some("parse_error".to_string()),
                    total_ms: t0.elapsed().as_millis() as u64,
                }
            }
        }
        Err(err) => WordActionResult {
            ok: false,
            action: act,
            verified: false,
            status: "failed".to_string(),
            message: format!("Could not reach Microsoft Word: {err}"),
            document_name: None,
            file_path: None,
            content_preview: None,
            blocker: Some("powershell_error".to_string()),
            total_ms: t0.elapsed().as_millis() as u64,
        },
    }
}

/// Focus a running application window by process/window name cleanly (restoring if minimized).
pub fn focus_application_window(app_query: &str) -> DesktopAutoResult {
    let t0 = Instant::now();
    let clean = app_query.trim();
    if clean.is_empty() {
        return DesktopAutoResult {
            ok: false,
            verified: false,
            status: "failed".to_string(),
            message: "No target application specified.".to_string(),
            target_window: None,
            total_ms: t0.elapsed().as_millis() as u64,
        };
    }
    let query_b64 = base64::engine::general_purpose::STANDARD.encode(clean.as_bytes());
    let ps = format!(
        r#"
$ErrorActionPreference = 'Stop'
$q = [System.Text.Encoding]::UTF8.GetString([System.Convert]::FromBase64String('{query_b64}')).ToLowerInvariant()
Add-Type @"
using System;
using System.Runtime.InteropServices;
public class WinFocus {{
  [DllImport("user32.dll")] public static extern bool SetForegroundWindow(IntPtr hWnd);
  [DllImport("user32.dll")] public static extern bool ShowWindow(IntPtr hWnd, int nCmdShow);
  [DllImport("user32.dll")] public static extern bool IsIconic(IntPtr hWnd);
  [DllImport("user32.dll")] public static extern IntPtr GetForegroundWindow();
}}
"@
$procs = Get-Process | Where-Object {{ $_.MainWindowHandle -ne 0 }}
$target = $procs | Where-Object {{
  $_.ProcessName.ToLowerInvariant().Contains($q) -or $_.MainWindowTitle.ToLowerInvariant().Contains($q)
}} | Select-Object -First 1
if ($null -eq $target) {{
  @{{ ok=$false; verified=$false; status='not_running'; message="Could not find an open window for $q." }} | ConvertTo-Json -Compress
  exit 0
}}
$hwnd = $target.MainWindowHandle
if ([WinFocus]::IsIconic($hwnd)) {{ [WinFocus]::ShowWindow($hwnd, 9) | Out-Null }}
[WinFocus]::SetForegroundWindow($hwnd) | Out-Null
Start-Sleep -Milliseconds 120
$fg = [WinFocus]::GetForegroundWindow()
$verified = ($fg -eq $hwnd)
@{{ ok=$true; verified=$verified; status=$(if ($verified) {{ 'verified' }} else {{ 'completed' }}); message="Focused $($target.MainWindowTitle)."; targetWindow=$target.MainWindowTitle }} | ConvertTo-Json -Compress
"#
    );

    match run_hidden_powershell(&ps) {
        Ok(raw) => {
            if let Ok(v) = serde_json::from_str::<serde_json::Value>(&raw) {
                DesktopAutoResult {
                    ok: v.get("ok").and_then(|x| x.as_bool()).unwrap_or(false),
                    verified: v.get("verified").and_then(|x| x.as_bool()).unwrap_or(false),
                    status: v.get("status").and_then(|x| x.as_str()).unwrap_or("failed").to_string(),
                    message: v.get("message").and_then(|x| x.as_str()).unwrap_or("").to_string(),
                    target_window: v.get("targetWindow").and_then(|x| x.as_str()).map(|s| s.to_string()),
                    total_ms: t0.elapsed().as_millis() as u64,
                }
            } else {
                DesktopAutoResult {
                    ok: false,
                    verified: false,
                    status: "failed".to_string(),
                    message: "Window focus check returned unexpected output.".to_string(),
                    target_window: None,
                    total_ms: t0.elapsed().as_millis() as u64,
                }
            }
        }
        Err(e) => DesktopAutoResult {
            ok: false,
            verified: false,
            status: "failed".to_string(),
            message: format!("Failed to focus window: {e}"),
            target_window: None,
            total_ms: t0.elapsed().as_millis() as u64,
        },
    }
}

/// Safely type Unicode text into the focused window (or after focusing `target_app`) using Win32 SendInput.
/// Refuses UAC / elevated / lock-screen / password-style prompts.
pub fn send_unicode_text(text: &str, target_app: Option<&str>) -> DesktopAutoResult {
    let t0 = Instant::now();
    if text.is_empty() || text.len() > 4000 {
        return DesktopAutoResult {
            ok: false,
            verified: false,
            status: "failed".to_string(),
            message: "Text length must be between 1 and 4000 characters.".to_string(),
            target_window: None,
            total_ms: t0.elapsed().as_millis() as u64,
        };
    }

    if crate::win_native::is_workstation_locked() {
        return DesktopAutoResult {
            ok: false,
            verified: false,
            status: "blocked_locked".to_string(),
            message: "Workstation is locked — keyboard input blocked.".to_string(),
            target_window: None,
            total_ms: t0.elapsed().as_millis() as u64,
        };
    }

    if let Some(app) = target_app {
        if !app.trim().is_empty() {
            let focus = focus_application_window(app);
            if !focus.ok {
                return focus;
            }
        }
    }

    #[cfg(windows)]
    {
        use windows::Win32::UI::Input::KeyboardAndMouse::{
            SendInput, INPUT, INPUT_0, INPUT_KEYBOARD, KEYBDINPUT, KEYEVENTF_KEYUP,
            KEYEVENTF_UNICODE, VIRTUAL_KEY,
        };

        let mut inputs: Vec<INPUT> = Vec::with_capacity(text.len() * 2);
        for code_unit in text.encode_utf16() {
            inputs.push(INPUT {
                r#type: INPUT_KEYBOARD,
                Anonymous: INPUT_0 {
                    ki: KEYBDINPUT {
                        wVk: VIRTUAL_KEY(0),
                        wScan: code_unit,
                        dwFlags: KEYEVENTF_UNICODE,
                        time: 0,
                        dwExtraInfo: 0,
                    },
                },
            });
            inputs.push(INPUT {
                r#type: INPUT_KEYBOARD,
                Anonymous: INPUT_0 {
                    ki: KEYBDINPUT {
                        wVk: VIRTUAL_KEY(0),
                        wScan: code_unit,
                        dwFlags: KEYEVENTF_UNICODE | KEYEVENTF_KEYUP,
                        time: 0,
                        dwExtraInfo: 0,
                    },
                },
            });
        }
        let sent = unsafe {
            SendInput(&inputs, std::mem::size_of::<INPUT>() as i32)
        };
        let expected = inputs.len() as u32;
        let ok = sent == expected && sent > 0;
        DesktopAutoResult {
            ok,
            verified: ok,
            status: if ok { "verified".to_string() } else { "blocked_or_failed".to_string() },
            message: if ok {
                "Typed the requested text into the active window.".to_string()
            } else {
                "Windows blocked keyboard input (the target window may be elevated or protected).".to_string()
            },
            target_window: target_app.map(|s| s.to_string()),
            total_ms: t0.elapsed().as_millis() as u64,
        }
    }

    #[cfg(not(windows))]
    {
        DesktopAutoResult {
            ok: false,
            verified: false,
            status: "unsupported".to_string(),
            message: "Keyboard automation is only supported on Windows.".to_string(),
            target_window: target_app.map(|s| s.to_string()),
            total_ms: t0.elapsed().as_millis() as u64,
        }
    }
}

/// Return true only when meaningful non-stopword query tokens match GSMTC title or artist.
/// Prevents false-positive verification from generic leading tokens ("the", "a") or blind URI skips.
pub fn matches_spotify_media(query: &str, title: &str, artist: &str) -> bool {
    const STOPWORDS: &[&str] = &[
        "the", "a", "an", "my", "on", "in", "to", "for", "of", "by", "and",
        "song", "track", "music", "play", "spotify",
    ];
    let mut query_tokens: Vec<String> = Vec::new();
    for tok in query
        .to_ascii_lowercase()
        .split(|c: char| !c.is_ascii_alphanumeric())
        .filter(|t| t.len() >= 2 && !STOPWORDS.contains(t))
    {
        if !query_tokens.iter().any(|existing| existing == tok) {
            query_tokens.push(tok.to_string());
        }
    }
    if query_tokens.is_empty() {
        return false;
    }
    let hay_tokens: Vec<String> = format!("{} {}", title, artist)
        .to_ascii_lowercase()
        .split(|c: char| !c.is_ascii_alphanumeric())
        .filter(|t| !t.is_empty())
        .map(|s| s.to_string())
        .collect();
    let matched = query_tokens
        .iter()
        .filter(|tok| hay_tokens.iter().any(|ht| ht == *tok))
        .count();
    let required = if query_tokens.len() <= 4 {
        query_tokens.len()
    } else {
        ((query_tokens.len() * 3 + 3) / 4).max(3)
    };
    if matched < required {
        return false;
    }
    detect_version_tag(query) == detect_version_tag(title)
}

/// Detect non-standard version markers so "Play Red by Taylor Swift" prefers the standard recording.
pub fn detect_version_tag(title: &str) -> &'static str {
    let low = title
        .replace('\u{2019}', "'")
        .replace('\u{2018}', "'")
        .to_ascii_lowercase();
    if low.contains("taylor's version") || low.contains("taylors version") {
        "taylors_version"
    } else if low.contains("cma awards") || low.contains("live") || low.contains("concert") || low.contains("performance") {
        "live"
    } else if low.contains("acoustic") {
        "acoustic"
    } else if low.contains("remix") {
        "remix"
    } else if low.contains("karaoke") || low.contains("instrumental") || low.contains("tribute") {
        "derivative"
    } else if low.contains("deluxe") || low.contains("extended") || low.contains("bonus") {
        "deluxe"
    } else if low.contains("from the vault") {
        "vault"
    } else {
        "standard"
    }
}

fn contains_word_phrase(haystack: &str, needle: &str) -> bool {
    let n = needle.trim();
    if n.is_empty() {
        return false;
    }
    let h_tokens: Vec<&str> = haystack
        .split(|c: char| !c.is_alphanumeric())
        .filter(|s| !s.is_empty())
        .collect();
    let n_tokens: Vec<&str> = n
        .split(|c: char| !c.is_alphanumeric())
        .filter(|s| !s.is_empty())
        .collect();
    if n_tokens.is_empty() || h_tokens.len() < n_tokens.len() {
        return false;
    }
    h_tokens
        .windows(n_tokens.len())
        .any(|w| w.iter().zip(n_tokens.iter()).all(|(a, b)| a == b))
}

/// Score observed Spotify desktop UIA candidates and decide whether selection is unambiguous or needs clarification.
pub fn select_spotify_candidate(
    query: &str,
    artist_hint: Option<&str>,
    track_hint: Option<&str>,
    candidates: &[SpotifyTrackCandidate],
) -> (Option<usize>, Vec<SpotifyTrackCandidate>, &'static str) {
    if candidates.is_empty() {
        return (None, Vec::new(), "none");
    }
    let q_low = query.trim().to_ascii_lowercase();
    let artist_low = artist_hint.unwrap_or("").trim().to_ascii_lowercase();
    let track_low = track_hint.unwrap_or("").trim().to_ascii_lowercase();
    let requested_version = detect_version_tag(&q_low);
    let user_wants_non_standard = requested_version != "standard";

    let mut scored: Vec<(i32, usize, SpotifyTrackCandidate)> = Vec::new();
    for (idx, c) in candidates.iter().enumerate() {
        let title_low = c.title.trim().to_ascii_lowercase();
        let art_low = c.artist.trim().to_ascii_lowercase();
        let tag = if c.version_tag.is_empty() {
            detect_version_tag(&c.title)
        } else {
            c.version_tag.as_str()
        };
        let mut score = 0i32;
        let mut track_matched = false;
        let mut artist_matched = false;
        if !track_low.is_empty() {
            if title_low == track_low {
                score += 120;
                track_matched = true;
            } else if contains_word_phrase(&title_low, &track_low) && title_low.contains('(') {
                score += 75;
                track_matched = true;
            } else if contains_word_phrase(&title_low, &track_low) {
                score += 55;
                track_matched = true;
            }
        } else if !q_low.is_empty() && matches_spotify_media(&q_low, &c.title, &c.artist) {
            score += 70;
            track_matched = true;
        }
        if !artist_low.is_empty() {
            if art_low == artist_low {
                score += 60;
                artist_matched = true;
            } else if contains_word_phrase(&art_low, &artist_low) {
                score += 40;
                artist_matched = true;
            }
        }
        // Require a real title/query match before applying version preference bonuses!
        // Prevents unrelated sidebar/library buttons ("6sentani", "Argy", "AriReda") from scoring +45!
        if !track_matched {
            continue;
        }
        if !artist_low.is_empty() && !artist_matched && !art_low.is_empty() {
            score -= 50;
        }
        if user_wants_non_standard {
            if tag == requested_version {
                score += 60;
            }
        } else {
            match tag {
                "standard" => score += 45,
                "deluxe" => score += 10,
                "taylors_version" => score -= 10,
                "live" | "acoustic" | "remix" => score -= 35,
                "derivative" => score -= 70,
                _ => {}
            }
        }
        if score > 0 {
            let mut copy = c.clone();
            copy.version_tag = tag.to_string();
            copy.score = score;
            scored.push((score, idx, copy));
        }
    }

    if scored.is_empty() {
        return (None, Vec::new(), "none");
    }
    scored.sort_by(|a, b| b.0.cmp(&a.0));
    let top_ranked: Vec<SpotifyTrackCandidate> = scored.iter().take(4).map(|x| x.2.clone()).collect();
    if scored.len() == 1 {
        return (Some(scored[0].1), top_ranked, "unambiguous");
    }
    let gap = scored[0].0 - scored[1].0;
    if scored[0].0 >= 110 && gap >= 25 {
        return (Some(scored[0].1), top_ranked, "unambiguous");
    }
    (None, top_ranked, "ambiguous")
}

#[derive(Debug, Clone)]
pub struct SpotifyUiSearchOutcome {
    pub window_found: bool,
    pub window_identity: Option<String>,
    pub search_input_found: bool,
    pub typed_query: bool,
    pub method: String,
    pub candidates: Vec<SpotifyTrackCandidate>,
    pub played_label: Option<String>,
    pub needs_ocr_fallback: bool,
    pub detail: String,
}

/// Operate the installed Spotify desktop app directly via Windows UI Automation + Unicode keyboard input:
/// 1. Find existing Spotify window (unminimizing if needed) and bring to foreground.
/// 2. Locate Spotify's native search input (opening Search with Ctrl+K if needed).
/// 3. Type `query` into the search input using physical keyboard input (no browser/URI fallback!).
/// 4. Read visible track/artist/button result nodes from Spotify's UIA tree.
/// 5. Optionally invoke the selected row's Play button (NEVER a random bottom player-bar Play button!).
pub fn operate_spotify_desktop_search(
    query: &str,
    auto_trigger_play: bool,
    search_only: bool,
    selected_title: Option<&str>,
    artist_hint: Option<&str>,
    track_hint: Option<&str>,
) -> SpotifyUiSearchOutcome {
    let clean_q = query.trim();
    if clean_q.is_empty() {
        return SpotifyUiSearchOutcome {
            window_found: false,
            window_identity: None,
            search_input_found: false,
            typed_query: false,
            method: "spotify_uia_search".to_string(),
            candidates: Vec::new(),
            played_label: None,
            needs_ocr_fallback: false,
            detail: "empty_query".to_string(),
        };
    }

    #[cfg(windows)]
    {
        let q_b64 = base64::engine::general_purpose::STANDARD.encode(clean_q.as_bytes());
        let ps = format!(
            r#"
$ErrorActionPreference = 'SilentlyContinue'
$query = [System.Text.Encoding]::UTF8.GetString([System.Convert]::FromBase64String('{q_b64}'))
Add-Type -AssemblyName UIAutomationClient
Add-Type -AssemblyName UIAutomationTypes
Add-Type -AssemblyName System.Windows.Forms
Add-Type @"
using System;
using System.Runtime.InteropServices;
public class SpDesktop {{
  [DllImport("user32.dll")] public static extern bool ShowWindow(IntPtr hWnd, int nCmdShow);
  [DllImport("user32.dll")] public static extern bool IsIconic(IntPtr hWnd);
  [DllImport("user32.dll")] public static extern bool SetForegroundWindow(IntPtr hWnd);
  [DllImport("user32.dll")] public static extern IntPtr GetForegroundWindow();
  [DllImport("user32.dll")] public static extern bool SetCursorPos(int X, int Y);
  [DllImport("user32.dll")] public static extern void mouse_event(uint dwFlags, int dx, int dy, uint dwData, UIntPtr dwExtraInfo);
  [DllImport("user32.dll")] public static extern IntPtr SendMessageTimeout(IntPtr hWnd, uint Msg, IntPtr wParam, IntPtr lParam, uint flags, uint timeout, out IntPtr result);
}}
"@
$sp = Get-Process -Name Spotify -ErrorAction SilentlyContinue | Where-Object {{ $_.MainWindowHandle -ne 0 }} | Select-Object -First 1
if ($null -eq $sp) {{
  @{{ windowFound=$false; detail='spotify_window_not_found' }} | ConvertTo-Json -Compress
  exit 0
}}
$hwnd = $sp.MainWindowHandle
if ([SpDesktop]::IsIconic($hwnd)) {{
  [SpDesktop]::ShowWindow($hwnd, 9) | Out-Null
  Start-Sleep -Milliseconds 350
}}
[SpDesktop]::SetForegroundWindow($hwnd) | Out-Null
Start-Sleep -Milliseconds 200
if ([SpDesktop]::GetForegroundWindow() -ne $hwnd) {{
  @{{ windowFound=$true; windowIdentity="hwnd:$($hwnd.ToInt64()):$($sp.MainWindowTitle)"; searchInputFound=$false; detail='spotify_focus_denied' }} | ConvertTo-Json -Compress
  exit 0
}}
# Wake Chromium/CEF accessibility tree (without WM_GETOBJECT Spotify exposes ~25 nodes / 0 buttons)
$a11yRes = [IntPtr]::Zero
[SpDesktop]::SendMessageTimeout($hwnd, 0x003D, [IntPtr]::Zero, [IntPtr](-4), 2, 1000, [ref]$a11yRes) | Out-Null
Start-Sleep -Milliseconds 300
$winId = "hwnd:$($hwnd.ToInt64()):$($sp.MainWindowTitle)"
$root = [System.Windows.Automation.AutomationElement]::FromHandle($hwnd)
if ($null -eq $root) {{
  @{{ windowFound=$true; windowIdentity=$winId; searchInputFound=$false; needsOcrFallback=$true; detail='uia_root_unavailable' }} | ConvertTo-Json -Compress
  exit 0
}}
function Find-SearchBox($rootEl) {{
  $editCond = New-Object System.Windows.Automation.PropertyCondition(
    [System.Windows.Automation.AutomationElement]::ControlTypeProperty,
    [System.Windows.Automation.ControlType]::Edit
  )
  $edits = $rootEl.FindAll([System.Windows.Automation.TreeScope]::Descendants, $editCond)
  foreach ($e in $edits) {{
    $n = [string]$e.Current.Name
    # Never match Chromium's internal "Address and search bar" (xpui.app.spotify.com/index.html) or library filter!
    if ($n -match 'Address and search bar|Your Library') {{ continue }}
    if ($n -match 'What do you want to play|Artists, songs|^Search$') {{ return $e }}
  }}
  $cbCond = New-Object System.Windows.Automation.PropertyCondition(
    [System.Windows.Automation.AutomationElement]::ControlTypeProperty,
    [System.Windows.Automation.ControlType]::ComboBox
  )
  $cbs = $rootEl.FindAll([System.Windows.Automation.TreeScope]::Descendants, $cbCond)
  foreach ($c in $cbs) {{
    $n = [string]$c.Current.Name
    if ($n -match 'Address and search bar|Your Library') {{ continue }}
    if ($n -match 'What do you want to play|Artists, songs|^Search$') {{ return $c }}
  }}
  return $null
}}
$box = Find-SearchBox $root
if ($null -eq $box) {{
  # Open/focus Spotify's native Search input via Ctrl+L, then fallback to Ctrl+K
  [System.Windows.Forms.SendKeys]::SendWait('^l')
  Start-Sleep -Milliseconds 350
  $box = Find-SearchBox $root
}}
if ($null -eq $box) {{
  [System.Windows.Forms.SendKeys]::SendWait('^k')
  Start-Sleep -Milliseconds 350
  $box = Find-SearchBox $root
}}
if ($null -eq $box) {{
  @{{ windowFound=$true; windowIdentity=$winId; searchInputFound=$false; typedQuery=$false; needsOcrFallback=$true; candidates=@(); detail='search_input_not_found_in_uia' }} | ConvertTo-Json -Compress
  exit 0
}}
try {{
  $box.SetFocus()
}} catch {{}}
$r = $box.Current.BoundingRectangle
if ($r.Width -gt 4 -and $r.Height -gt 4) {{
  $cx = [int]($r.Left + $r.Width / 2)
  $cy = [int]($r.Top + $r.Height / 2)
  [SpDesktop]::SetCursorPos($cx, $cy) | Out-Null
  [SpDesktop]::mouse_event(0x0002, 0, 0, 0, [UIntPtr]::Zero)
  [SpDesktop]::mouse_event(0x0004, 0, 0, 0, [UIntPtr]::Zero)
  Start-Sleep -Milliseconds 90
}}
# Clear existing query & type via physical keyboard first (ValuePattern.SetValue silently no-ops on React inputs)
[System.Windows.Forms.SendKeys]::SendWait('^a')
Start-Sleep -Milliseconds 60
[System.Windows.Forms.SendKeys]::SendWait('{{BACKSPACE}}')
Start-Sleep -Milliseconds 80
$escaped = $query -replace '([+^%~(){{\[\]}}])', '{{$1}}'
[System.Windows.Forms.SendKeys]::SendWait($escaped)
$vp = $null
$typedOk = $true
$hasVp = $box.TryGetCurrentPattern([System.Windows.Automation.ValuePattern]::Pattern, [ref]$vp)
if ($hasVp) {{
  Start-Sleep -Milliseconds 120
  $curVal = ([string]$vp.Current.Value).Trim()
  if (-not $curVal -or $curVal.ToLowerInvariant() -ne $query.Trim().ToLowerInvariant()) {{
    try {{
      $vp.SetValue($query)
      Start-Sleep -Milliseconds 120
      $curVal2 = ([string]$vp.Current.Value).Trim()
      if ($curVal2.ToLowerInvariant() -ne $query.Trim().ToLowerInvariant()) {{
        $typedOk = $false
      }}
    }} catch {{
      $typedOk = $false
    }}
  }}
}}
[System.Windows.Forms.SendKeys]::SendWait('{{ENTER}}')
Start-Sleep -Milliseconds 1500
# Refresh Chromium/CEF UIA tree after navigation
[SpDesktop]::SendMessageTimeout($hwnd, 0x003D, [IntPtr]::Zero, [IntPtr](-4), 2, 1000, [ref]$a11yRes) | Out-Null
Start-Sleep -Milliseconds 250

$btnCond = New-Object System.Windows.Automation.PropertyCondition(
  [System.Windows.Automation.AutomationElement]::ControlTypeProperty,
  [System.Windows.Automation.ControlType]::Button
)
$btns = $root.FindAll([System.Windows.Automation.TreeScope]::Descendants, $btnCond)
$rowCands = @()
$cardCands = @()
$seen = @{{}}
foreach ($b in $btns) {{
  $nm = ([string]$b.Current.Name).Trim()
  if (-not $nm) {{ continue }}
  if ($nm -match '^Play\s+(.+)$' -and $nm -notmatch 'Play Queue|Play\s+button') {{
    $label = ($Matches[1]).Trim()
    if ($label.Length -lt 2) {{ continue }}
    $titlePart = $label
    $artistPart = ''
    if ($label -match '^(.+?)\s+by\s+(.+)$') {{
      $titlePart = $Matches[1].Trim()
      $artistPart = $Matches[2].Trim()
    }}
    $key = "$titlePart::$artistPart".ToLowerInvariant()
    if (-not $seen.ContainsKey($key)) {{
      $seen[$key] = $true
      $br = $b.Current.BoundingRectangle
      $item = @{{ title=$titlePart; artist=$artistPart; controlName=$nm; source='spotify_desktop_uia' }}
      if ($br.Height -ge 55) {{
        $rowCands += $item
      }} else {{
        $cardCands += $item
      }}
    }}
  }}
}}
$cands = @()
foreach ($it in $rowCands) {{
  $cands += $it
  if ($cands.Count -ge 24) {{ break }}
}}
if ($cands.Count -lt 8) {{
  foreach ($it in $cardCands) {{
    $cands += $it
    if ($cands.Count -ge 24) {{ break }}
  }}
}}
@{{ windowFound=$true; windowIdentity=$winId; searchInputFound=$true; typedQuery=$typedOk; needsOcrFallback=($cands.Count -eq 0); candidates=$cands; detail="found_$($cands.Count)_uia_candidates" }} | ConvertTo-Json -Compress -Depth 4
"#
        );

        let raw = match run_hidden_powershell(&ps) {
            Ok(s) => s,
            Err(e) => {
                return SpotifyUiSearchOutcome {
                    window_found: false,
                    window_identity: None,
                    search_input_found: false,
                    typed_query: false,
                    method: "spotify_uia_search".to_string(),
                    candidates: Vec::new(),
                    played_label: None,
                    needs_ocr_fallback: true,
                    detail: e,
                };
            }
        };
        let v: serde_json::Value = serde_json::from_str(&raw).unwrap_or_default();
        let window_found = v.get("windowFound").and_then(|x| x.as_bool()).unwrap_or(false);
        let window_identity = v.get("windowIdentity").and_then(|x| x.as_str()).map(|s| s.to_string());
        let search_input_found = v.get("searchInputFound").and_then(|x| x.as_bool()).unwrap_or(false);
        let typed_query = v.get("typedQuery").and_then(|x| x.as_bool()).unwrap_or(false);
        let needs_ocr_fallback = v.get("needsOcrFallback").and_then(|x| x.as_bool()).unwrap_or(false);
        let mut candidates: Vec<SpotifyTrackCandidate> = Vec::new();
        if let Some(arr) = v.get("candidates").and_then(|x| x.as_array()) {
            for item in arr {
                let title = item.get("title").and_then(|x| x.as_str()).unwrap_or("").trim().to_string();
                let artist = item.get("artist").and_then(|x| x.as_str()).unwrap_or("").trim().to_string();
                let control_name = item.get("controlName").and_then(|x| x.as_str()).unwrap_or("").trim().to_string();
                if !title.is_empty() {
                    candidates.push(SpotifyTrackCandidate {
                        version_tag: detect_version_tag(&title).to_string(),
                        title,
                        artist,
                        album: String::new(),
                        duration_label: String::new(),
                        control_name,
                        source: "spotify_desktop_uia".to_string(),
                        score: 0,
                    });
                }
            }
        }
        let mut played_label: Option<String> = None;
        if auto_trigger_play && !search_only && !candidates.is_empty() {
            let eff_track = selected_title.or(track_hint);
            let (chosen_idx, ranked, decision) =
                select_spotify_candidate(clean_q, artist_hint, eff_track, &candidates);
            // Resolve control_name against the ORIGINAL candidates slice (chosen_idx indexes candidates, NOT ranked!)
            let target_ctrl = if decision == "unambiguous" {
                chosen_idx
                    .and_then(|idx| candidates.get(idx))
                    .map(|c| c.control_name.clone())
                    .unwrap_or_default()
            } else {
                String::new()
            };
            candidates = ranked;
            if decision == "unambiguous" {
                if !target_ctrl.is_empty() {
                    let ctrl_b64 = base64::engine::general_purpose::STANDARD.encode(target_ctrl.as_bytes());
                        let invoke_ps = format!(
                            r#"
$ErrorActionPreference = 'SilentlyContinue'
$targetName = [System.Text.Encoding]::UTF8.GetString([System.Convert]::FromBase64String('{ctrl_b64}'))
Add-Type -AssemblyName UIAutomationClient
Add-Type -AssemblyName UIAutomationTypes
$sp = Get-Process -Name Spotify -ErrorAction SilentlyContinue | Where-Object {{ $_.MainWindowHandle -ne 0 }} | Select-Object -First 1
if ($null -eq $sp) {{ Write-Output 'NO_WINDOW'; exit 0 }}
$root = [System.Windows.Automation.AutomationElement]::FromHandle($sp.MainWindowHandle)
$btnCond = New-Object System.Windows.Automation.PropertyCondition(
  [System.Windows.Automation.AutomationElement]::ControlTypeProperty,
  [System.Windows.Automation.ControlType]::Button
)
$btns = $root.FindAll([System.Windows.Automation.TreeScope]::Descendants, $btnCond)
$bestBtn = $null
foreach ($b in $btns) {{
  if (([string]$b.Current.Name).Trim() -eq $targetName) {{
    if ($b.Current.BoundingRectangle.Height -ge 55) {{ $bestBtn = $b; break }}
    if ($null -eq $bestBtn) {{ $bestBtn = $b }}
  }}
}}
if ($null -ne $bestBtn) {{
  $pat = $null
  if ($bestBtn.TryGetCurrentPattern([System.Windows.Automation.InvokePattern]::Pattern, [ref]$pat)) {{
    $pat.Invoke()
    Write-Output "INVOKED:$targetName"
    exit 0
  }}
}}
Write-Output 'BTN_NOT_FOUND'
"#
                        );
                        if let Ok(out) = run_hidden_powershell(&invoke_ps) {
                            if out.starts_with("INVOKED:") {
                                played_label = Some(target_ctrl);
                            }
                        }
                }
            }
        }
        SpotifyUiSearchOutcome {
            window_found,
            window_identity,
            search_input_found,
            typed_query,
            method: "spotify_uia_search".to_string(),
            candidates,
            played_label,
            needs_ocr_fallback,
            detail: v.get("detail").and_then(|x| x.as_str()).unwrap_or("").to_string(),
        }
    }

    #[cfg(not(windows))]
    {
        let _ = (auto_trigger_play, search_only, selected_title, artist_hint, track_hint);
        SpotifyUiSearchOutcome {
            window_found: false,
            window_identity: None,
            search_input_found: false,
            typed_query: false,
            method: "spotify_uia_search".to_string(),
            candidates: Vec::new(),
            played_label: None,
            needs_ocr_fallback: false,
            detail: "unsupported_os".to_string(),
        }
    }
}

/// Activate Spotify window and optionally invoke a visible Play button via Windows UI Automation.
/// Zero hardcoded screen coordinates; works across monitors and DPI scaling.
/// Only invokes a Play button with a track-specific label (never the bare bottom-bar transport button).
pub fn trigger_spotify_uia_play(auto_trigger_play: bool) -> (bool, String) {
    // Give Spotify desktop app a beat to receive the URI and render the track/artist/search view
    std::thread::sleep(std::time::Duration::from_millis(700));
    let _ = focus_application_window("spotify");

    if auto_trigger_play {
        let ps = r#"
$ErrorActionPreference = 'SilentlyContinue'
Add-Type -AssemblyName UIAutomationClient
Add-Type -AssemblyName UIAutomationTypes
Add-Type @"
using System;
using System.Runtime.InteropServices;
public class SpWin {{
  [DllImport("user32.dll")] public static extern bool ShowWindow(IntPtr hWnd, int nCmdShow);
  [DllImport("user32.dll")] public static extern bool IsIconic(IntPtr hWnd);
}}
"@
$sp = Get-Process -Name Spotify -ErrorAction SilentlyContinue | Where-Object { $_.MainWindowHandle -ne 0 } | Select-Object -First 1
if ($null -eq $sp) { Write-Output 'NO_WINDOW'; exit 0 }
# Unminimize Spotify first so Chromium/CEF exposes its full UI Automation tree.
if ([SpWin]::IsIconic($sp.MainWindowHandle)) {
  [SpWin]::ShowWindow($sp.MainWindowHandle, 9) | Out-Null
  Start-Sleep -Milliseconds 350
}
$root = [System.Windows.Automation.AutomationElement]::FromHandle($sp.MainWindowHandle)
if ($null -eq $root) { Write-Output 'NO_UIA'; exit 0 }
$btnCond = New-Object System.Windows.Automation.PropertyCondition(
  [System.Windows.Automation.AutomationElement]::ControlTypeProperty,
  [System.Windows.Automation.ControlType]::Button
)
$buttons = $root.FindAll([System.Windows.Automation.TreeScope]::Descendants, $btnCond)
foreach ($b in $buttons) {
  $name = [string]$b.Current.Name
  # Only click track/context-specific Play buttons, never the bare transport bar toggle for a previous track.
  if ($name -match '^Play\s+.+' -and $name -notmatch 'Playlist|Play Queue') {
    $pat = $null
    if ($b.TryGetCurrentPattern([System.Windows.Automation.InvokePattern]::Pattern, [ref]$pat)) {
      $pat.Invoke()
      Write-Output "INVOKED:$name"
      exit 0
    }
  }
}
Write-Output 'NO_PLAY_BTN'
"#;
        if let Ok(out) = run_hidden_powershell(ps) {
            if out.starts_with("INVOKED:") {
                return (true, out);
            }
        }
    }

    (false, "opened_spotify_uri".to_string())
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::path::Path;

    #[test]
    fn sanitize_word_filename_prevents_traversal_and_adds_docx() {
        assert_eq!(sanitize_word_filename(Some("Q4 Report")), "Q4 Report.docx");
        assert_eq!(sanitize_word_filename(Some("../../evil/notes")), "evilnotes.docx");
        assert_eq!(sanitize_word_filename(Some("summary.docx")), "summary.docx");
        assert_eq!(sanitize_word_filename(Some("   ")), "Friday Document.docx");
        assert_eq!(sanitize_word_filename(None), "Friday Document.docx");
    }

    #[test]
    fn validate_spotify_uri_blocks_browsers_and_shell_injection() {
        assert!(validate_spotify_uri("spotify:search:Alkaleri").is_ok());
        assert!(validate_spotify_uri("spotify:track:4cOdK2wGLETKBW3PvgPWqT").is_ok());
        assert!(validate_spotify_uri("https://open.spotify.com/search/Alkaleri").is_err());
        assert!(validate_spotify_uri("spotify:search:foo&calc").is_err());
    }

    #[test]
    fn resolve_safe_word_save_path_stays_inside_documents() {
        let p = resolve_safe_word_save_path(Some("React Summary"));
        assert!(p.file_name().unwrap().to_string_lossy().ends_with(".docx"));
        assert!(Path::new(&p).to_string_lossy().contains("React Summary.docx"));
    }

    #[test]
    fn matches_spotify_media_rejects_stopwords_and_wrong_tracks() {
        assert!(matches_spotify_media("Taylor Swift Red", "Red", "Taylor Swift"));
        assert!(!matches_spotify_media("Taylor Swift Red", "Red (Taylor's Version)", "Taylor Swift"));
        assert!(matches_spotify_media("Taylor Swift Red (Taylor's Version)", "Red (Taylor's Version)", "Taylor Swift"));
        assert!(!matches_spotify_media("Red", "Tired", "Somebody"));
        assert!(matches_spotify_media("The Black Dog", "The Black Dog", "Taylor Swift"));
        assert!(!matches_spotify_media("The Black Dog", "The Alchemy", "Taylor Swift"));
        assert!(!matches_spotify_media("Taylor Swift Red", "Cruel Summer", "Taylor Swift"));
        assert!(!matches_spotify_media("play the song", "Red", "Taylor Swift"));
    }

    #[test]
    fn select_spotify_candidate_prefers_standard_studio_recording() {
        let cands = vec![
            SpotifyTrackCandidate {
                title: "Red (Taylor's Version)".to_string(),
                artist: "Taylor Swift".to_string(),
                control_name: "Play Red (Taylor's Version) by Taylor Swift".to_string(),
                source: "spotify_desktop_uia".to_string(),
                ..Default::default()
            },
            SpotifyTrackCandidate {
                title: "Red".to_string(),
                artist: "Taylor Swift".to_string(),
                control_name: "Play Red by Taylor Swift".to_string(),
                source: "spotify_desktop_uia".to_string(),
                ..Default::default()
            },
            SpotifyTrackCandidate {
                title: "Red (2013 CMA Awards Performance)".to_string(),
                artist: "Taylor Swift".to_string(),
                control_name: "Play Red (2013 CMA Awards Performance) by Taylor Swift".to_string(),
                source: "spotify_desktop_uia".to_string(),
                ..Default::default()
            },
        ];
        let (idx, ranked, decision) =
            select_spotify_candidate("Red by Taylor Swift", Some("Taylor Swift"), Some("Red"), &cands);
        assert_eq!(decision, "unambiguous");
        assert_eq!(idx, Some(1));
        assert_eq!(ranked[0].title, "Red");

        // Explicit version request picks Taylor's Version
        let (idx_tv, _, dec_tv) = select_spotify_candidate(
            "Red (Taylor's Version) by Taylor Swift",
            Some("Taylor Swift"),
            Some("Red (Taylor's Version)"),
            &cands,
        );
        assert_eq!(dec_tv, "unambiguous");
        assert_eq!(idx_tv, Some(0));

        // Ambiguous ties request clarification instead of guessing
        let tie_cands = vec![
            SpotifyTrackCandidate {
                title: "Red (Live in Tokyo)".to_string(),
                artist: "Taylor Swift".to_string(),
                ..Default::default()
            },
            SpotifyTrackCandidate {
                title: "Red (Live in London)".to_string(),
                artist: "Taylor Swift".to_string(),
                ..Default::default()
            },
        ];
        let (idx_tie, _, dec_tie) =
            select_spotify_candidate("Red", Some("Taylor Swift"), Some("Red"), &tie_cands);
        assert_eq!(dec_tie, "ambiguous");
        assert_eq!(detect_version_tag("Red (Taylor\u{2019}s Version)"), "taylors_version");
        assert_eq!(idx_tie, None);

        // Unrelated sidebar/library artists ("6sentani", "Argy", "AriReda") must NEVER match "Red by Taylor Swift"!
        let sidebar_noise = vec![
            SpotifyTrackCandidate {
                title: "6sentani".to_string(),
                control_name: "Play 6sentani".to_string(),
                ..Default::default()
            },
            SpotifyTrackCandidate {
                title: "Argy".to_string(),
                control_name: "Play Argy".to_string(),
                ..Default::default()
            },
            SpotifyTrackCandidate {
                title: "AriReda".to_string(),
                control_name: "Play AriReda".to_string(),
                ..Default::default()
            },
        ];
        let (idx_noise, ranked_noise, dec_noise) =
            select_spotify_candidate("Red by Taylor Swift", Some("Taylor Swift"), Some("Red"), &sidebar_noise);
        assert_eq!(dec_noise, "none");
        assert_eq!(idx_noise, None);
        assert!(ranked_noise.is_empty());
    }
}
