use serde::{Deserialize, Serialize};
use std::fs;
use std::path::PathBuf;
use std::process::Command;
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Arc, Mutex};
use std::time::{Duration, Instant, SystemTime, UNIX_EPOCH};
use sysinfo::{
    Components, CpuRefreshKind, Disks, MemoryRefreshKind, Networks, RefreshKind, System,
};

#[derive(Debug, Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct DiskMetric {
    pub mount: String,
    pub used_gb: f32,
    pub total_gb: f32,
    pub percent: f32,
}

#[derive(Debug, Clone, Serialize, Default)]
#[serde(rename_all = "camelCase")]
pub struct GpuMetric {
    pub available: bool,
    pub name: String,
    pub utilization_percent: Option<f32>,
    pub memory_used_mb: Option<u32>,
    pub memory_free_mb: Option<u32>,
    pub memory_total_mb: Option<u32>,
    pub temperature_c: Option<f32>,
    pub clock_mhz: Option<u32>,
    pub power_draw_w: Option<f32>,
    pub power_limit_w: Option<f32>,
    pub fan_speed_pct: Option<u8>,
    pub thermal_slowdown: bool,
}

#[derive(Debug, Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct BatteryMetric {
    pub present: bool,
    pub percent: Option<u8>,
    pub charging: bool,
    pub status_label: String,
}

#[derive(Debug, Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct LocalDeviceMetrics {
    pub device_name: String,
    pub os_name: String,
    pub cpu_brand: String,
    pub cpu_percent: f32,
    pub cpu_freq_mhz: Option<u64>,
    pub cpu_temp_c: Option<f32>,
    pub ram_used_gb: f32,
    pub ram_total_gb: f32,
    pub ram_percent: f32,
    pub fps: Option<f32>,
    pub frametime_ms: Option<f32>,
    pub fps_provider: String,
    pub gpu: GpuMetric,
    pub disks: Vec<DiskMetric>,
    pub battery: BatteryMetric,
    pub network_online: bool,
    pub net_rx_kbps: f32,
    pub net_tx_kbps: f32,
    pub fullscreen_active: bool,
}

pub struct DeviceMonitor {
    sys: Arc<Mutex<System>>,
    networks: Arc<Mutex<Networks>>,
    last_net_poll: Arc<Mutex<Instant>>,
    device_name: String,
    os_name: String,
    cpu_brand: String,
    disks_cache: Arc<Mutex<(Option<Instant>, Vec<DiskMetric>)>>,
    disks_refreshing: Arc<AtomicBool>,
    temp_cache: Arc<Mutex<(Option<Instant>, Option<f32>)>>,
    temp_refreshing: Arc<AtomicBool>,
    gpu_cache: Arc<Mutex<(Option<Instant>, GpuMetric)>>,
    gpu_refreshing: Arc<AtomicBool>,
    snapshot_cache: Arc<Mutex<(Option<Instant>, LocalDeviceMetrics)>>,
    snapshot_refreshing: Arc<AtomicBool>,
}

