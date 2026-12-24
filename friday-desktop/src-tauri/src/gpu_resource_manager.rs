//! Centralized GPU Resource Coordinator, Thermal Protection & Smart CPU/GPU Scheduler.
//!
//! Protects the user's GPU (e.g. RTX 2060 6GB) and CPU (Ryzen 5 2600) by:
//! - Using actual NVIDIA driver telemetry (never fabricated sensors, never overriding driver safety).
//! - Applying hysteresis & cooldowns across thermal thresholds (70°C / 75°C / 80°C / HW slowdown).
//! - Budgeting 6GB VRAM so games (Dota 2) and GPU renderers (Blender) always have priority.
//! - Selecting the safest STT execution route ("cuda" | "cpu" | "remote") based on GPU + CPU + Game Mode.

use crate::device_monitor::{GpuMetric, LocalDeviceMetrics};
use crate::overlay_controller::OverlayPolicyState;
use crate::settings::DesktopSettings;
use serde::{Deserialize, Serialize};
use std::sync::Mutex;
use std::time::{Duration, Instant};

const GPU_INTENSIVE_EXES: &[&str] = &[
    "blender.exe",
    "resolve.exe",
    "adobe premiere pro.exe",
    "afterfx.exe",
    "obs64.exe",
    "unrealEditor.exe",
    "unity.exe",
    "cinema 4d.exe",
    "houdini.exe",
    "substance 3d painter.exe",
];

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq)]
#[serde(rename_all = "snake_case")]
pub enum GpuInferenceProfile {
    NormalDesktop,
    Gaming,
    GpuPressure,
    PowerSaving,
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq)]
#[serde(rename_all = "snake_case")]
pub enum ThermalState {
    Normal,
    Elevated,     // >= 70 C
    Conservative, // >= 75 C
    Protect,      // >= 80 C or HW/SW thermal slowdown
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct GpuResourceStatus {
    pub profile: GpuInferenceProfile,
    pub thermal_state: ThermalState,
    pub pressure_state: String, // "healthy" | "elevated" | "vram_pressure" | "thermal_protect" | "gaming_yield"
    pub recommended_stt_device: String, // "cuda" | "cpu" | "remote"
    pub allow_gpu_partials: bool,
    pub should_unload_gpu_vram: bool,
    pub reason: String,
    pub gpu_available: bool,
    pub gpu_name: String,
    pub gpu_temp_c: Option<f32>,
    pub gpu_util_pct: Option<f32>,
    pub vram_used_mb: Option<u32>,
    pub vram_free_mb: Option<u32>,
    pub vram_total_mb: Option<u32>,
    pub power_draw_w: Option<f32>,
    pub power_limit_w: Option<f32>,
    pub fan_speed_pct: Option<u8>,
    pub thermal_slowdown: bool,
    pub cpu_percent: f32,
}

impl Default for GpuResourceStatus {
    fn default() -> Self {
        Self {
            profile: GpuInferenceProfile::NormalDesktop,
            thermal_state: ThermalState::Normal,
            pressure_state: "healthy".to_string(),
            recommended_stt_device: "cuda".to_string(),
            allow_gpu_partials: true,
            should_unload_gpu_vram: false,
            reason: "GPU healthy — local CUDA ready".to_string(),
            gpu_available: false,
            gpu_name: "Unavailable".to_string(),
            gpu_temp_c: None,
            gpu_util_pct: None,
            vram_used_mb: None,
            vram_free_mb: None,
            vram_total_mb: None,
            power_draw_w: None,
            power_limit_w: None,
            fan_speed_pct: None,
            thermal_slowdown: false,
            cpu_percent: 0.0,
        }
    }
}

fn is_gpu_intensive_foreground(exe_lower: &str) -> bool {
    if exe_lower.is_empty() {
        return false;
    }
    GPU_INTENSIVE_EXES
        .iter()
        .any(|e| e.eq_ignore_ascii_case(exe_lower))
}

/// Evaluate thermal state with hysteresis (5°C recovery margin) to prevent threshold thrashing.
pub fn evaluate_thermal_state(
    prev: ThermalState,
    temp_c: Option<f32>,
    thermal_slowdown: bool,
) -> ThermalState {
    if thermal_slowdown {
        return ThermalState::Protect;
    }
    let Some(t) = temp_c else {
        return ThermalState::Normal;
    };
    if t >= 80.0 {
        return ThermalState::Protect;
    }
    if prev == ThermalState::Protect {
        // Stay protected until GPU cools cleanly below 74°C
        return if t >= 74.0 {
            ThermalState::Protect
        } else if t >= 70.0 {
            ThermalState::Elevated
        } else {
            ThermalState::Normal
        };
    }
    if t >= 75.0 {
        return ThermalState::Conservative;
    }
    if prev == ThermalState::Conservative {
        return if t >= 71.0 {
            ThermalState::Conservative
        } else if t >= 66.0 {
            ThermalState::Elevated
        } else {
            ThermalState::Normal
        };
    }
    if t >= 70.0 {
        return ThermalState::Elevated;
    }
    if prev == ThermalState::Elevated && t >= 66.0 {
        return ThermalState::Elevated;
    }
    ThermalState::Normal
}

/// Pure, deterministic resource scheduling decision combining GPU, CPU, VRAM, Game Mode, and user policy.
pub fn evaluate_gpu_resource_policy(
    metrics: &LocalDeviceMetrics,
    overlay: &OverlayPolicyState,
    settings: &DesktopSettings,
    prev_thermal: ThermalState,
    gpu_model_resident: bool,
) -> GpuResourceStatus {
    let gpu: &GpuMetric = &metrics.gpu;
    let thermal = evaluate_thermal_state(prev_thermal, gpu.temperature_c, gpu.thermal_slowdown);
    let cpu_pct = metrics.cpu_percent;
    let ram_avail_gb = (metrics.ram_total_gb - metrics.ram_used_gb).max(0.0);
    let fg_exe = overlay.foreground_exe.to_lowercase();
    let gpu_intensive_app = is_gpu_intensive_foreground(&fg_exe);

    let vram_free = gpu.memory_free_mb.or_else(|| {
        match (gpu.memory_total_mb, gpu.memory_used_mb) {
            (Some(tot), Some(used)) => Some(tot.saturating_sub(used)),
            _ => None,
        }
    });
    // Reserve generous headroom on 6GB card: require >= 1350 MiB free before loading, or >= 700 MiB if already resident
    let vram_pressure = match vram_free {
        Some(free) => {
            if gpu_model_resident {
                free < 700
            } else {
                free < 1350
            }
        }
        None => false,
    };
    let heavy_gpu_util = gpu.utilization_percent.map(|u| u >= 86.0).unwrap_or(false);

    // Helper: pick CPU fallback ONLY when Ryzen 5 2600 has headroom; otherwise route to AOI Cloud
    let safe_non_gpu_device = if cpu_pct < 74.0 && ram_avail_gb > 1.8 {
        "cpu".to_string()
    } else {
        "remote".to_string()
    };

    let base = |profile: GpuInferenceProfile,
                pressure_state: &str,
                device: String,
                allow_partials: bool,
                unload_vram: bool,
                reason: String| GpuResourceStatus {
        profile,
        thermal_state: thermal.clone(),
        pressure_state: pressure_state.to_string(),
        recommended_stt_device: device,
        allow_gpu_partials: allow_partials,
        should_unload_gpu_vram: unload_vram,
        reason,
        gpu_available: gpu.available,
        gpu_name: gpu.name.clone(),
        gpu_temp_c: gpu.temperature_c,
        gpu_util_pct: gpu.utilization_percent,
        vram_used_mb: gpu.memory_used_mb,
        vram_free_mb: vram_free,
        vram_total_mb: gpu.memory_total_mb,
        power_draw_w: gpu.power_draw_w,
        power_limit_w: gpu.power_limit_w,
        fan_speed_pct: gpu.fan_speed_pct,
        thermal_slowdown: gpu.thermal_slowdown,
        cpu_percent: cpu_pct,
    };

    // 1. Hardware Thermal Protection (>= 80°C or active NVIDIA thermal slowdown) — ALWAYS enforced!
    if thermal == ThermalState::Protect {
        return base(
            GpuInferenceProfile::GpuPressure,
            "thermal_protect",
            safe_non_gpu_device,
            false,
            true,
            format!(
                "GPU thermal protection active ({:.0}°C) — shifted STT off GPU until cooled below 74°C",
                gpu.temperature_c.unwrap_or(80.0)
            ),
        );
    }

    // 2. No NVIDIA GPU available
    if !gpu.available {
        return base(
            GpuInferenceProfile::PowerSaving,
            "healthy",
            "cpu".to_string(),
            false,
            false,
            "No NVIDIA GPU telemetry — running local CPU INT8".to_string(),
        );
    }

    // 3. Active Game Mode or GPU-intensive foreground renderer (Dota 2, Blender, DaVinci, etc.)
    if settings.gpu_gaming_aware && (overlay.game_mode_active || (gpu_intensive_app && gpu.utilization_percent.unwrap_or(0.0) >= 35.0)) {
        let app_label = if !fg_exe.is_empty() { fg_exe } else { "active game".to_string() };
        return base(
            GpuInferenceProfile::Gaming,
            "gaming_yield",
            safe_non_gpu_device.clone(),
            false,
            true,
            format!(
                "Yielding GPU to {app_label} — voice routed via {}",
                if safe_non_gpu_device == "cpu" { "CPU INT8" } else { "AOI Cloud (CPU busy)" }
            ),
        );
    }

    // 4. VRAM Pressure or Sustained Heavy GPU Contention (>= 86% util)
    if vram_pressure || heavy_gpu_util {
        return base(
            GpuInferenceProfile::GpuPressure,
            "vram_pressure",
            safe_non_gpu_device,
            false,
            vram_pressure,
            if vram_pressure {
                format!(
                    "Low free VRAM ({} MiB free) — preserving VRAM for foreground apps",
                    vram_free.unwrap_or(0)
                )
            } else {
                format!(
                    "High GPU utilization ({:.0}%) — deferring GPU STT to avoid stutter",
                    gpu.utilization_percent.unwrap_or(90.0)
                )
            },
        );
    }

    // 5. Conservative / Power-Saving user policy or Elevated/Conservative thermal tier (70–79°C)
    if settings.gpu_resource_policy == "conservative" {
        return base(
            GpuInferenceProfile::PowerSaving,
            "healthy",
            "cpu".to_string(),
            false,
            true,
            "Conservative policy — preferring CPU INT8 & keeping GPU VRAM free".to_string(),
        );
    }

    if thermal == ThermalState::Conservative {
        return base(
            GpuInferenceProfile::GpuPressure,
            "elevated",
            if settings.gpu_resource_policy == "performance" {
                "cuda".to_string()
            } else {
                safe_non_gpu_device
            },
            false,
            false,
            format!(
                "GPU warm ({:.0}°C) — disabled streaming GPU partials & reduced workload",
                gpu.temperature_c.unwrap_or(75.0)
            ),
        );
    }

    if thermal == ThermalState::Elevated {
        return base(
            GpuInferenceProfile::NormalDesktop,
            "elevated",
            "cuda".to_string(),
            false, // Stop continuous GPU partials at 70-74°C, keep crisp final CUDA decode
            false,
            format!(
                "GPU moderately warm ({:.0}°C) — final CUDA decode active, background partials paused",
                gpu.temperature_c.unwrap_or(70.0)
            ),
        );
    }

    // 6. Normal Healthy Desktop
    base(
        GpuInferenceProfile::NormalDesktop,
        "healthy",
        "cuda".to_string(),
        true,
        false,
        format!(
            "GPU healthy ({:.0}°C · {} MiB VRAM free) — local CUDA ready",
            gpu.temperature_c.unwrap_or(50.0),
            vram_free.unwrap_or(0)
        ),
    )
}

pub struct GpuResourceManager {
    state: Mutex<GpuResourceStatus>,
    last_thermal_trip: Mutex<Option<Instant>>,
}

impl GpuResourceManager {
    pub fn new() -> Self {
        Self {
            state: Mutex::new(GpuResourceStatus::default()),
            last_thermal_trip: Mutex::new(None),
        }
    }

