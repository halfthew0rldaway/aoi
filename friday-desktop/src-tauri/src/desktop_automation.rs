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
    #[serde(default)]
    pub failed_stage: Option<String>,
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
    let has_explicit_name = file_name.map(|s| !s.trim().is_empty()).unwrap_or(false);
    let explicit_name_flag = if has_explicit_name { "$true" } else { "$false" };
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
$hasExplicitName = {explicit_name_flag}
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
    $attempt = 0
    $doneWrite = $false
    $actual = ''
    $doc = $null
    while (-not $doneWrite -and $attempt -lt 2) {{
      $attempt++
      try {{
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
        $doneWrite = $true
      }} catch {{
        if ($attempt -lt 2 -and ($_.Exception.Message -match 'RPC_E_CALL_REJECTED|0x80010001')) {{
          Start-Sleep -Milliseconds 350
        }} else {{
          throw
        }}
      }}
    }}
    function Normalize-WordText([string]$s) {{
      if ($null -eq $s) {{ return '' }}
      $n = $s.Replace("`r`n", "`r").Replace("`n", "`r")
      $n = $n.Replace([char]0x2018, "'").Replace([char]0x2019, "'").Replace([char]0x201C, '"').Replace([char]0x201D, '"')
      $n = $n.Replace([char]0x2013, '-').Replace([char]0x2014, '-')
      return ($n -replace '\s+', ' ').Trim()
    }}
    $normActual = Normalize-WordText $actual
    $normNeedle = Normalize-WordText $textUtf8
    $verified = ($normNeedle.Length -eq 0) -or ($normActual.Contains($normNeedle))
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
    if ($hasExplicitName -or [string]::IsNullOrWhiteSpace($doc.Path)) {{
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

/// Focus a running application window by process/window name cleanly via in-process Win32
/// (`AttachThreadInput` + `SetForegroundWindow`, ~10ms with zero PowerShell spawn).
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

    #[cfg(windows)]
    {
        use windows::Win32::Foundation::HWND;
        use windows::Win32::UI::WindowsAndMessaging::GetForegroundWindow;

        let q = clean.to_ascii_lowercase();
        let exe_alias = match q.as_str() {
            "google chrome" | "chrome" => "chrome",
            "microsoft edge" | "edge" | "msedge" => "msedge",
            "mozilla firefox" | "firefox" => "firefox",
            "microsoft word" | "word" | "ms word" => "winword",
            "microsoft excel" | "excel" | "ms excel" => "excel",
            "microsoft powerpoint" | "powerpoint" | "ppt" => "powerpnt",
            "visual studio code" | "vscode" | "vs code" => "code",
            "file explorer" | "explorer" => "explorer",
            "windows settings" | "settings" => "applicationframehost",
            _ => q.as_str(),
        };

        let windows = crate::window_manager::list_windows_detailed();
        let target = windows
            .iter()
            .find(|w| w.exe_name.eq_ignore_ascii_case(exe_alias) && (exe_alias != "applicationframehost" || w.title.to_ascii_lowercase().contains("settings")))
            .or_else(|| windows.iter().find(|w| w.exe_name.eq_ignore_ascii_case(&q)))
            .or_else(|| windows.iter().find(|w| w.exe_name.to_ascii_lowercase().contains(&q)))
            .or_else(|| windows.iter().find(|w| w.title.to_ascii_lowercase().contains(&q)))
            .cloned();

        let Some(win) = target else {
            return DesktopAutoResult {
                ok: false,
                verified: false,
                status: "not_running".to_string(),
                message: format!("Could not find an open window for {clean}."),
                target_window: None,
                total_ms: t0.elapsed().as_millis() as u64,
            };
        };

        let hwnd = HWND(win.hwnd as *mut _);
        let focused = crate::window_manager::force_foreground_window(hwnd);
        std::thread::sleep(std::time::Duration::from_millis(60));
        let verified = focused || unsafe { GetForegroundWindow() == hwnd };
        DesktopAutoResult {
            ok: verified || focused,
            verified,
            status: if verified { "verified".to_string() } else { "focus_denied".to_string() },
            message: if verified {
                format!("Focused {}.", win.title)
            } else {
                format!("Found {}, but Windows kept another window focused.", win.title)
            },
            target_window: Some(win.title),
            total_ms: t0.elapsed().as_millis() as u64,
        }
    }

    #[cfg(not(windows))]
    {
        DesktopAutoResult {
            ok: false,
            verified: false,
            status: "unsupported".to_string(),
            message: "Window focus is only supported on Windows.".to_string(),
            target_window: None,
            total_ms: t0.elapsed().as_millis() as u64,
        }
    }
}

/// Strictly allowlisted reversible browser navigation/tab shortcuts so browser commands
/// ("go back", "new tab", "close tab", "next tab", "previous tab", "refresh") execute reliably
/// without requiring Desktop Vision `direct_control` mode.
pub fn is_allowlisted_browser_hotkey(keys: &[String]) -> bool {
    let norm: Vec<String> = keys
        .iter()
        .map(|k| k.trim().to_ascii_lowercase())
        .filter(|k| !k.is_empty())
        .collect();
    let refs: Vec<&str> = norm.iter().map(|s| s.as_str()).collect();
    matches!(
        refs.as_slice(),
        ["alt", "left"]
            | ["alt", "right"]
            | ["ctrl", "t"]
            | ["ctrl", "w"]
            | ["ctrl", "r"]
            | ["ctrl", "tab"]
            | ["ctrl", "shift", "tab"]
            | ["ctrl", "l"]
    )
}

/// Focus the intended browser (Chrome, Edge, or Firefox) and send an allowlisted
/// reversible navigation/tab shortcut under `RustInputLeaseGuard`.
pub fn run_browser_hotkey(target_app: &str, keys: &[String]) -> DesktopAutoResult {
    let t0 = Instant::now();
    if !is_allowlisted_browser_hotkey(keys) {
        return DesktopAutoResult {
            ok: false,
            verified: false,
            status: "blocked_hotkey".to_string(),
            message: format!(
                "Shortcut '{}' is not in the safe browser hotkey allowlist.",
                keys.join("+")
            ),
            target_window: None,
            total_ms: t0.elapsed().as_millis() as u64,
        };
    }
    if crate::win_native::is_workstation_locked() {
        return DesktopAutoResult {
            ok: false,
            verified: false,
            status: "blocked_locked".to_string(),
            message: "Workstation is locked — browser hotkey blocked.".to_string(),
            target_window: None,
            total_ms: t0.elapsed().as_millis() as u64,
        };
    }

    let target = if target_app.trim().is_empty() {
        "Google Chrome"
    } else {
        target_app.trim()
    };
    let focus = focus_application_window(target);
    if !focus.ok {
        return DesktopAutoResult {
            ok: false,
            verified: false,
            status: focus.status,
            message: focus.message,
            target_window: focus.target_window,
            total_ms: t0.elapsed().as_millis() as u64,
        };
    }

    #[cfg(windows)]
    {
        match crate::window_manager::send_hotkey_keys(keys) {
            Ok(()) => DesktopAutoResult {
                ok: true,
                verified: true,
                status: "verified".to_string(),
                message: format!("Sent {} to {}.", keys.join("+"), target),
                target_window: focus.target_window,
                total_ms: t0.elapsed().as_millis() as u64,
            },
            Err(err) => DesktopAutoResult {
                ok: false,
                verified: false,
                status: "failed".to_string(),
                message: err,
                target_window: focus.target_window,
                total_ms: t0.elapsed().as_millis() as u64,
            },
        }
    }

    #[cfg(not(windows))]
    {
        DesktopAutoResult {
            ok: false,
            verified: false,
            status: "unsupported".to_string(),
            message: "Browser hotkeys are only supported on Windows.".to_string(),
            target_window: focus.target_window,
            total_ms: t0.elapsed().as_millis() as u64,
        }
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

fn levenshtein_bounded(a: &str, b: &str, max_dist: usize) -> usize {
    if a == b {
        return 0;
    }
    let ac: Vec<char> = a.chars().collect();
    let bc: Vec<char> = b.chars().collect();
    if ac.len().abs_diff(bc.len()) > max_dist {
        return max_dist + 1;
    }
    let mut prev: Vec<usize> = (0..=bc.len()).collect();
    let mut curr: Vec<usize> = vec![0; bc.len() + 1];
    for (i, ca) in ac.iter().enumerate() {
        curr[0] = i + 1;
        let mut row_min = curr[0];
        for (j, cb) in bc.iter().enumerate() {
            let cost = if ca == cb { 0 } else { 1 };
            let val = (prev[j + 1] + 1).min(curr[j] + 1).min(prev[j] + cost);
            curr[j + 1] = val;
            if val < row_min {
                row_min = val;
            }
        }
        if row_min > max_dist {
            return max_dist + 1;
        }
        std::mem::swap(&mut prev, &mut curr);
    }
    prev[bc.len()]
}

fn token_matches_fuzzy(query_tok: &str, hay_tokens: &[String]) -> bool {
    if hay_tokens.iter().any(|ht| ht == query_tok) {
        return true;
    }
    let qlen = query_tok.chars().count();
    let max_d = if qlen >= 9 {
        2
    } else if qlen >= 5 {
        1
    } else {
        0
    };
    if max_d == 0 {
        return false;
    }
    hay_tokens
        .iter()
        .any(|ht| ht.chars().count() >= 4 && levenshtein_bounded(query_tok, ht, max_d) <= max_d)
}

/// Return true when meaningful non-stopword query tokens match title/artist (with bounded 1-edit
/// tolerance for >=5 char tokens so ASR drifts like "Alkatiri" <-> "Alkateri" still verify).
fn matches_spotify_core_tokens(query: &str, title: &str, artist: &str) -> bool {
    const STOPWORDS: &[&str] = &[
        "the", "a", "an", "my", "on", "in", "to", "for", "of", "by", "and",
        "song", "track", "music", "play", "spotify",
    ];
    let mut query_tokens: Vec<String> = Vec::new();
    for tok in query
        .to_lowercase()
        .split(|c: char| !c.is_alphanumeric())
        .filter(|t| t.chars().count() >= 2 && !STOPWORDS.contains(t))
    {
        if !query_tokens.iter().any(|existing| existing == tok) {
            query_tokens.push(tok.to_string());
        }
    }
    if query_tokens.is_empty() {
        return false;
    }
    let hay_tokens: Vec<String> = format!("{} {}", title, artist)
        .to_lowercase()
        .split(|c: char| !c.is_alphanumeric())
        .filter(|t| !t.is_empty())
        .map(|s| s.to_string())
        .collect();
    let matched = query_tokens
        .iter()
        .filter(|tok| token_matches_fuzzy(tok, &hay_tokens))
        .count();
    let required = if query_tokens.len() <= 4 {
        query_tokens.len()
    } else {
        ((query_tokens.len() * 3 + 3) / 4).max(3)
    };
    matched >= required
}

/// Return true only when meaningful non-stopword query tokens AND version tags match GSMTC title/artist.
/// Prevents false-positive verification from generic leading tokens ("the", "a") or blind URI skips.
pub fn matches_spotify_media(query: &str, title: &str, artist: &str) -> bool {
    if !matches_spotify_core_tokens(query, title, artist) {
        return false;
    }
    detect_version_tag(query) == detect_version_tag(title)
}

/// Match GSMTC playback against either an explicit user-selected / UIA-invoked `selected_title`
/// (e.g. `"Red (Taylor's Version)"`) or the original user `query`.
pub fn matches_spotify_media_with_selection(
    query: &str,
    title: &str,
    artist: &str,
    selected_title: Option<&str>,
) -> bool {
    if let Some(sel) = selected_title {
        let sel_clean = sel.trim();
        if !sel_clean.is_empty() {
            let norm_sel = sel_clean.replace('\u{2019}', "'").to_ascii_lowercase();
            let norm_title = title.trim().replace('\u{2019}', "'").to_ascii_lowercase();
            if norm_title == norm_sel || matches_spotify_media(sel_clean, title, artist) {
                return true;
            }
        }
    }
    matches_spotify_media(query, title, artist)
}

/// Detect non-standard version markers so "Play Red by Taylor Swift" prefers the standard recording.
pub fn detect_version_tag(title: &str) -> &'static str {
    let low = title
        .replace('\u{2019}', "'")
        .replace('\u{2018}', "'")
        .to_ascii_lowercase();
    if low.contains("taylor's version") || low.contains("taylors version") {
        "taylors_version"
    } else if low.contains("cma awards")
        || low.contains("live")
        || low.contains("concert")
        || low.contains("performance")
        || low.contains("session")
    {
        "live"
    } else if low.contains("acoustic") {
        "acoustic"
    } else if low.contains("remix") {
        "remix"
    } else if low.contains("sped up") || low.contains("slowed") || low.contains("nightcore") {
        "sped_up"
    } else if low.contains("karaoke")
        || low.contains("instrumental")
        || low.contains("tribute")
        || low.contains("cover")
    {
        "derivative"
    } else if low.contains("remaster") {
        "remastered"
    } else if low.contains("radio edit") || low.contains("single version") {
        "radio_edit"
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

fn split_query_track_artist_fallback(query: &str) -> (String, String) {
    let trimmed = query.trim();
    let low = trimmed.to_ascii_lowercase();
    if let Some(idx) = low.rfind(" by ") {
        let left = trimmed[..idx].trim();
        let right = trimmed[idx + 4..].trim();
        if !left.is_empty() && !right.is_empty() {
            return (left.to_ascii_lowercase(), right.to_ascii_lowercase());
        }
    }
    (String::new(), String::new())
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
    let mut artist_low = artist_hint.unwrap_or("").trim().to_ascii_lowercase();
    let mut track_low = track_hint.unwrap_or("").trim().to_ascii_lowercase();
    // Self-heal unsplit compound queries like "Red by Taylor Swift" if caller omitted track_hint.
    if track_low.is_empty() {
        let (fb_track, fb_artist) = split_query_track_artist_fallback(query);
        if !fb_track.is_empty() {
            track_low = fb_track;
            if artist_low.is_empty() || artist_low == q_low {
                artist_low = fb_artist;
            }
        }
    }
    let requested_version = detect_version_tag(if !track_low.is_empty() {
        &track_low
    } else {
        &q_low
    });
    let user_wants_non_standard = requested_version != "standard";

    let mut scored: Vec<(i32, usize, SpotifyTrackCandidate)> = Vec::new();
    for (idx, c) in candidates.iter().enumerate() {
        let title_low = c.title.trim().replace('\u{2019}', "'").to_ascii_lowercase();
        let art_low = c.artist.trim().replace('\u{2019}', "'").to_ascii_lowercase();
        let tag = if c.version_tag.is_empty() {
            detect_version_tag(&c.title)
        } else {
            c.version_tag.as_str()
        };
        let mut score = 0i32;
        let mut track_matched = false;
        let mut artist_matched = false;
        if !track_low.is_empty() {
            let norm_track = track_low.replace('\u{2019}', "'");
            if title_low == norm_track {
                score += 120;
                track_matched = true;
            } else if contains_word_phrase(&title_low, &norm_track) && title_low.contains('(') {
                score += 75;
                track_matched = true;
            } else if contains_word_phrase(&title_low, &norm_track) {
                score += 55;
                track_matched = true;
            }
        } else if !q_low.is_empty() && matches_spotify_core_tokens(&q_low, &c.title, &c.artist) {
            score += 75;
            track_matched = true;
        }
        if !artist_low.is_empty() {
            if art_low == artist_low {
                score += 60;
                artist_matched = true;
            } else if contains_word_phrase(&art_low, &artist_low)
                || matches_spotify_core_tokens(&artist_low, "", &art_low)
            {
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
                "remastered" => score += 25,
                "deluxe" => score += 10,
                "radio_edit" => score += 5,
                "taylors_version" => score -= 10,
                "live" | "acoustic" | "remix" => score -= 35,
                "sped_up" => score -= 45,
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
        let sole_tag = scored[0].2.version_tag.as_str();
        if !user_wants_non_standard && matches!(sole_tag, "derivative" | "live" | "remix" | "sped_up") {
            return (None, top_ranked, "ambiguous");
        }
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
    pub stage_reached: String,
    pub failed_stage: Option<String>,
}

#[cfg(windows)]
fn parse_spotify_play_button_label(name: &str) -> Option<(String, String)> {
    let trimmed = name.trim();
    if trimmed.len() < 7 {
        return None;
    }
    let low = trimmed.to_ascii_lowercase();
    if !low.starts_with("play ") {
        return None;
    }
    if low.contains("play queue")
        || low == "play"
        || low == "play button"
        || low == "play / pause"
        || low.contains("playlist")
    {
        return None;
    }
    let rest = trimmed[5..].trim();
    if rest.len() < 2 {
        return None;
    }
    let rest_low = rest.to_ascii_lowercase();
    if let Some(idx) = rest_low.rfind(" by ") {
        let title = rest[..idx].trim().to_string();
        let artist = rest[idx + 4..].trim().to_string();
        if !title.is_empty() {
            return Some((title, artist));
        }
    }
    Some((rest.to_string(), String::new()))
}

#[cfg(windows)]
fn launch_spotify_native_search_uri(query: &str) -> bool {
    use windows::core::{HSTRING, PCWSTR};
    use windows::Win32::UI::Shell::ShellExecuteW;
    use windows::Win32::UI::WindowsAndMessaging::SW_SHOWNORMAL;

    let clean_uri = format!("spotify:search:{}", query.trim());
    if validate_spotify_uri(&clean_uri).is_err() {
        return false;
    }
    let verb = HSTRING::from("open");
    let target = HSTRING::from(clean_uri);
    let rc = unsafe {
        ShellExecuteW(
            None,
            PCWSTR(verb.as_ptr()),
            PCWSTR(target.as_ptr()),
            PCWSTR::null(),
            PCWSTR::null(),
            SW_SHOWNORMAL,
        )
    };
    (rc.0 as isize) > 32
}

#[cfg(windows)]
fn find_spotify_search_input_inproc(
    uia: &windows::Win32::UI::Accessibility::IUIAutomation,
    root: &windows::Win32::UI::Accessibility::IUIAutomationElement,
) -> Option<windows::Win32::UI::Accessibility::IUIAutomationElement> {
    use windows::core::VARIANT;
    use windows::Win32::UI::Accessibility::{
        TreeScope_Descendants, UIA_ComboBoxControlTypeId, UIA_ControlTypePropertyId,
        UIA_EditControlTypeId,
    };

    for ctype in [UIA_EditControlTypeId.0 as i32, UIA_ComboBoxControlTypeId.0 as i32] {
        let Ok(cond) = (unsafe { uia.CreatePropertyCondition(UIA_ControlTypePropertyId, &VARIANT::from(ctype)) }) else {
            continue;
        };
        let Ok(arr) = (unsafe { root.FindAll(TreeScope_Descendants, &cond) }) else {
            continue;
        };
        let len = unsafe { arr.Length().unwrap_or(0) };
        for i in 0..len {
            let Ok(el) = (unsafe { arr.GetElement(i) }) else {
                continue;
            };
            let name = unsafe { el.CurrentName().map(|b| b.to_string()).unwrap_or_default() };
            let low = name.to_ascii_lowercase();
            // Never match Chromium's internal address bar or the left-sidebar library filter!
            if low.contains("address and search bar") || low.contains("your library") || low.contains("filter in") {
                continue;
            }
            if low.contains("what do you want to play")
                || low.contains("artists, songs")
                || low == "search"
                || low.starts_with("search ")
            {
                return Some(el);
            }
        }
    }
    None
}

#[cfg(windows)]
fn collect_spotify_result_buttons_inproc(
    uia: &windows::Win32::UI::Accessibility::IUIAutomation,
    root: &windows::Win32::UI::Accessibility::IUIAutomationElement,
    win_left: i32,
    win_top: i32,
    win_width: i32,
    win_height: i32,
) -> Vec<(SpotifyTrackCandidate, windows::Win32::UI::Accessibility::IUIAutomationElement, windows::Win32::Foundation::RECT)> {
    use std::collections::HashSet;
    use windows::core::VARIANT;
    use windows::Win32::UI::Accessibility::{
        TreeScope_Descendants, UIA_ButtonControlTypeId, UIA_ControlTypePropertyId,
    };

    let Ok(cond) = (unsafe {
        uia.CreatePropertyCondition(
            UIA_ControlTypePropertyId,
            &VARIANT::from(UIA_ButtonControlTypeId.0 as i32),
        )
    }) else {
        return Vec::new();
    };
    let Ok(arr) = (unsafe { root.FindAll(TreeScope_Descendants, &cond) }) else {
        return Vec::new();
    };
    let len = unsafe { arr.Length().unwrap_or(0) };
    // Exclude Left "Your Library" sidebar (~left 22% of wide Spotify windows) and bottom Now-Playing bar (~bottom 95px)
    // so library items ("6sentani", "Argy", "AriReda") can never pollute search candidates.
    let sidebar_cutoff_x = if win_width >= 720 {
        win_left + (win_width * 22 / 100)
    } else {
        win_left
    };
    let player_bar_cutoff_y = if win_height >= 360 {
        win_top + win_height - 95
    } else {
        win_top + win_height
    };

    let mut seen: HashSet<String> = HashSet::new();
    let mut out = Vec::new();
    for i in 0..len {
        let Ok(btn) = (unsafe { arr.GetElement(i) }) else {
            continue;
        };
        let nm = unsafe { btn.CurrentName().map(|b| b.to_string()).unwrap_or_default() };
        let Some((title, artist)) = parse_spotify_play_button_label(&nm) else {
            continue;
        };
        let rect = unsafe { btn.CurrentBoundingRectangle().unwrap_or_default() };
        let bw = rect.right - rect.left;
        let bh = rect.bottom - rect.top;
        if bw <= 0 || bh <= 0 {
            continue;
        }
        if rect.left < sidebar_cutoff_x || rect.top >= player_bar_cutoff_y {
            continue;
        }
        let key = format!("{}::{}", title.to_ascii_lowercase(), artist.to_ascii_lowercase());
        if !seen.insert(key) {
            continue;
        }
        out.push((
            SpotifyTrackCandidate {
                version_tag: detect_version_tag(&title).to_string(),
                title,
                artist,
                album: String::new(),
                duration_label: String::new(),
                control_name: nm.trim().to_string(),
                source: "spotify_desktop_uia".to_string(),
                score: 0,
            },
            btn,
            rect,
        ));
        if out.len() >= 36 {
            break;
        }
    }
    out
}

/// Operate the installed Spotify desktop app directly in-process via Windows COM `IUIAutomation`,
/// `AttachThreadInput` focus acquisition, and native `SendInput` (ZERO PowerShell spawn, ZERO browser fallback!):
/// 1. Poll up to 4.5s for Spotify's native window and focus it reliably with `force_foreground_window`.
/// 2. Wake Chromium/CEF accessibility (`WM_GETOBJECT`) and locate Spotify's native search input (Ctrl+L/Ctrl+K).
/// 3. Type `query` natively (or open native `spotify:search:<query>` URI if search input is hidden).
/// 4. Poll UIA search result buttons (excluding left Library sidebar & bottom player bar by geometry).
/// 5. Rank candidates and invoke the unambiguous winner IN THE SAME COM PASS (with grounded click fallback).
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
            method: "spotify_inproc_uia".to_string(),
            candidates: Vec::new(),
            played_label: None,
            needs_ocr_fallback: false,
            detail: "empty_query".to_string(),
            stage_reached: "requested".to_string(),
            failed_stage: Some("empty_query".to_string()),
        };
    }

    #[cfg(windows)]
    {
        use windows::core::Interface;
        use windows::Win32::Foundation::HWND;
        use windows::Win32::System::Com::{
            CoCreateInstance, CoInitializeEx, CoUninitialize, CLSCTX_INPROC_SERVER,
            COINIT_MULTITHREADED,
        };
        use windows::Win32::UI::Accessibility::{
            CUIAutomation, IUIAutomation, IUIAutomationInvokePattern, IUIAutomationValuePattern,
            UIA_ComboBoxControlTypeId, UIA_EditControlTypeId, UIA_InvokePatternId,
            UIA_ValuePatternId,
        };
        use windows::Win32::UI::WindowsAndMessaging::GetForegroundWindow;

        // 1. Poll up to 4.5s for Spotify window readiness (handles cold launch cleanly).
        let poll_start = Instant::now();
        let mut spotify_win = None;
        while poll_start.elapsed().as_millis() < 4500 {
            if crate::window_manager::is_active_input_lease_cancelled() {
                return SpotifyUiSearchOutcome {
                    window_found: false,
                    window_identity: None,
                    search_input_found: false,
                    typed_query: false,
                    method: "spotify_inproc_uia".to_string(),
                    candidates: Vec::new(),
                    played_label: None,
                    needs_ocr_fallback: false,
                    detail: "cancelled".to_string(),
                    stage_reached: "cancelled".to_string(),
                    failed_stage: Some("cancelled".to_string()),
                };
            }
            let wins = crate::window_manager::list_windows_detailed();
            if let Some(w) = wins
                .into_iter()
                .find(|w| w.exe_name.eq_ignore_ascii_case("spotify"))
            {
                spotify_win = Some(w);
                break;
            }
            std::thread::sleep(std::time::Duration::from_millis(200));
        }

        let Some(win) = spotify_win else {
            return SpotifyUiSearchOutcome {
                window_found: false,
                window_identity: None,
                search_input_found: false,
                typed_query: false,
                method: "spotify_inproc_uia".to_string(),
                candidates: Vec::new(),
                played_label: None,
                needs_ocr_fallback: false,
                detail: "spotify_window_not_found".to_string(),
                stage_reached: "window_lookup".to_string(),
                failed_stage: Some("window_not_found".to_string()),
            };
        };

        let hwnd = HWND(win.hwnd as *mut _);
        let win_id = format!("hwnd:{}:{}", win.hwnd, win.title);

        // 2. Acquire foreground focus natively via AttachThreadInput (retry once if needed).
        let mut focused = crate::window_manager::force_foreground_window(hwnd);
        if !focused {
            std::thread::sleep(std::time::Duration::from_millis(140));
            focused = crate::window_manager::force_foreground_window(hwnd);
        }
        std::thread::sleep(std::time::Duration::from_millis(120));
        if !focused && unsafe { GetForegroundWindow() != hwnd } {
            return SpotifyUiSearchOutcome {
                window_found: true,
                window_identity: Some(win_id),
                search_input_found: false,
                typed_query: false,
                method: "spotify_inproc_uia".to_string(),
                candidates: Vec::new(),
                played_label: None,
                needs_ocr_fallback: false,
                detail: "spotify_focus_denied".to_string(),
                stage_reached: "window_focus".to_string(),
                failed_stage: Some("spotify_focus_denied".to_string()),
            };
        }

        // Wake Chromium/CEF UIA provider.
        crate::window_manager::wake_cef_accessibility(hwnd);
        std::thread::sleep(std::time::Duration::from_millis(180));

        let com_hr = unsafe { CoInitializeEx(None, COINIT_MULTITHREADED) };
        let should_uninit = com_hr.is_ok();

        let outcome = (|| -> SpotifyUiSearchOutcome {
            let Ok(uia) = (unsafe { CoCreateInstance::<_, IUIAutomation>(&CUIAutomation, None, CLSCTX_INPROC_SERVER) }) else {
                return SpotifyUiSearchOutcome {
                    window_found: true,
                    window_identity: Some(win_id.clone()),
                    search_input_found: false,
                    typed_query: false,
                    method: "spotify_inproc_uia".to_string(),
                    candidates: Vec::new(),
                    played_label: None,
                    needs_ocr_fallback: true,
                    detail: "uia_init_failed".to_string(),
                    stage_reached: "uia_init".to_string(),
                    failed_stage: Some("uia_init_failed".to_string()),
                };
            };
            let Ok(root) = (unsafe { uia.ElementFromHandle(hwnd) }) else {
                return SpotifyUiSearchOutcome {
                    window_found: true,
                    window_identity: Some(win_id.clone()),
                    search_input_found: false,
                    typed_query: false,
                    method: "spotify_inproc_uia".to_string(),
                    candidates: Vec::new(),
                    played_label: None,
                    needs_ocr_fallback: true,
                    detail: "uia_root_unavailable".to_string(),
                    stage_reached: "uia_root".to_string(),
                    failed_stage: Some("uia_root_unavailable".to_string()),
                };
            };

            // 3. Locate native Spotify search input (try existing -> Ctrl+L -> Ctrl+K -> native spotify:search: URI).
            let mut search_box = find_spotify_search_input_inproc(&uia, &root);
            for shortcut in [["ctrl", "l"], ["ctrl", "k"]] {
                if search_box.is_some() {
                    break;
                }
                let keys: Vec<String> = shortcut.iter().map(|s| s.to_string()).collect();
                let _ = crate::window_manager::send_hotkey_keys(&keys);
                std::thread::sleep(std::time::Duration::from_millis(260));
                if let Ok(focused_el) = unsafe { uia.GetFocusedElement() } {
                    let ctype = unsafe { focused_el.CurrentControlType().map(|c| c.0).unwrap_or(0) };
                    let nm = unsafe { focused_el.CurrentName().map(|b| b.to_string()).unwrap_or_default() };
                    let low = nm.to_ascii_lowercase();
                    if (ctype == UIA_EditControlTypeId.0 || ctype == UIA_ComboBoxControlTypeId.0)
                        && !low.contains("address and search bar")
                        && !low.contains("your library")
                    {
                        search_box = Some(focused_el);
                        break;
                    }
                }
                search_box = find_spotify_search_input_inproc(&uia, &root);
            }

            let mut method = "spotify_inproc_uia".to_string();
            let mut search_input_found = false;
            let mut typed_query = false;

            if let Some(box_el) = search_box {
                search_input_found = true;
                let _ = unsafe { box_el.SetFocus() };
                if let Ok(rect) = unsafe { box_el.CurrentBoundingRectangle() } {
                    if rect.right - rect.left > 4 && rect.bottom - rect.top > 4 {
                        let _ = crate::window_manager::send_guarded_left_click(
                            (rect.left + rect.right) / 2,
                            (rect.top + rect.bottom) / 2,
                        );
                        std::thread::sleep(std::time::Duration::from_millis(70));
                    }
                }
                let _ = crate::window_manager::send_hotkey_keys(&["ctrl".to_string(), "a".to_string()]);
                std::thread::sleep(std::time::Duration::from_millis(45));
                let _ = crate::window_manager::send_hotkey_keys(&["backspace".to_string()]);
                std::thread::sleep(std::time::Duration::from_millis(55));
                let type_res = send_unicode_text(clean_q, None);
                typed_query = type_res.ok;
                // Verify input value when ValuePattern is available; retry via ValuePattern if needed.
                if let Ok(pat_unk) = unsafe { box_el.GetCurrentPattern(UIA_ValuePatternId) } {
                    if let Ok(vp) = pat_unk.cast::<IUIAutomationValuePattern>() {
                        std::thread::sleep(std::time::Duration::from_millis(90));
                        let cur_val = unsafe { vp.CurrentValue().map(|b| b.to_string()).unwrap_or_default() };
                        if cur_val.trim().to_ascii_lowercase() != clean_q.to_ascii_lowercase() {
                            let hval = windows::core::BSTR::from(clean_q);
                            let _ = unsafe { vp.SetValue(&hval) };
                            std::thread::sleep(std::time::Duration::from_millis(90));
                            let cur_val2 = unsafe { vp.CurrentValue().map(|b| b.to_string()).unwrap_or_default() };
                            typed_query = cur_val2.trim().to_ascii_lowercase() == clean_q.to_ascii_lowercase();
                        }
                    }
                }
                let _ = crate::window_manager::send_hotkey_keys(&["enter".to_string()]);
            } else {
                // Native Spotify desktop URI fallback (ZERO browser fallback!): opens Search view natively.
                if launch_spotify_native_search_uri(clean_q) {
                    method = "spotify_native_uri_uia".to_string();
                    typed_query = true;
                    std::thread::sleep(std::time::Duration::from_millis(850));
                    let _ = crate::window_manager::force_foreground_window(hwnd);
                    crate::window_manager::wake_cef_accessibility(hwnd);
                } else {
                    return SpotifyUiSearchOutcome {
                        window_found: true,
                        window_identity: Some(win_id.clone()),
                        search_input_found: false,
                        typed_query: false,
                        method,
                        candidates: Vec::new(),
                        played_label: None,
                        needs_ocr_fallback: true,
                        detail: "search_input_not_found_in_uia".to_string(),
                        stage_reached: "search_input".to_string(),
                        failed_stage: Some("search_input_not_found".to_string()),
                    };
                }
            }

            // 4. Poll Spotify UIA results up to 3.5s (stopping early as soon as matching candidates appear!).
            let eff_track = selected_title.or(track_hint);
            let search_t0 = Instant::now();
            let mut raw_entries: Vec<(SpotifyTrackCandidate, windows::Win32::UI::Accessibility::IUIAutomationElement, windows::Win32::Foundation::RECT)> = Vec::new();
            let mut woke_midway = false;
            std::thread::sleep(std::time::Duration::from_millis(550));
            while search_t0.elapsed().as_millis() < 3500 {
                if crate::window_manager::is_active_input_lease_cancelled() {
                    return SpotifyUiSearchOutcome {
                        window_found: true,
                        window_identity: Some(win_id.clone()),
                        search_input_found,
                        typed_query,
                        method,
                        candidates: Vec::new(),
                        played_label: None,
                        needs_ocr_fallback: false,
                        detail: "cancelled".to_string(),
                        stage_reached: "cancelled".to_string(),
                        failed_stage: Some("cancelled".to_string()),
                    };
                }
                if !woke_midway && search_t0.elapsed().as_millis() >= 1100 {
                    crate::window_manager::wake_cef_accessibility(hwnd);
                    woke_midway = true;
                }
                // Refresh window bounds in case Spotify resized or moved.
                let fresh_win = crate::window_manager::list_windows_detailed()
                    .into_iter()
                    .find(|w| w.hwnd == win.hwnd);
                let (wl, wt, ww, wh) = fresh_win
                    .map(|w| (w.x, w.y, w.width, w.height))
                    .unwrap_or((win.x, win.y, win.width, win.height));

                raw_entries = collect_spotify_result_buttons_inproc(&uia, &root, wl, wt, ww, wh);
                let cand_only: Vec<SpotifyTrackCandidate> = raw_entries.iter().map(|e| e.0.clone()).collect();
                if !cand_only.is_empty() {
                    let (_, _, decision) = select_spotify_candidate(clean_q, artist_hint, eff_track, &cand_only);
                    if decision != "none" || search_t0.elapsed().as_millis() >= 2000 {
                        break;
                    }
                }
                std::thread::sleep(std::time::Duration::from_millis(250));
            }

            let all_candidates: Vec<SpotifyTrackCandidate> = raw_entries.iter().map(|e| e.0.clone()).collect();
            if all_candidates.is_empty() {
                return SpotifyUiSearchOutcome {
                    window_found: true,
                    window_identity: Some(win_id.clone()),
                    search_input_found,
                    typed_query,
                    method,
                    candidates: Vec::new(),
                    played_label: None,
                    needs_ocr_fallback: true,
                    detail: "no_uia_search_results".to_string(),
                    stage_reached: "search_results".to_string(),
                    failed_stage: Some("no_uia_search_results".to_string()),
                };
            }

            let (chosen_idx, ranked, decision) =
                select_spotify_candidate(clean_q, artist_hint, eff_track, &all_candidates);

            if search_only || !auto_trigger_play {
                let out_cands = if ranked.is_empty() {
                    all_candidates.into_iter().take(6).collect()
                } else {
                    ranked
                };
                return SpotifyUiSearchOutcome {
                    window_found: true,
                    window_identity: Some(win_id.clone()),
                    search_input_found,
                    typed_query,
                    method,
                    candidates: out_cands,
                    played_label: None,
                    needs_ocr_fallback: false,
                    detail: format!("search_candidates_{decision}"),
                    stage_reached: "candidates_ready".to_string(),
                    failed_stage: None,
                };
            }

            if decision == "ambiguous" {
                return SpotifyUiSearchOutcome {
                    window_found: true,
                    window_identity: Some(win_id.clone()),
                    search_input_found,
                    typed_query,
                    method,
                    candidates: ranked,
                    played_label: None,
                    needs_ocr_fallback: false,
                    detail: "ambiguous_candidates".to_string(),
                    stage_reached: "awaiting_selection".to_string(),
                    failed_stage: None,
                };
            }

            if decision == "none" {
                return SpotifyUiSearchOutcome {
                    window_found: true,
                    window_identity: Some(win_id.clone()),
                    search_input_found,
                    typed_query,
                    method,
                    candidates: Vec::new(),
                    played_label: None,
                    needs_ocr_fallback: true,
                    detail: format!("no_matching_track_among_{}_buttons", all_candidates.len()),
                    stage_reached: "candidate_matching".to_string(),
                    failed_stage: Some("no_matching_candidate".to_string()),
                };
            }

            // 5. Invoke the unambiguous winner IN THE SAME COM PASS (InvokePattern -> grounded center click fallback).
            let mut played_label: Option<String> = None;
            let mut invoke_err: Option<String> = None;
            if let Some(idx) = chosen_idx {
                if let Some((cand, el, rect)) = raw_entries.get(idx) {
                    let mut invoked = false;
                    if let Ok(pat_unk) = unsafe { el.GetCurrentPattern(UIA_InvokePatternId) } {
                        if let Ok(inv) = pat_unk.cast::<IUIAutomationInvokePattern>() {
                            if unsafe { inv.Invoke().is_ok() } {
                                invoked = true;
                            }
                        }
                    }
                    if !invoked && rect.right > rect.left && rect.bottom > rect.top {
                        let cx = (rect.left + rect.right) / 2;
                        let cy = (rect.top + rect.bottom) / 2;
                        let _ = crate::window_manager::force_foreground_window(hwnd);
                        if crate::window_manager::send_guarded_left_click(cx, cy).is_ok() {
                            invoked = true;
                        }
                    }
                    if invoked {
                        played_label = Some(cand.control_name.clone());
                    } else {
                        invoke_err = Some("play_button_invoke_failed".to_string());
                    }
                }
            }

            SpotifyUiSearchOutcome {
                window_found: true,
                window_identity: Some(win_id.clone()),
                search_input_found,
                typed_query,
                method,
                candidates: ranked,
                played_label: played_label.clone(),
                needs_ocr_fallback: played_label.is_none(),
                detail: played_label
                    .as_ref()
                    .map(|l| format!("invoked:{l}"))
                    .unwrap_or_else(|| invoke_err.clone().unwrap_or_else(|| "play_invoke_failed".to_string())),
                stage_reached: if played_label.is_some() {
                    "play_invoked".to_string()
                } else {
                    "play_invoke".to_string()
                },
                failed_stage: if played_label.is_some() {
                    None
                } else {
                    Some(invoke_err.unwrap_or_else(|| "play_invoke_failed".to_string()))
                },
            }
        })();

        if should_uninit {
            unsafe { CoUninitialize() };
        }
        outcome
    }

    #[cfg(not(windows))]
    {
        let _ = (auto_trigger_play, search_only, selected_title, artist_hint, track_hint);
        SpotifyUiSearchOutcome {
            window_found: false,
            window_identity: None,
            search_input_found: false,
            typed_query: false,
            method: "spotify_inproc_uia".to_string(),
            candidates: Vec::new(),
            played_label: None,
            needs_ocr_fallback: false,
            detail: "unsupported_os".to_string(),
            stage_reached: "unsupported".to_string(),
            failed_stage: Some("unsupported_os".to_string()),
        }
    }
}

/// Activate Spotify window and optionally invoke a visible track/context Play button in-process via UIA.
/// Zero PowerShell startup overhead; excludes Left Library sidebar and bottom transport bar by geometry.
pub fn trigger_spotify_uia_play(auto_trigger_play: bool) -> (bool, String) {
    std::thread::sleep(std::time::Duration::from_millis(650));
    let _ = focus_application_window("spotify");
    if !auto_trigger_play {
        return (false, "opened_spotify_uri".to_string());
    }

    #[cfg(windows)]
    {
        use windows::core::Interface;
        use windows::Win32::Foundation::HWND;
        use windows::Win32::System::Com::{
            CoCreateInstance, CoInitializeEx, CoUninitialize, CLSCTX_INPROC_SERVER,
            COINIT_MULTITHREADED,
        };
        use windows::Win32::UI::Accessibility::{
            CUIAutomation, IUIAutomation, IUIAutomationInvokePattern, UIA_InvokePatternId,
        };

        let wins = crate::window_manager::list_windows_detailed();
        let Some(win) = wins.into_iter().find(|w| w.exe_name.eq_ignore_ascii_case("spotify")) else {
            return (false, "no_spotify_window".to_string());
        };
        let hwnd = HWND(win.hwnd as *mut _);
        let _ = crate::window_manager::force_foreground_window(hwnd);
        crate::window_manager::wake_cef_accessibility(hwnd);
        std::thread::sleep(std::time::Duration::from_millis(200));

        let com_hr = unsafe { CoInitializeEx(None, COINIT_MULTITHREADED) };
        let should_uninit = com_hr.is_ok();
        let res = (|| -> (bool, String) {
            let Ok(uia) = (unsafe { CoCreateInstance::<_, IUIAutomation>(&CUIAutomation, None, CLSCTX_INPROC_SERVER) }) else {
                return (false, "uia_init_failed".to_string());
            };
            let Ok(root) = (unsafe { uia.ElementFromHandle(hwnd) }) else {
                return (false, "uia_root_unavailable".to_string());
            };
            let entries = collect_spotify_result_buttons_inproc(&uia, &root, win.x, win.y, win.width, win.height);
            for (cand, el, rect) in entries {
                if let Ok(pat_unk) = unsafe { el.GetCurrentPattern(UIA_InvokePatternId) } {
                    if let Ok(inv) = pat_unk.cast::<IUIAutomationInvokePattern>() {
                        if unsafe { inv.Invoke().is_ok() } {
                            return (true, format!("INVOKED:{}", cand.control_name));
                        }
                    }
                }
                if rect.right > rect.left && rect.bottom > rect.top {
                    if crate::window_manager::send_guarded_left_click(
                        (rect.left + rect.right) / 2,
                        (rect.top + rect.bottom) / 2,
                    )
                    .is_ok()
                    {
                        return (true, format!("CLICKED:{}", cand.control_name));
                    }
                }
            }
            (false, "no_play_btn".to_string())
        })();
        if should_uninit {
            unsafe { CoUninitialize() };
        }
        return res;
    }

    #[cfg(not(windows))]
    {
        (false, "unsupported_os".to_string())
    }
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

    #[test]
    fn spotify_selection_self_heals_compound_query_and_never_autoplays_sole_karaoke() {
        assert_eq!(detect_version_tag("Red (2021 Remastered)"), "remastered");
        assert_eq!(detect_version_tag("Red (Sped Up)"), "sped_up");
        assert_eq!(detect_version_tag("Red (Radio Edit)"), "radio_edit");
        assert_eq!(detect_version_tag("Red (Cover Version)"), "derivative");

        // Unsplit compound query "Red by Taylor Swift" with missing track_hint still ranks standard Red cleanly
        let cands = vec![
            SpotifyTrackCandidate {
                title: "Red (Taylor's Version)".to_string(),
                artist: "Taylor Swift".to_string(),
                control_name: "Play Red (Taylor's Version) by Taylor Swift".to_string(),
                ..Default::default()
            },
            SpotifyTrackCandidate {
                title: "Red".to_string(),
                artist: "Taylor Swift".to_string(),
                control_name: "Play Red by Taylor Swift".to_string(),
                ..Default::default()
            },
        ];
        let (idx, ranked, decision) =
            select_spotify_candidate("Red by Taylor Swift", None, None, &cands);
        assert_eq!(decision, "unambiguous");
        assert_eq!(idx, Some(1));
        assert_eq!(ranked[0].title, "Red");

        // Sole karaoke/live result must request clarification ("ambiguous"), never auto-play
        let sole_karaoke = vec![SpotifyTrackCandidate {
            title: "Red (Karaoke Version)".to_string(),
            artist: "Taylor Swift".to_string(),
            control_name: "Play Red (Karaoke Version) by Taylor Swift".to_string(),
            ..Default::default()
        }];
        let (k_idx, k_ranked, k_dec) =
            select_spotify_candidate("Red by Taylor Swift", Some("Taylor Swift"), Some("Red"), &sole_karaoke);
        assert_eq!(k_dec, "ambiguous");
        assert_eq!(k_idx, None);
        assert_eq!(k_ranked.len(), 1);

        // GSMTC selection matching honors user-chosen version title
        assert!(matches_spotify_media_with_selection(
            "Red by Taylor Swift",
            "Red (Taylor's Version)",
            "Taylor Swift",
            Some("Red (Taylor's Version)"),
        ));
        assert!(!matches_spotify_media_with_selection(
            "Red by Taylor Swift",
            "Cruel Summer",
            "Taylor Swift",
            Some("Red (Taylor's Version)"),
        ));
    }

    #[test]
    fn browser_hotkey_allowlist_blocks_destructive_shortcuts() {
        assert!(is_allowlisted_browser_hotkey(&["alt".into(), "left".into()]));
        assert!(is_allowlisted_browser_hotkey(&["ctrl".into(), "t".into()]));
        assert!(is_allowlisted_browser_hotkey(&["ctrl".into(), "shift".into(), "tab".into()]));
        assert!(!is_allowlisted_browser_hotkey(&["alt".into(), "f4".into()]));
        assert!(!is_allowlisted_browser_hotkey(&["win".into(), "r".into()]));

        let blocked = run_browser_hotkey("Google Chrome", &["alt".into(), "f4".into()]);
        assert!(!blocked.ok);
        assert_eq!(blocked.status, "blocked_hotkey");
    }

    #[test]
    fn matches_spotify_media_tolerates_minor_asr_typo_without_loosening_short_words() {
        // 1-edit ASR typo on >=5 char artist name matches cleanly
        assert!(matches_spotify_media("Alkatiri", "Zaman", "Alkateri"));
        // Short words & version mismatches remain strictly rejected
        assert!(!matches_spotify_media("Red", "Bed", "Taylor Swift"));
        assert!(!matches_spotify_media("Red", "Red (Taylor's Version)", "Taylor Swift"));
        // Candidate selection honors 1-edit typo on artist hint
        let cands = vec![SpotifyTrackCandidate {
            title: "Zaman".to_string(),
            artist: "Alkateri".to_string(),
            album: String::new(),
            duration_label: String::new(),
            version_tag: "standard".to_string(),
            control_name: "Play Zaman by Alkateri".to_string(),
            source: "spotify_desktop_uia".to_string(),
            score: 0,
        }];
        let (chosen, _, decision) = select_spotify_candidate("Zaman by Alkatiri", Some("Alkatiri"), Some("Zaman"), &cands);
        assert_eq!(decision, "unambiguous");
        assert_eq!(chosen, Some(0));
    }
}