impl DeviceMonitor {
    pub fn new() -> Self {
        let mut sys = System::new_with_specifics(
            RefreshKind::nothing()
                .with_cpu(CpuRefreshKind::everything())
                .with_memory(MemoryRefreshKind::everything()),
        );
        sys.refresh_cpu_usage();
        sys.refresh_memory();
        let device_name = System::host_name().unwrap_or_else(|| "This PC".to_string());
        let os_name = format!(
            "{} {}",
            System::name().unwrap_or_else(|| "Windows".to_string()),
            System::os_version().unwrap_or_default()
        )
        .trim()
        .to_string();
        let cpu_brand = sys
            .cpus()
            .first()
            .map(|c| c.brand().trim().to_string())
            .filter(|s| !s.is_empty())
            .unwrap_or_else(|| "CPU".to_string());

        let ram_total_gb = (sys.total_memory() as f32) / (1024.0 * 1024.0 * 1024.0);
        let ram_used_gb = (sys.used_memory() as f32) / (1024.0 * 1024.0 * 1024.0);
        let ram_percent = if ram_total_gb > 0.0 {
            ((ram_used_gb / ram_total_gb) * 100.0).clamp(0.0, 100.0)
        } else {
            0.0
        };
        let initial_gpu = GpuMetric {
            name: "Unavailable".to_string(),
            ..Default::default()
        };
        let initial_snapshot = LocalDeviceMetrics {
            device_name: device_name.clone(),
            os_name: os_name.clone(),
            cpu_brand: cpu_brand.clone(),
            cpu_percent: 0.0,
            cpu_freq_mhz: None,
            cpu_temp_c: None,
            ram_used_gb,
            ram_total_gb,
            ram_percent,
            fps: None,
            frametime_ms: None,
            fps_provider: "unavailable".to_string(),
            gpu: initial_gpu.clone(),
            disks: Vec::new(),
            battery: sample_battery(),
            network_online: true,
            net_rx_kbps: 0.0,
            net_tx_kbps: 0.0,
            fullscreen_active: false,
        };

        let monitor = Self {
            sys: Arc::new(Mutex::new(sys)),
            networks: Arc::new(Mutex::new(Networks::new_with_refreshed_list())),
            last_net_poll: Arc::new(Mutex::new(Instant::now())),
            device_name,
            os_name,
            cpu_brand,
            disks_cache: Arc::new(Mutex::new((None, Vec::new()))),
            disks_refreshing: Arc::new(AtomicBool::new(false)),
            temp_cache: Arc::new(Mutex::new((None, None))),
            temp_refreshing: Arc::new(AtomicBool::new(false)),
            gpu_cache: Arc::new(Mutex::new((None, initial_gpu))),
            gpu_refreshing: Arc::new(AtomicBool::new(false)),
            snapshot_cache: Arc::new(Mutex::new((None, initial_snapshot))),
            snapshot_refreshing: Arc::new(AtomicBool::new(false)),
        };

        // Pre-warm ALL hardware caches (CPU delta, disks, GPU, thermal) in background on startup
        monitor.trigger_disks_refresh_async();
        monitor.trigger_gpu_refresh_async();
        monitor.trigger_temp_refresh_async();
        monitor.trigger_snapshot_refresh_async(true);
        monitor
    }

    fn trigger_disks_refresh_async(&self) {
        if self
            .disks_refreshing
            .compare_exchange(false, true, Ordering::SeqCst, Ordering::SeqCst)
            .is_err()
        {
            return;
        }
        let cache = Arc::clone(&self.disks_cache);
        let flag = Arc::clone(&self.disks_refreshing);
        std::thread::spawn(move || {
            let disks_list = Disks::new_with_refreshed_list();
            let mut disks: Vec<DiskMetric> = disks_list
                .iter()
                .filter(|d| d.total_space() > 1024 * 1024 * 1024)
                .map(|d| {
                    let total_gb = (d.total_space() as f32) / (1024.0 * 1024.0 * 1024.0);
                    let avail_gb = (d.available_space() as f32) / (1024.0 * 1024.0 * 1024.0);
                    let used_gb = (total_gb - avail_gb).max(0.0);
                    let percent = if total_gb > 0.0 {
                        ((used_gb / total_gb) * 100.0).clamp(0.0, 100.0)
                    } else {
                        0.0
                    };
                    DiskMetric {
                        mount: d.mount_point().to_string_lossy().to_string(),
                        used_gb,
                        total_gb,
                        percent,
                    }
                })
                .collect();
            disks.sort_by(|a, b| a.mount.cmp(&b.mount));
            disks.dedup_by(|a, b| a.mount == b.mount);
            if let Ok(mut guard) = cache.lock() {
                *guard = (Some(Instant::now()), disks);
            }
            flag.store(false, Ordering::SeqCst);
        });
    }

    fn trigger_temp_refresh_async(&self) {
        if self
            .temp_refreshing
            .compare_exchange(false, true, Ordering::SeqCst, Ordering::SeqCst)
            .is_err()
        {
            return;
        }
        let cache = Arc::clone(&self.temp_cache);
        let flag = Arc::clone(&self.temp_refreshing);
        std::thread::spawn(move || {
            let components = Components::new_with_refreshed_list();
            let cpu_temp_c = components
                .iter()
                .find(|c| {
                    let l = c.label().to_lowercase();
                    l.contains("cpu") || l.contains("package") || l.contains("core")
                })
                .and_then(|c| c.temperature())
                .filter(|t| *t > 5.0 && *t < 125.0);
            if let Ok(mut guard) = cache.lock() {
                *guard = (Some(Instant::now()), cpu_temp_c);
            }
            flag.store(false, Ordering::SeqCst);
        });
    }