    pub fn get_status(&self) -> GpuResourceStatus {
        self.state.lock().unwrap().clone()
    }

    pub fn update(
        &self,
        metrics: &LocalDeviceMetrics,
        overlay: &OverlayPolicyState,
        settings: &DesktopSettings,
        gpu_model_resident: bool,
    ) -> GpuResourceStatus {
        let prev = self.state.lock().unwrap().thermal_state.clone();
        let mut next = evaluate_gpu_resource_policy(metrics, overlay, settings, prev, gpu_model_resident);

        // Enforce 15s cooldown after a thermal protection trip before returning to GPU
        if next.thermal_state == ThermalState::Protect {
            *self.last_thermal_trip.lock().unwrap() = Some(Instant::now());
        } else if let Some(trip_at) = *self.last_thermal_trip.lock().unwrap() {
            if trip_at.elapsed() < Duration::from_secs(15) && next.recommended_stt_device == "cuda" {
                next.recommended_stt_device = "cpu".to_string();
                next.allow_gpu_partials = false;
                next.reason = "Thermal cooldown active (15s) — briefly using CPU fallback".to_string();
            }
        }

        *self.state.lock().unwrap() = next.clone();
        next
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::device_monitor::BatteryMetric;

    fn mk_metrics(temp: f32, util: f32, vram_free: u32, cpu: f32, throt: bool) -> LocalDeviceMetrics {
        LocalDeviceMetrics {
            device_name: "PC".to_string(),
            os_name: "Windows".to_string(),
            cpu_brand: "Ryzen 5 2600".to_string(),
            cpu_percent: cpu,
            cpu_freq_mhz: None,
            cpu_temp_c: None,
            ram_used_gb: 8.0,
            ram_total_gb: 16.0,
            ram_percent: 50.0,
            fps: None,
            frametime_ms: None,
            fps_provider: "unavailable".to_string(),
            gpu: GpuMetric {
                available: true,
                name: "NVIDIA GeForce RTX 2060".to_string(),
                utilization_percent: Some(util),
                memory_used_mb: Some(6144 - vram_free),
                memory_free_mb: Some(vram_free),
                memory_total_mb: Some(6144),
                temperature_c: Some(temp),
                clock_mhz: None,
                power_draw_w: Some(50.0),
                power_limit_w: Some(172.5),
                fan_speed_pct: Some(65),
                thermal_slowdown: throt,
            },
            disks: vec![],
            battery: BatteryMetric {
                present: false,
                percent: None,
                charging: false,
                status_label: "AC".to_string(),
            },
            network_online: true,
            net_rx_kbps: 0.0,
            net_tx_kbps: 0.0,
            fullscreen_active: false,
        }
    }

    #[test]
    fn healthy_idle_desktop_allows_cuda_and_partials() {
        let m = mk_metrics(53.0, 5.0, 3546, 18.0, false);
        let ov = OverlayPolicyState::default();
        let cfg = DesktopSettings::default();
        let st = evaluate_gpu_resource_policy(&m, &ov, &cfg, ThermalState::Normal, false);
        assert_eq!(st.profile, GpuInferenceProfile::NormalDesktop);
        assert_eq!(st.recommended_stt_device, "cuda");
        assert!(st.allow_gpu_partials);
        assert!(!st.should_unload_gpu_vram);
    }

    #[test]
    fn dota2_game_mode_yields_gpu_and_routes_to_cpu_or_cloud_if_cpu_busy() {
        let cfg = DesktopSettings::default();
        let mut ov = OverlayPolicyState::default();
        ov.game_mode_active = true;
        ov.foreground_exe = "dota2.exe".to_string();

        // CPU has headroom -> CPU INT8
        let st_cpu = evaluate_gpu_resource_policy(&mk_metrics(64.0, 58.0, 2600, 42.0, false), &ov, &cfg, ThermalState::Normal, true);
        assert_eq!(st_cpu.profile, GpuInferenceProfile::Gaming);
        assert_eq!(st_cpu.recommended_stt_device, "cpu");
        assert!(st_cpu.should_unload_gpu_vram);

        // CPU saturated -> AOI Cloud so game never stutters
        let st_cloud = evaluate_gpu_resource_policy(&mk_metrics(66.0, 72.0, 2200, 88.0, false), &ov, &cfg, ThermalState::Normal, true);
        assert_eq!(st_cloud.recommended_stt_device, "remote");
    }

    #[test]
    fn blender_rendering_yields_gpu_automatically() {
        let cfg = DesktopSettings::default();
        let mut ov = OverlayPolicyState::default();
        ov.foreground_exe = "blender.exe".to_string();
        let st = evaluate_gpu_resource_policy(&mk_metrics(68.0, 78.0, 1800, 35.0, false), &ov, &cfg, ThermalState::Normal, true);
        assert_eq!(st.profile, GpuInferenceProfile::Gaming);
        assert_eq!(st.recommended_stt_device, "cpu");
        assert!(st.should_unload_gpu_vram);
    }

    #[test]
    fn thermal_hysteresis_protects_at_80c_and_recovers_below_74c() {
        let cfg = DesktopSettings::default();
        let ov = OverlayPolicyState::default();

        // Trip at 81°C
        let hot = evaluate_gpu_resource_policy(&mk_metrics(81.0, 60.0, 3000, 30.0, false), &ov, &cfg, ThermalState::Normal, true);
        assert_eq!(hot.thermal_state, ThermalState::Protect);
        assert_eq!(hot.recommended_stt_device, "cpu");
        assert!(hot.should_unload_gpu_vram);

        // Still 76°C -> stays in Protect (hysteresis prevents thrashing!)
        let still_warm = evaluate_gpu_resource_policy(&mk_metrics(76.0, 40.0, 3000, 30.0, false), &ov, &cfg, ThermalState::Protect, false);
        assert_eq!(still_warm.thermal_state, ThermalState::Protect);

        // Cooled to 65°C -> recovers to Normal + CUDA!
        let cool = evaluate_gpu_resource_policy(&mk_metrics(65.0, 15.0, 3200, 20.0, false), &ov, &cfg, ThermalState::Protect, false);
        assert_eq!(cool.thermal_state, ThermalState::Normal);
        assert_eq!(cool.recommended_stt_device, "cuda");
    }

    #[test]
    fn vram_pressure_blocks_cuda_load_and_preserves_memory() {
        let cfg = DesktopSettings::default();
        let ov = OverlayPolicyState::default();
        let low_vram = evaluate_gpu_resource_policy(&mk_metrics(58.0, 40.0, 950, 25.0, false), &ov, &cfg, ThermalState::Normal, false);
        assert_eq!(low_vram.profile, GpuInferenceProfile::GpuPressure);
        assert_eq!(low_vram.recommended_stt_device, "cpu");
        assert!(low_vram.should_unload_gpu_vram);
    }
}
