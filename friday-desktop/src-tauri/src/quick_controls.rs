use serde::Serialize;
use std::process::Command;
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Mutex, OnceLock};
use std::time::{Duration, Instant};

#[cfg(windows)]
use std::os::windows::process::CommandExt;

#[cfg(windows)]
const CREATE_NO_WINDOW: u32 = 0x0800_0000;

struct QuickControlsCache {
    brightness_supported: bool,
    brightness: Option<u8>,
    brightness_probed: bool,
    wifi_available: bool,
    wifi_connected: bool,
    wifi_ssid: Option<String>,
    ethernet_connected: bool,
    ethernet_name: Option<String>,
    bluetooth_available: bool,
    bluetooth_enabled: bool,
    bluetooth_devices: Vec<String>,
    ethernet_profile: Option<String>,
    power_plan: String,
    power_plan_guid: String,
    power_plans: Vec<PowerPlanItem>,
    last_fast_refresh: Option<Instant>,
    last_slow_refresh: Option<Instant>,
}

impl Default for QuickControlsCache {
    fn default() -> Self {
        Self {
            brightness_supported: false,
            brightness: None,
            brightness_probed: false,
            wifi_available: false,
            wifi_connected: false,
            wifi_ssid: None,
            ethernet_connected: false,
            ethernet_name: None,
            bluetooth_available: false,
            bluetooth_enabled: false,
            bluetooth_devices: Vec::new(),
            ethernet_profile: None,
            power_plan: "Balanced".to_string(),
            power_plan_guid: String::new(),
            power_plans: Vec::new(),
            last_fast_refresh: None,
            last_slow_refresh: None,
        }
    }
}

static QC_CACHE: OnceLock<Mutex<QuickControlsCache>> = OnceLock::new();
static FAST_REFRESHING: AtomicBool = AtomicBool::new(false);
static SLOW_REFRESHING: AtomicBool = AtomicBool::new(false);

fn cache() -> &'static Mutex<QuickControlsCache> {
    QC_CACHE.get_or_init(|| Mutex::new(QuickControlsCache::default()))
}

fn trigger_fast_refresh_async() {
    if FAST_REFRESHING
        .compare_exchange(false, true, Ordering::SeqCst, Ordering::SeqCst)
        .is_err()
    {
        return;
    }
    std::thread::spawn(|| {
        let (wifi_available, wifi_connected, wifi_ssid) = query_wifi_state();
        let (ethernet_connected, ethernet_name) = query_ethernet_state();
        let (power_plan, power_plan_guid, power_plans) = query_power_plans();
        if let Ok(mut guard) = cache().lock() {
            guard.wifi_available = wifi_available;
            guard.wifi_connected = wifi_connected;
            guard.wifi_ssid = wifi_ssid;
            guard.ethernet_connected = ethernet_connected;
            guard.ethernet_name = ethernet_name;
            guard.power_plan = power_plan;
            guard.power_plan_guid = power_plan_guid;
            guard.power_plans = power_plans;
            guard.last_fast_refresh = Some(Instant::now());
        }
        FAST_REFRESHING.store(false, Ordering::SeqCst);
    });
}

fn trigger_slow_refresh_async() {
    if SLOW_REFRESHING
        .compare_exchange(false, true, Ordering::SeqCst, Ordering::SeqCst)
        .is_err()
    {
        return;
    }
    std::thread::spawn(|| {
        let should_probe_brightness = cache()
            .lock()
            .map(|g| !g.brightness_probed || g.brightness_supported)
            .unwrap_or(true);
        let brightness_res = if should_probe_brightness {
            Some(query_brightness())
        } else {
            None
        };
        let (bluetooth_available, bluetooth_enabled, bluetooth_devices, ethernet_profile) =
            query_bluetooth_and_profile_state();
        if let Ok(mut guard) = cache().lock() {
            if let Some((sup, val)) = brightness_res {
                guard.brightness_supported = sup;
                guard.brightness = val;
                guard.brightness_probed = true;
            }
            guard.bluetooth_available = bluetooth_available;
            guard.bluetooth_enabled = bluetooth_enabled;
            guard.bluetooth_devices = bluetooth_devices;
            guard.ethernet_profile = ethernet_profile;
            guard.last_slow_refresh = Some(Instant::now());
        }
        SLOW_REFRESHING.store(false, Ordering::SeqCst);
    });
}

/// Pre-warm Quick Controls cache on background threads at app startup so the first open is instant.
pub fn warm_cache_async() {
    trigger_fast_refresh_async();
    trigger_slow_refresh_async();
}