    fn trigger_gpu_refresh_async(&self) {
        if self
            .gpu_refreshing
            .compare_exchange(false, true, Ordering::SeqCst, Ordering::SeqCst)
            .is_err()
        {
            return;
        }
        let cache = Arc::clone(&self.gpu_cache);
        let flag = Arc::clone(&self.gpu_refreshing);
        std::thread::spawn(move || {
            let fresh = query_nvidia_gpu();
            if let Ok(mut guard) = cache.lock() {
                *guard = (Some(Instant::now()), fresh);
            }
            flag.store(false, Ordering::SeqCst);
        });
    }

    fn trigger_snapshot_refresh_async(&self, initial_warmup: bool) {
        if self
            .snapshot_refreshing
            .compare_exchange(false, true, Ordering::SeqCst, Ordering::SeqCst)
            .is_err()
        {
            return;
        }
        let sys_arc = Arc::clone(&self.sys);
        let nets_arc = Arc::clone(&self.networks);
        let last_net_arc = Arc::clone(&self.last_net_poll);
        let disks_arc = Arc::clone(&self.disks_cache);
        let temp_arc = Arc::clone(&self.temp_cache);
        let gpu_arc = Arc::clone(&self.gpu_cache);
        let snap_arc = Arc::clone(&self.snapshot_cache);
        let flag = Arc::clone(&self.snapshot_refreshing);
        let device_name = self.device_name.clone();
        let os_name = self.os_name.clone();
        let cpu_brand = self.cpu_brand.clone();

        std::thread::spawn(move || {
            if initial_warmup {
                std::thread::sleep(Duration::from_millis(280));
            }
            let (cpu_percent, cpu_freq_mhz, ram_used_gb, ram_total_gb, ram_percent) = {
                let mut sys = sys_arc.lock().unwrap();
                sys.refresh_cpu_usage();
                sys.refresh_memory();
                let cpu_percent = sys.global_cpu_usage().clamp(0.0, 100.0);
                let freqs: Vec<u64> = sys
                    .cpus()
                    .iter()
                    .map(|c| c.frequency())
                    .filter(|f| *f > 0)
                    .collect();
                let cpu_freq_mhz = if freqs.is_empty() {
                    None
                } else {
                    Some(freqs.iter().sum::<u64>() / (freqs.len() as u64))
                };
                let ram_total_gb = (sys.total_memory() as f32) / (1024.0 * 1024.0 * 1024.0);
                let ram_used_gb = (sys.used_memory() as f32) / (1024.0 * 1024.0 * 1024.0);
                let ram_percent = if ram_total_gb > 0.0 {
                    ((ram_used_gb / ram_total_gb) * 100.0).clamp(0.0, 100.0)
                } else {
                    0.0
                };
                (cpu_percent, cpu_freq_mhz, ram_used_gb, ram_total_gb, ram_percent)
            };

            let (network_online, net_rx_kbps, net_tx_kbps) = {
                let mut nets = nets_arc.lock().unwrap();
                let mut last_ts = last_net_arc.lock().unwrap();
                let elapsed = last_ts.elapsed().as_secs_f32().max(0.25);
                nets.refresh(false);
                *last_ts = Instant::now();

                let mut online = false;
                let mut rx_bytes: u64 = 0;
                let mut tx_bytes: u64 = 0;
                for (name, data) in nets.iter() {
                    let n = name.to_lowercase();
                    if n.contains("loopback") {
                        continue;
                    }
                    online = true;
                    rx_bytes = rx_bytes.saturating_add(data.received());
                    tx_bytes = tx_bytes.saturating_add(data.transmitted());
                }
                (
                    online,
                    (rx_bytes as f32 / 1024.0) / elapsed,
                    (tx_bytes as f32 / 1024.0) / elapsed,
                )
            };

            let cpu_temp_c = temp_arc.lock().unwrap().1;
            let disks = disks_arc.lock().unwrap().1.clone();
            let gpu = gpu_arc.lock().unwrap().1.clone();
            let battery = sample_battery();

            let fresh = LocalDeviceMetrics {
                device_name,
                os_name,
                cpu_brand,
                cpu_percent,
                cpu_freq_mhz,
                cpu_temp_c,
                ram_used_gb,
                ram_total_gb,
                ram_percent,
                fps: None,
                frametime_ms: None,
                fps_provider: "unavailable".to_string(),
                gpu,
                disks,
                battery,
                network_online,
                net_rx_kbps,
                net_tx_kbps,
                fullscreen_active: false,
            };
            if let Ok(mut guard) = snap_arc.lock() {
                *guard = (Some(Instant::now()), fresh);
            }
            flag.store(false, Ordering::SeqCst);
        });
    }

