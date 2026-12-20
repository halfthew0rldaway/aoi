use serde::Serialize;
use std::process::Command;
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Arc, Mutex};
use std::time::{Duration, Instant};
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
    pub cpu_temp_c: Option<f32>,
    pub ram_used_gb: f32,
    pub ram_total_gb: f32,
    pub ram_percent: f32,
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
            cpu_temp_c: None,
            ram_used_gb,
            ram_total_gb,
            ram_percent,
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
            let (cpu_percent, ram_used_gb, ram_total_gb, ram_percent) = {
                let mut sys = sys_arc.lock().unwrap();
                sys.refresh_cpu_usage();
                sys.refresh_memory();
                let cpu_percent = sys.global_cpu_usage().clamp(0.0, 100.0);
                let ram_total_gb = (sys.total_memory() as f32) / (1024.0 * 1024.0 * 1024.0);
                let ram_used_gb = (sys.used_memory() as f32) / (1024.0 * 1024.0 * 1024.0);
                let ram_percent = if ram_total_gb > 0.0 {
                    ((ram_used_gb / ram_total_gb) * 100.0).clamp(0.0, 100.0)
                } else {
                    0.0
                };
                (cpu_percent, ram_used_gb, ram_total_gb, ram_percent)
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
                cpu_temp_c,
                ram_used_gb,
                ram_total_gb,
                ram_percent,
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

    /// Instant (< 0.1ms) non-blocking hardware snapshot with background TTL refreshes:
    /// - CPU / RAM / Net: 2.5s TTL
    /// - GPU (nvidia-smi): 10s TTL
    /// - Disks: 30s TTL
    /// - Thermal WMI: 30s TTL (120s when no sensor present)
    pub fn sample(&self, fullscreen_active: bool) -> LocalDeviceMetrics {
        let (need_snap, mut snap) = {
            let guard = self.snapshot_cache.lock().unwrap();
            let stale = guard
                .0
                .map(|t| t.elapsed() >= Duration::from_millis(2400))
                .unwrap_or(true);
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
            .map(|t| t.elapsed() >= Duration::from_secs(30))
            .unwrap_or(true);
        if need_disks {
            self.trigger_disks_refresh_async();
        }

        let need_gpu = self
            .gpu_cache
            .lock()
            .unwrap()
            .0
            .map(|t| t.elapsed() >= Duration::from_secs(10))
            .unwrap_or(true);
        if need_gpu {
            self.trigger_gpu_refresh_async();
        }

        let need_temp = {
            let (ts, val) = *self.temp_cache.lock().unwrap();
            let ttl = if val.is_some() {
                Duration::from_secs(30)
            } else {
                Duration::from_secs(120)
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
        "--query-gpu=name,utilization.gpu,memory.used,memory.free,memory.total,temperature.gpu,power.draw,power.limit,fan.speed,clocks_event_reasons.hw_thermal_slowdown,clocks_event_reasons.sw_thermal_slowdown",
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