#[derive(Debug, Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct PowerPlanItem {
    pub guid: String,
    pub name: String,
    pub active: bool,
}

#[derive(Debug, Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct QuickControlsState {
    pub volume: u8,
    pub muted: bool,
    pub brightness_supported: bool,
    pub brightness: Option<u8>,
    pub wifi_available: bool,
    pub wifi_connected: bool,
    pub wifi_ssid: Option<String>,
    pub ethernet_connected: bool,
    pub ethernet_name: Option<String>,
    pub bluetooth_available: bool,
    pub bluetooth_enabled: bool,
    pub bluetooth_devices: Vec<String>,
    pub power_plan: String,
    pub power_plan_guid: String,
    pub power_plans: Vec<PowerPlanItem>,
    pub battery_present: bool,
    pub battery_percent: Option<u8>,
    pub ac_online: bool,
}

#[cfg(windows)]
fn run_hidden(program: &str, args: &[&str]) -> Option<String> {
    let out = Command::new(program)
        .args(args)
        .creation_flags(CREATE_NO_WINDOW)
        .output()
        .ok()?;
    if !out.status.success() {
        return None;
    }
    Some(String::from_utf8_lossy(&out.stdout).to_string())
}

pub fn query_brightness() -> (bool, Option<u8>) {
    #[cfg(windows)]
    {
        if let Some(out) = run_hidden(
            "powershell.exe",
            &[
                "-NoProfile",
                "-NonInteractive",
                "-Command",
                "(Get-CimInstance -Namespace root/WMI -ClassName WmiMonitorBrightness -ErrorAction SilentlyContinue | Select-Object -First 1).CurrentBrightness",
            ],
        ) {
            if let Ok(val) = out.trim().parse::<u8>() {
                return (true, Some(val.min(100)));
            }
        }
        (false, None)
    }
    #[cfg(not(windows))]
    {
        (false, None)
    }
}

pub fn set_display_brightness(level: u8) -> Result<u8, String> {
    #[cfg(windows)]
    {
        let clamped = level.min(100);
        let cmd = format!(
            "(Get-CimInstance -Namespace root/WMI -ClassName WmiMonitorBrightnessMethods -ErrorAction Stop | Select-Object -First 1) | Invoke-CimMethod -MethodName WmiSetBrightness -Arguments @{{Timeout=1;Brightness={}}} | Out-Null",
            clamped
        );
        run_hidden("powershell.exe", &["-NoProfile", "-NonInteractive", "-Command", &cmd])
            .ok_or_else(|| "Display does not expose WMI brightness control".to_string())?;
        if let Ok(mut guard) = cache().lock() {
            guard.brightness_supported = true;
            guard.brightness = Some(clamped);
            guard.brightness_probed = true;
        }
        Ok(clamped)
    }
    #[cfg(not(windows))]
    {
        Ok(level.min(100))
    }
}

fn query_wifi_state() -> (bool, bool, Option<String>) {
    #[cfg(windows)]
    {
        let Some(out) = run_hidden("netsh.exe", &["wlan", "show", "interfaces"]) else {
            return (false, false, None);
        };
        let lower = out.to_lowercase();
        if lower.contains("no wireless interface") {
            return (false, false, None);
        }
        let mut connected = false;
        let mut ssid: Option<String> = None;
        for line in out.lines() {
            let t = line.trim();
            if let Some((k, v)) = t.split_once(':') {
                let key = k.trim().to_lowercase();
                let val = v.trim();
                if key == "state" && val.eq_ignore_ascii_case("connected") {
                    connected = true;
                } else if key == "ssid" && !val.is_empty() {
                    ssid = Some(val.to_string());
                }
            }
        }
        (true, connected, if connected { ssid } else { None })
    }
    #[cfg(not(windows))]
    {
        (false, false, None)
    }
}