    /// Instant (< 0.1ms) non-blocking hardware snapshot with adaptive background TTL refreshes:
    /// - High demand (Device tab open or active Gaming): CPU/RAM/Net 2.5s, GPU 10s, Disks 60s
    /// - Idle desktop: CPU/RAM/Net 10s, GPU (`nvidia-smi`) 45s (78% fewer subprocesses!), Disks 90s
    pub fn sample(&self, fullscreen_active: bool) -> LocalDeviceMetrics {
        self.sample_adaptive(fullscreen_active, fullscreen_active)
    }

    pub fn sample_adaptive(&self, fullscreen_active: bool, high_demand: bool) -> LocalDeviceMetrics {
        let active = fullscreen_active || high_demand;
        let snap_ttl = if active {
            Duration::from_millis(2400)
        } else {
            Duration::from_secs(10)
        };
        let gpu_ttl = if active {
            Duration::from_secs(10)
        } else {
            Duration::from_secs(45)
        };
        let disk_ttl = if active {
            Duration::from_secs(60)
        } else {
            Duration::from_secs(90)
        };

        let (need_snap, mut snap) = {
            let guard = self.snapshot_cache.lock().unwrap();
            let stale = guard.0.map(|t| t.elapsed() >= snap_ttl).unwrap_or(true);
            (stale, guard.1.clone())
        };

        // Always overlay latest background disks/GPU/temp caches into the returned snapshot
        snap.disks = self.disks_cache.lock().unwrap().1.clone();
        snap.gpu = self.gpu_cache.lock().unwrap().1.clone();
        snap.cpu_temp_c = self.temp_cache.lock().unwrap().1;
        snap.fullscreen_active = fullscreen_active;

        if need_snap {
            self.trigger_snapshot_refresh_async(false);
        }

        let need_disks = self
            .disks_cache
            .lock()
            .unwrap()
            .0
            .map(|t| t.elapsed() >= disk_ttl)
            .unwrap_or(true);
        if need_disks {
            self.trigger_disks_refresh_async();
        }

        let need_gpu = self
            .gpu_cache
            .lock()
            .unwrap()
            .0
            .map(|t| t.elapsed() >= gpu_ttl)
            .unwrap_or(true);
        if need_gpu {
            self.trigger_gpu_refresh_async();
        }

        let need_temp = {
            let (ts, val) = *self.temp_cache.lock().unwrap();
            let ttl = if val.is_some() {
                if active { Duration::from_secs(30) } else { Duration::from_secs(60) }
            } else {
                Duration::from_secs(180)
            };
            ts.map(|t| t.elapsed() >= ttl).unwrap_or(true)
        };
        if need_temp {
            self.trigger_temp_refresh_async();
        }

        snap
    }
}

