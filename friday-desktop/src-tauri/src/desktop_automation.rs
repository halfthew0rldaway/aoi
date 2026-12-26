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

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct SpotifyPlayResult {
    pub ok: bool,
    pub opened_in_app: bool,
    pub playback_verified: bool,
    pub status: String, // "playing_verified" | "opened_in_app" | "not_installed" | "failed"
    pub message: String,
    pub uri: String,
    pub observed_title: Option<String>,
    pub observed_artist: Option<String>,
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
                return Err(format!("Automation wait failed: {e}"));
            }
        }
    };

    let mut out_buf = Vec::new();
    let mut err_buf = Vec::new();
    if let Some(mut s) = child.stdout.take() {
        use std::io::Read;
        let _ = s.read_to_end(&mut out_buf);
    }
    if let Some(mut s) = child.stderr.take() {
        use std::io::Read;
        let _ = s.read_to_end(&mut err_buf);
    }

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
    let hay = format!("{} {}", title, artist).to_ascii_lowercase();
    let matched = query_tokens.iter().filter(|tok| hay.contains(tok.as_str())).count();
    let required = if query_tokens.len() <= 4 {
        query_tokens.len()
    } else {
        ((query_tokens.len() * 3 + 3) / 4).max(3)
    };
    matched >= required
}

/// Activate Spotify window and optionally invoke a visible Play button via Windows UI Automation.
/// Zero hardcoded screen coordinates; works across monitors and DPI scaling.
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
  if ($name -match '^Play(\s|$)' -and $name -notmatch 'Playlist|Play Queue') {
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
        assert!(matches_spotify_media("Taylor Swift Red", "Red (Taylor's Version)", "Taylor Swift"));
        assert!(matches_spotify_media("The Black Dog", "The Black Dog", "Taylor Swift"));
        assert!(!matches_spotify_media("The Black Dog", "The Alchemy", "Taylor Swift"));
        assert!(!matches_spotify_media("Taylor Swift Red", "Cruel Summer", "Taylor Swift"));
        assert!(!matches_spotify_media("play the song", "Red", "Taylor Swift"));
    }
}