fn query_ethernet_state() -> (bool, Option<String>) {
    #[cfg(windows)]
    {
        let Some(out) = run_hidden("netsh.exe", &["interface", "show", "interface"]) else {
            return (false, None);
        };
        let mut fallback_connected: Option<String> = None;
        for line in out.lines() {
            let t = line.trim();
            if !t.starts_with("Enabled") {
                continue;
            }
            let parts: Vec<&str> = t.split_whitespace().collect();
            if parts.len() < 4 || !parts[1].eq_ignore_ascii_case("Connected") {
                continue;
            }
            let name = parts[3..].join(" ");
            let low = name.to_lowercase();
            // Skip virtual/VPN/loopback/wireless adapters
            if low.contains("vmware")
                || low.contains("vmnet")
                || low.contains("tailscale")
                || low.contains("virtualbox")
                || low.contains("vethernet")
                || low.contains("hyper-v")
                || low.contains("wireguard")
                || low.contains("zerotier")
                || low.contains("radmin")
                || low.contains("nord")
                || low.contains("bluetooth")
                || low.contains("wi-fi")
                || low.contains("wifi")
                || low.contains("wlan")
                || low.contains("loopback")
            {
                continue;
            }
            if low.contains("ethernet") || low.contains("lan") || low.contains("local area") {
                return (true, Some(name));
            }
            if fallback_connected.is_none() {
                fallback_connected = Some(name);
            }
        }
        if let Some(name) = fallback_connected {
            (true, Some(name))
        } else {
            (false, None)
        }
    }
    #[cfg(not(windows))]
    {
        (false, None)
    }
}

fn query_bluetooth_and_profile_state() -> (bool, bool, Vec<String>, Option<String>) {
    #[cfg(windows)]
    {
        let script = r#"
$btRadio = Get-PnpDevice -Class Bluetooth -ErrorAction SilentlyContinue | Where-Object { $_.FriendlyName -notmatch 'Enumerator|RFCOMM|Protocol' } | Select-Object -First 1
if ($btRadio) { Write-Output ("BT_STATUS:" + $btRadio.Status) } else { Write-Output "BT_STATUS:NONE" }
Get-PnpDevice -Class Bluetooth -Status OK -ErrorAction SilentlyContinue | Where-Object { $_.InstanceId -like 'BTHENUM\DEV_*' -or $_.InstanceId -like 'BTHLE\DEV_*' } | ForEach-Object {
  $c = (Get-PnpDeviceProperty -InstanceId $_.InstanceId -KeyName '{83DA6326-97A6-4088-9453-A1923F573B29} 15' -ErrorAction SilentlyContinue).Data
  if ($c -eq $true -and $_.FriendlyName) { Write-Output ("BT_DEV:" + $_.FriendlyName) }
}
Get-NetConnectionProfile -ErrorAction SilentlyContinue | Where-Object { $_.InterfaceAlias -notmatch 'Tailscale|VMware|VMnet|vEthernet|WireGuard|ZeroTier|Loopback|Bluetooth|Wi-Fi|WLAN' } | Select-Object -First 1 | ForEach-Object {
  if ($_.Name) { Write-Output ("ETH_PROFILE:" + $_.Name) }
}
"#;
        let Some(out) = run_hidden(
            "powershell.exe",
            &["-NoProfile", "-NonInteractive", "-Command", script],
        ) else {
            return (false, false, Vec::new(), None);
        };
        let mut bt_avail = false;
        let mut bt_enabled = false;
        let mut bt_devs: Vec<String> = Vec::new();
        let mut eth_profile: Option<String> = None;

        for line in out.lines() {
            let t = line.trim();
            if let Some(st) = t.strip_prefix("BT_STATUS:") {
                let s = st.trim().to_uppercase();
                if s != "NONE" && !s.is_empty() {
                    bt_avail = true;
                    bt_enabled = s == "OK";
                }
            } else if let Some(dev) = t.strip_prefix("BT_DEV:") {
                let name = dev.trim().to_string();
                if !name.is_empty() && !bt_devs.contains(&name) {
                    bt_devs.push(name);
                }
            } else if let Some(prof) = t.strip_prefix("ETH_PROFILE:") {
                let name = prof.trim().to_string();
                if !name.is_empty() {
                    eth_profile = Some(name);
                }
            }
        }
        (bt_avail, bt_enabled, bt_devs, eth_profile)
    }
    #[cfg(not(windows))]
    {
        (false, false, Vec::new(), None)
    }
}

fn query_power_plans() -> (String, String, Vec<PowerPlanItem>) {
    #[cfg(windows)]
    {
        let mut plans: Vec<PowerPlanItem> = Vec::new();
        let mut active_name = "Balanced".to_string();
        let mut active_guid = "381b4222-f694-41f0-9685-ff5bb260df2e".to_string();

        if let Some(out) = run_hidden("powercfg.exe", &["/list"]) {
            for line in out.lines() {
                let t = line.trim();
                let Some(rest) = t.strip_prefix("Power Scheme GUID:") else {
                    continue;
                };
                let rest = rest.trim();
                let Some(guid) = rest.split_whitespace().next() else {
                    continue;
                };
                if guid.len() < 32 {
                    continue;
                }
                let active = rest.trim_end().ends_with('*');
                let name = if let (Some(open), Some(close)) = (rest.find('('), rest.rfind(')')) {
                    if close > open {
                        rest[open + 1..close].trim().to_string()
                    } else {
                        "Power Plan".to_string()
                    }
                } else {
                    "Power Plan".to_string()
                };
                if active {
                    active_name = name.clone();
                    active_guid = guid.to_string();
                }
                plans.push(PowerPlanItem {
                    guid: guid.to_string(),
                    name,
                    active,
                });
            }
        }
        (active_name, active_guid, plans)
    }
    #[cfg(not(windows))]
    {
        (
            "Balanced".to_string(),
            "381b4222-f694-41f0-9685-ff5bb260df2e".to_string(),
            Vec::new(),
        )
    }
}