fn query_nvidia_gpu() -> GpuMetric {
    let mut cmd = Command::new("nvidia-smi");
    cmd.args([
        "--query-gpu=name,utilization.gpu,memory.used,memory.free,memory.total,temperature.gpu,power.draw,power.limit,fan.speed,clocks_event_reasons.hw_thermal_slowdown,clocks_event_reasons.sw_thermal_slowdown,clocks.gr",
        "--format=csv,noheader,nounits",
    ]);
    #[cfg(windows)]
    {
        use std::os::windows::process::CommandExt;
        const CREATE_NO_WINDOW: u32 = 0x0800_0000;
        cmd.creation_flags(CREATE_NO_WINDOW);
    }
    if let Ok(out) = cmd.output() {
        if out.status.success() {
            let line = String::from_utf8_lossy(&out.stdout)
                .lines()
                .next()
                .unwrap_or("")
                .trim()
                .to_string();
            let parts: Vec<&str> = line.split(',').map(|s| s.trim()).collect();
            if parts.len() >= 6 {
                let hw_throt = parts
                    .get(9)
                    .map(|s| s.eq_ignore_ascii_case("active"))
                    .unwrap_or(false);
                let sw_throt = parts
                    .get(10)
                    .map(|s| s.eq_ignore_ascii_case("active"))
                    .unwrap_or(false);
                return GpuMetric {
                    available: true,
                    name: parts[0].to_string(),
                    utilization_percent: parts[1].parse::<f32>().ok(),
                    memory_used_mb: parts[2].parse::<u32>().ok(),
                    memory_free_mb: parts[3].parse::<u32>().ok(),
                    memory_total_mb: parts[4].parse::<u32>().ok(),
                    temperature_c: parts[5].parse::<f32>().ok(),
                    clock_mhz: parts.get(11).and_then(|s| s.parse::<u32>().ok()),
                    power_draw_w: parts.get(6).and_then(|s| s.parse::<f32>().ok()),
                    power_limit_w: parts.get(7).and_then(|s| s.parse::<f32>().ok()),
                    fan_speed_pct: parts.get(8).and_then(|s| s.parse::<u8>().ok()),
                    thermal_slowdown: hw_throt || sw_throt,
                };
            }
        }
    }
    GpuMetric {
        name: "Unavailable".to_string(),
        ..Default::default()
    }
}