pub fn set_power_plan(plan: &str) -> Result<String, String> {
    #[cfg(windows)]
    {
        let trimmed = plan.trim();
        let is_guid = trimmed.len() == 36 && trimmed.chars().filter(|&c| c == '-').count() == 4;
        let guid = if is_guid {
            trimmed
        } else {
            match trimmed.to_lowercase().as_str() {
                "saver" | "power saver" => "a1841308-3541-4fab-bc81-f71556f20b4a",
                "performance" | "high performance" => "8c5e7fda-e8bf-4a96-9a85-a6e23a8c635c",
                _ => "381b4222-f694-41f0-9685-ff5bb260df2e",
            }
        };
        run_hidden("powercfg.exe", &["/setactive", guid])
            .ok_or_else(|| format!("Power plan '{}' not available on this PC", trimmed))?;
        let (active_name, active_guid, plans) = query_power_plans();
        if let Ok(mut guard) = cache().lock() {
            guard.power_plan = active_name.clone();
            guard.power_plan_guid = active_guid;
            guard.power_plans = plans;
            guard.last_fast_refresh = Some(Instant::now());
        }
        Ok(active_name)
    }
    #[cfg(not(windows))]
    {
        Ok(plan.to_string())
    }
}

pub fn open_windows_settings_uri(uri: &str) -> Result<(), String> {
    if !uri.starts_with("ms-settings:") {
        return Err("Only ms-settings: URIs are permitted".to_string());
    }
    #[cfg(windows)]
    {
        Command::new("cmd.exe")
            .args(["/C", "start", "", uri])
            .creation_flags(CREATE_NO_WINDOW)
            .spawn()
            .map_err(|e| e.to_string())?;
        Ok(())
    }
    #[cfg(not(windows))]
    {
        let _ = uri;
        Ok(())
    }
}

pub fn query_quick_controls_state() -> QuickControlsState {
    // Instant Win32 C API reads (< 0.5ms, zero subprocesses)
    let (volume, muted) = crate::win_native::get_master_volume().unwrap_or((50, false));
    let (ac_online, battery_percent) = crate::win_native::get_power_hud_state().unwrap_or((true, None));
    let battery_present = battery_percent.is_some();

    let (need_fast, need_slow, snap) = {
        let guard = cache().lock().unwrap();
        let need_fast = guard
            .last_fast_refresh
            .map(|t| t.elapsed() >= Duration::from_secs(15))
            .unwrap_or(true);
        let need_slow = guard
            .last_slow_refresh
            .map(|t| t.elapsed() >= Duration::from_secs(60))
            .unwrap_or(true);
        let resolved_eth_name = match (&guard.ethernet_profile, &guard.ethernet_name) {
            (Some(prof), Some(iface)) if !prof.eq_ignore_ascii_case(iface) => {
                Some(format!("{prof} · {iface}"))
            }
            (Some(prof), _) => Some(prof.clone()),
            (None, iface) => iface.clone(),
        };
        let snap = QuickControlsState {
            volume,
            muted,
            brightness_supported: guard.brightness_supported,
            brightness: guard.brightness,
            wifi_available: guard.wifi_available,
            wifi_connected: guard.wifi_connected,
            wifi_ssid: guard.wifi_ssid.clone(),
            ethernet_connected: guard.ethernet_connected,
            ethernet_name: resolved_eth_name,
            bluetooth_available: guard.bluetooth_available,
            bluetooth_enabled: guard.bluetooth_enabled,
            bluetooth_devices: guard.bluetooth_devices.clone(),
            power_plan: guard.power_plan.clone(),
            power_plan_guid: guard.power_plan_guid.clone(),
            power_plans: guard.power_plans.clone(),
            battery_present,
            battery_percent,
            ac_online,
        };
        (need_fast, need_slow, snap)
    };

    if need_fast {
        trigger_fast_refresh_async();
    }
    if need_slow {
        trigger_slow_refresh_async();
    }

    snap
}