fn sample_battery() -> BatteryMetric {
    #[cfg(windows)]
    unsafe {
        use windows::Win32::System::Power::{GetSystemPowerStatus, SYSTEM_POWER_STATUS};
        let mut status = SYSTEM_POWER_STATUS::default();
        if GetSystemPowerStatus(&mut status).is_ok() {
            // 128 = no system battery (desktop PC)
            if status.BatteryFlag == 128 || status.BatteryLifePercent == 255 {
                return BatteryMetric {
                    present: false,
                    percent: None,
                    charging: true,
                    status_label: "Desktop AC".to_string(),
                };
            }
            let charging = status.ACLineStatus == 1;
            return BatteryMetric {
                present: true,
                percent: Some(status.BatteryLifePercent.min(100)),
                charging,
                status_label: if charging {
                    format!("{}% · Charging", status.BatteryLifePercent.min(100))
                } else {
                    format!("{}% · Battery", status.BatteryLifePercent.min(100))
                },
            };
        }
    }
    BatteryMetric {
        present: false,
        percent: None,
        charging: true,
        status_label: "AC Power".to_string(),
    }
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct GamingSessionSummary {
    pub id: String,
    pub exe: String,
    pub display_name: String,
    pub start_sec: u64,
    pub end_sec: u64,
    pub duration_sec: u64,
    pub sample_count: u32,
    pub avg_cpu_pct: f32,
    pub max_cpu_pct: f32,
    pub avg_gpu_pct: Option<f32>,
    pub max_gpu_pct: Option<f32>,
    pub max_gpu_temp_c: Option<f32>,
    pub max_vram_mb: Option<u32>,
    pub max_ram_pct: f32,
}

#[derive(Debug, Clone)]
struct ActiveGamingAccum {
    exe: String,
    display_name: String,
    start_sec: u64,
    last_sample_sec: u64,
    samples: u32,
    sum_cpu: f64,
    max_cpu: f32,
    gpu_samples: u32,
    sum_gpu: f64,
    max_gpu: Option<f32>,
    max_gpu_temp: Option<f32>,
    max_vram_mb: Option<u32>,
    max_ram: f32,
}

const MAX_GAMING_SESSIONS: usize = 40;

fn gaming_sessions_path() -> PathBuf {
    #[cfg(windows)]
    let base = std::env::var("APPDATA")
        .map(PathBuf::from)
        .unwrap_or_else(|_| PathBuf::from("."));
    #[cfg(not(windows))]
    let base = std::env::var("HOME")
        .map(|h| PathBuf::from(h).join(".config"))
        .unwrap_or_else(|_| PathBuf::from("."));
    base.join("friday-desktop").join("gaming_sessions.json")
}

fn unix_now_sec() -> u64 {
    SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map(|d| d.as_secs())
        .unwrap_or(0)
}

/// Low-overhead gaming telemetry session aggregator (kept separate from activity_tracker.db).
pub struct GamingSessionTracker {
    active: Mutex<Option<ActiveGamingAccum>>,
    history: Mutex<Vec<GamingSessionSummary>>,
    path: PathBuf,
}

impl GamingSessionTracker {
    pub fn new() -> Self {
        Self::with_path(gaming_sessions_path())
    }

    pub fn with_path(path: PathBuf) -> Self {
        let history = fs::read_to_string(&path)
            .ok()
            .and_then(|raw| serde_json::from_str::<Vec<GamingSessionSummary>>(&raw).ok())
            .unwrap_or_default();
        Self {
            active: Mutex::new(None),
            history: Mutex::new(history),
            path,
        }
    }

    pub fn tick(
        &self,
        gaming_active: bool,
        exe: &str,
        display_name: &str,
        metrics: &LocalDeviceMetrics,
        interval_sec: u32,
    ) {
        let now = unix_now_sec();
        let min_gap = (interval_sec.clamp(5, 120)) as u64;
        let mut active = self.active.lock().unwrap();

        if !gaming_active || exe.trim().is_empty() {
            if let Some(prev) = active.take() {
                drop(active);
                self.finalize(prev, now);
            }
            return;
        }

        let norm_exe = exe.trim().to_ascii_lowercase();
        let switching = active
            .as_ref()
            .map(|a| a.exe != norm_exe)
            .unwrap_or(false);
        if switching {
            if let Some(prev) = active.take() {
                self.finalize(prev, now);
            }
        }

        if let Some(cur) = active.as_mut() {
            if now.saturating_sub(cur.last_sample_sec) < min_gap {
                return;
            }
            cur.last_sample_sec = now;
            cur.samples += 1;
            cur.sum_cpu += metrics.cpu_percent as f64;
            cur.max_cpu = cur.max_cpu.max(metrics.cpu_percent);
            cur.max_ram = cur.max_ram.max(metrics.ram_percent);
            if let Some(g) = metrics.gpu.utilization_percent {
                cur.gpu_samples += 1;
                cur.sum_gpu += g as f64;
                cur.max_gpu = Some(cur.max_gpu.map(|m| m.max(g)).unwrap_or(g));
            }
            if let Some(t) = metrics.gpu.temperature_c {
                cur.max_gpu_temp = Some(cur.max_gpu_temp.map(|m| m.max(t)).unwrap_or(t));
            }
            if let Some(v) = metrics.gpu.memory_used_mb {
                cur.max_vram_mb = Some(cur.max_vram_mb.map(|m| m.max(v)).unwrap_or(v));
            }
        } else {
            *active = Some(ActiveGamingAccum {
                exe: norm_exe,
                display_name: if display_name.trim().is_empty() {
                    exe.to_string()
                } else {
                    display_name.to_string()
                },
                start_sec: now,
                last_sample_sec: now,
                samples: 1,
                sum_cpu: metrics.cpu_percent as f64,
                max_cpu: metrics.cpu_percent,
                gpu_samples: u32::from(metrics.gpu.utilization_percent.is_some()),
                sum_gpu: metrics.gpu.utilization_percent.unwrap_or(0.0) as f64,
                max_gpu: metrics.gpu.utilization_percent,
                max_gpu_temp: metrics.gpu.temperature_c,
                max_vram_mb: metrics.gpu.memory_used_mb,
                max_ram: metrics.ram_percent,
            });
        }
    }

    fn finalize(&self, acc: ActiveGamingAccum, end_sec: u64) {
        let dur = end_sec.saturating_sub(acc.start_sec);
        if dur < 10 && acc.samples < 2 {
            return;
        }
        let summary = GamingSessionSummary {
            id: format!("gs-{}-{}", acc.start_sec, acc.exe.replace(|c: char| !c.is_alphanumeric(), "")),
            exe: acc.exe,
            display_name: acc.display_name,
            start_sec: acc.start_sec,
            end_sec,
            duration_sec: dur,
            sample_count: acc.samples,
            avg_cpu_pct: ((acc.sum_cpu / acc.samples.max(1) as f64) * 10.0).round() as f32 / 10.0,
            max_cpu_pct: acc.max_cpu,
            avg_gpu_pct: if acc.gpu_samples > 0 {
                Some(((acc.sum_gpu / acc.gpu_samples as f64) * 10.0).round() as f32 / 10.0)
            } else {
                None
            },
            max_gpu_pct: acc.max_gpu,
            max_gpu_temp_c: acc.max_gpu_temp,
            max_vram_mb: acc.max_vram_mb,
            max_ram_pct: acc.max_ram,
        };
        let mut hist = self.history.lock().unwrap();
        hist.insert(0, summary);
        if hist.len() > MAX_GAMING_SESSIONS {
            hist.truncate(MAX_GAMING_SESSIONS);
        }
        if let Some(parent) = self.path.parent() {
            let _ = fs::create_dir_all(parent);
        }
        if let Ok(json) = serde_json::to_string_pretty(&*hist) {
            let _ = fs::write(&self.path, json);
        }
    }

    pub fn list(&self) -> Vec<GamingSessionSummary> {
        self.history.lock().unwrap().clone()
    }

    pub fn clear(&self) -> Vec<GamingSessionSummary> {
        let mut hist = self.history.lock().unwrap();
        hist.clear();
        let _ = fs::remove_file(&self.path);
        Vec::new()
    }
}

#[cfg(test)]
mod gaming_tests {
    use super::{BatteryMetric, GamingSessionTracker, GpuMetric, LocalDeviceMetrics};

    fn sample_metrics(cpu: f32, gpu: Option<f32>, temp: Option<f32>, vram: Option<u32>, ram: f32) -> LocalDeviceMetrics {
        LocalDeviceMetrics {
            device_name: "PC".into(),
            os_name: "Win".into(),
            cpu_brand: "CPU".into(),
            cpu_percent: cpu,
            cpu_freq_mhz: Some(4200),
            cpu_temp_c: None,
            ram_used_gb: 16.0,
            ram_total_gb: 32.0,
            ram_percent: ram,
            fps: None,
            frametime_ms: None,
            fps_provider: "unavailable".into(),
            gpu: GpuMetric {
                available: gpu.is_some(),
                name: "RTX 2060".into(),
                utilization_percent: gpu,
                memory_used_mb: vram,
                temperature_c: temp,
                clock_mhz: Some(1680),
                ..Default::default()
            },
            disks: vec![],
            battery: BatteryMetric {
                present: false,
                percent: None,
                charging: true,
                status_label: "AC".into(),
            },
            network_online: true,
            net_rx_kbps: 0.0,
            net_tx_kbps: 0.0,
            fullscreen_active: true,
        }
    }

    #[test]
    fn records_and_clears_honest_gaming_sessions() {
        let path = std::env::temp_dir().join(format!("friday_gs_test_{}.json", std::process::id()));
        let _ = std::fs::remove_file(&path);
        let tr = GamingSessionTracker::with_path(path.clone());
        let m1 = sample_metrics(42.0, Some(80.0), Some(68.0), Some(3800), 60.0);
        let m2 = sample_metrics(58.0, None, None, None, 64.0);
        tr.tick(true, "valorant.exe", "VALORANT", &m1, 5);
        // Simulate second sample by directly finalizing via game switch + checking non-fabricated None handling
        if let Some(a) = tr.active.lock().unwrap().as_mut() {
            a.last_sample_sec = a.last_sample_sec.saturating_sub(10);
            a.start_sec = a.start_sec.saturating_sub(12);
        }
        tr.tick(true, "valorant.exe", "VALORANT", &m2, 5);
        tr.tick(false, "", "", &m2, 5);
        let list = tr.list();
        assert_eq!(list.len(), 1);
        assert_eq!(list[0].display_name, "VALORANT");
        assert_eq!(list[0].sample_count, 2);
        assert_eq!(list[0].avg_cpu_pct, 50.0);
        assert_eq!(list[0].avg_gpu_pct, Some(80.0));
        assert_eq!(list[0].max_vram_mb, Some(3800));
        assert!(tr.clear().is_empty());
        let _ = std::fs::remove_file(&path);
    }
}
