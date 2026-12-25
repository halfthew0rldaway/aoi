//! Native Windows Network Health Intelligence, Incident State Machine, Persistent Bounded
//! History & Centralized System Health Event Bus.
//!
//! Design guarantees:
//! - Zero `ping.exe` subprocesses: uses native Win32 `Iphlpapi` (`GetBestRoute`, `IcmpCreateFile`,
//!   `IcmpSendEcho`, `IcmpCloseHandle`) for dynamic default gateway discovery and ICMP RTT/loss.
//! - Multi-signal classification: combines Gateway ICMP + dual Public IP ICMP (8.8.8.8, 1.1.1.1)
//!   + independent OS DNS resolution + lightweight HTTPS HEAD (0-byte body) so ICMP filtering is
//!   never mistaken for an internet outage.
//! - Deterministic hysteresis & debouncing prevent alert spam.
//! - Persistent bounded incident history (max 100 incidents, 120 rollup points) — never writes
//!   every successful probe to disk.

use crate::device_monitor::LocalDeviceMetrics;
use serde::{Deserialize, Serialize};
use std::collections::{HashMap, VecDeque};
use std::fs;
use std::net::Ipv4Addr;
use std::path::PathBuf;
use std::sync::{Arc, Mutex};
use std::time::{Duration, Instant, SystemTime, UNIX_EPOCH};

const MAX_WINDOW_SAMPLES: usize = 30;
const MAX_INCIDENTS: usize = 100;
const MAX_ROLLUP_BUCKETS: usize = 120;
const MAX_DIAG_EVENTS: usize = 60;
const DEFAULT_PUBLIC_TARGETS: [&str; 2] = ["8.8.8.8", "1.1.1.1"];
const DEFAULT_DNS_TARGETS: [&str; 2] = ["cloudflare.com", "dns.google"];
const DEFAULT_HTTPS_URL: &str = "https://connectivitycheck.gstatic.com/generate_204";

pub fn now_epoch_ms() -> u64 {
    SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map(|d| d.as_millis() as u64)
        .unwrap_or(0)
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum ProbeFailureKind {
    None,
    Timeout,
    HostUnreachable,
    NetUnreachable,
    DnsFailed,
    ConnectionRefused,
    HttpsTimeout,
    HttpsError,
    IcmpUnsupported,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct ProbeSample {
    pub timestamp_ms: u64,
    pub ok: bool,
    pub rtt_ms: Option<f32>,
    pub failure: ProbeFailureKind,
}

#[derive(Debug, Clone, Serialize, Deserialize, Default)]
#[serde(rename_all = "camelCase")]
pub struct TargetStats {
    pub target: String,
    pub sent: u32,
    pub succeeded: u32,
    pub failed: u32,
    pub consecutive_failures: u32,
    pub consecutive_successes: u32,
    pub recent_rtt_ms: Option<f32>,
    pub min_rtt_ms: Option<f32>,
    pub avg_rtt_ms: Option<f32>,
    pub max_rtt_ms: Option<f32>,
    pub jitter_ms: Option<f32>,
    pub packet_loss_pct: f32,
    pub last_failure: Option<ProbeFailureKind>,
    pub last_probe_ms: u64,
    pub last_success_ms: u64,
}

#[derive(Debug, Clone, Default)]
struct TargetWindow {
    target: String,
    samples: VecDeque<ProbeSample>,
    consecutive_failures: u32,
    consecutive_successes: u32,
    last_success_ms: u64,
    last_probe_ms: u64,
    last_failure: Option<ProbeFailureKind>,
}

impl TargetWindow {
    fn new(target: impl Into<String>) -> Self {
        Self {
            target: target.into(),
            samples: VecDeque::with_capacity(MAX_WINDOW_SAMPLES + 1),
            ..Default::default()
        }
    }

    fn record(&mut self, sample: ProbeSample) {
        self.last_probe_ms = sample.timestamp_ms;
        if sample.ok {
            self.consecutive_successes = self.consecutive_successes.saturating_add(1);
            self.consecutive_failures = 0;
            self.last_success_ms = sample.timestamp_ms;
        } else {
            self.consecutive_failures = self.consecutive_failures.saturating_add(1);
            self.consecutive_successes = 0;
            self.last_failure = Some(sample.failure);
        }
        self.samples.push_back(sample);
        while self.samples.len() > MAX_WINDOW_SAMPLES {
            self.samples.pop_front();
        }
    }

    fn stats(&self) -> TargetStats {
        let sent = self.samples.len() as u32;
        let mut succeeded: u32 = 0;
        let mut failed: u32 = 0;
        let mut rtts: Vec<f32> = Vec::with_capacity(self.samples.len());
        let mut recent_rtt_ms: Option<f32> = None;

        for s in &self.samples {
            if s.ok {
                succeeded += 1;
                if let Some(r) = s.rtt_ms {
                    rtts.push(r);
                    recent_rtt_ms = Some(r);
                }
            } else {
                failed += 1;
            }
        }

        let (min_rtt, avg_rtt, max_rtt, jitter) = if rtts.is_empty() {
            (None, None, None, None)
        } else {
            let mut mn = f32::MAX;
            let mut mx = 0.0f32;
            let mut sum = 0.0f32;
            for &r in &rtts {
                if r < mn {
                    mn = r;
                }
                if r > mx {
                    mx = r;
                }
                sum += r;
            }
            let avg = sum / (rtts.len() as f32);
            let jit = if rtts.len() >= 2 {
                let mut diff_sum = 0.0f32;
                for w in rtts.windows(2) {
                    diff_sum += (w[1] - w[0]).abs();
                }
                Some((diff_sum / ((rtts.len() - 1) as f32) * 10.0).round() / 10.0)
            } else {
                Some(0.0)
            };
            (
                Some((mn * 10.0).round() / 10.0),
                Some((avg * 10.0).round() / 10.0),
                Some((mx * 10.0).round() / 10.0),
                jit,
            )
        };

        // Do not report misleading packet loss from a single failed probe on a tiny sample window
        let packet_loss_pct = if sent < 3 || failed < 2 {
            0.0
        } else {
            (((failed as f32) / (sent as f32)) * 1000.0).round() / 10.0
        };

        TargetStats {
            target: self.target.clone(),
            sent,
            succeeded,
            failed,
            consecutive_failures: self.consecutive_failures,
            consecutive_successes: self.consecutive_successes,
            recent_rtt_ms: recent_rtt_ms.map(|v| (v * 10.0).round() / 10.0),
            min_rtt_ms: min_rtt,
            avg_rtt_ms: avg_rtt,
            max_rtt_ms: max_rtt,
            jitter_ms: jitter,
            packet_loss_pct,
            last_failure: self.last_failure,
            last_probe_ms: self.last_probe_ms,
            last_success_ms: self.last_success_ms,
        }
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum NetworkHealthState {
    Unknown,
    Healthy,
    ElevatedLatency,
    HighLatency,
    PacketLoss,
    Intermittent,
    DnsDegraded,
    GatewayUnreachable,
    ExternalUnavailable,
    HttpsUnavailable,
    Recovering,
    Recovered,
}

impl NetworkHealthState {
    pub fn is_incident(self) -> bool {
        matches!(
            self,
            Self::ElevatedLatency
                | Self::HighLatency
                | Self::PacketLoss
                | Self::Intermittent
                | Self::DnsDegraded
                | Self::GatewayUnreachable
                | Self::ExternalUnavailable
                | Self::HttpsUnavailable
        )
    }

    pub fn severity(self) -> &'static str {
        match self {
            Self::GatewayUnreachable | Self::ExternalUnavailable => "critical",
            Self::HighLatency
            | Self::PacketLoss
            | Self::Intermittent
            | Self::DnsDegraded
            | Self::HttpsUnavailable => "important",
            Self::ElevatedLatency => "important",
            Self::Recovered => "resolved",
            _ => "normal",
        }
    }

    pub fn label(self) -> &'static str {
        match self {
            Self::Unknown => "Checking",
            Self::Healthy => "Connected",
            Self::ElevatedLatency => "Elevated Latency",
            Self::HighLatency => "High Latency",
            Self::PacketLoss => "Packet Loss",
            Self::Intermittent => "Intermittent",
            Self::DnsDegraded => "DNS Issue",
            Self::GatewayUnreachable => "Gateway Unreachable",
            Self::ExternalUnavailable => "Offline",
            Self::HttpsUnavailable => "HTTPS Issue",
            Self::Recovering => "Recovering",
            Self::Recovered => "Recovered",
        }
    }
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct NetworkIncident {
    pub id: String,
    pub category: NetworkHealthState,
    pub severity: String,
    pub first_observed_ms: u64,
    pub last_observed_ms: u64,
    pub detected_ms: u64,
    pub recovered_ms: Option<u64>,
    pub affected_target: String,
    pub gateway_status: String,
    pub public_status: String,
    pub dns_status: String,
    pub https_status: String,
    pub avg_rtt_ms: Option<f32>,
    pub max_rtt_ms: Option<f32>,
    pub packet_loss_pct: f32,
    pub consecutive_failures: u32,
    pub duration_sec: u64,
    pub recovery_result: Option<String>,
    pub evidence_summary: String,
    pub active: bool,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct NetworkRollupBucket {
    pub bucket_epoch_min: u64,
    pub avg_rtt_ms: Option<f32>,
    pub packet_loss_pct: f32,
    pub healthy_samples: u32,
    pub total_samples: u32,
}

#[derive(Debug, Clone, Serialize, Deserialize, Default)]
#[serde(rename_all = "camelCase")]
pub struct PersistedNetworkHistory {
    pub incidents: Vec<NetworkIncident>,
    pub rollups: Vec<NetworkRollupBucket>,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct SystemHealthEvent {
    pub id: String,
    pub event_type: String,
    pub dedup_key: String,
    pub severity: String, // "normal" | "important" | "critical" | "resolved"
    pub title: String,
    pub body: String,
    pub source: String,
    pub timestamp_ms: u64,
    pub incident_id: Option<String>,
    pub target_tab: String,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct NetworkHealthSnapshot {
    pub state: NetworkHealthState,
    pub state_label: String,
    pub severity: String,
    pub gateway_ip: Option<String>,
    pub gateway: TargetStats,
    pub public_targets: Vec<TargetStats>,
    pub dns: TargetStats,
    pub https: TargetStats,
    pub avg_rtt_ms: Option<f32>,
    pub jitter_ms: Option<f32>,
    pub packet_loss_pct: f32,
    pub icmp_filtered: bool,
    pub last_probe_ms: u64,
    pub last_success_ms: u64,
    pub stale: bool,
    pub daily_availability_pct: f32,
    pub active_incident: Option<NetworkIncident>,
    pub recent_incidents: Vec<NetworkIncident>,
    pub rollups: Vec<NetworkRollupBucket>,
    pub monitoring_interval_sec: u64,
}

#[derive(Debug, Clone, Serialize, Deserialize, Default)]
#[serde(rename_all = "camelCase")]
pub struct SystemHealthDiagnostics {
    pub monitoring_active: bool,
    pub probe_count: u64,
    pub probe_error_count: u64,
    pub last_probe_exec_ms: u64,
    pub sampling_interval_sec: u64,
    pub active_incident_count: usize,
    pub total_incident_count: usize,
    pub friday_process_ram_mb: f32,
    pub storage_total_kb: f32,
    pub recent_events: Vec<SystemHealthEvent>,
    pub last_error: Option<String>,
}

/// Pure multi-signal classifier with explicit ICMP-filtered, DNS-degraded, and gateway vs external separation.
pub fn classify_network_signals(
    gateway: &TargetStats,
    public_targets: &[TargetStats],
    dns: &TargetStats,
    https: &TargetStats,
    prev_state: NetworkHealthState,
) -> (NetworkHealthState, bool) {
    let pub_any_sent = public_targets.iter().any(|t| t.sent > 0);
    if !pub_any_sent && gateway.sent == 0 && dns.sent == 0 && https.sent == 0 {
        return (NetworkHealthState::Unknown, false);
    }

    let gw_down = gateway.sent > 0 && gateway.consecutive_failures >= 2;
    let all_pub_down = !public_targets.is_empty()
        && public_targets
            .iter()
            .all(|t| t.sent > 0 && t.consecutive_failures >= 2);
    let any_pub_ok = public_targets
        .iter()
        .any(|t| t.sent > 0 && t.consecutive_failures == 0);
    let dns_down = dns.sent > 0 && dns.consecutive_failures >= 2;
    let https_down = https.sent > 0 && https.consecutive_failures >= 2;
    let https_ok = https.sent > 0 && https.consecutive_failures == 0;

    // Crucial rule: ICMP blocked/filtered while HTTPS works is NOT an internet outage!
    let icmp_filtered = all_pub_down && https_ok;

    // Aggregate public RTT and packet loss across active targets
    let pub_rtts: Vec<f32> = public_targets.iter().filter_map(|t| t.avg_rtt_ms).collect();
    let avg_pub_rtt = if pub_rtts.is_empty() {
        https.avg_rtt_ms
    } else {
        Some(pub_rtts.iter().sum::<f32>() / (pub_rtts.len() as f32))
    };
    let max_pub_loss = public_targets
        .iter()
        .map(|t| t.packet_loss_pct)
        .fold(0.0f32, f32::max);
    let gw_loss = gateway.packet_loss_pct;

    // 1. Complete local or external outages (require multi-signal confirmation)
    if gw_down && (all_pub_down || https_down || !any_pub_ok) {
        return (NetworkHealthState::GatewayUnreachable, false);
    }
    if all_pub_down && !https_ok {
        return (NetworkHealthState::ExternalUnavailable, false);
    }

    // 2. DNS vs HTTPS application-layer failures
    if dns_down && (any_pub_ok || https_ok) {
        return (NetworkHealthState::DnsDegraded, icmp_filtered);
    }
    if https_down && any_pub_ok && !dns_down {
        return (NetworkHealthState::HttpsUnavailable, false);
    }

    // 3. Recovery hysteresis for hard outages / already-recovering connections:
    // If all probed layers just succeeded after an outage, transition cleanly to Recovering -> Recovered
    // instead of letting historical outage samples in the rolling window trigger a spurious PacketLoss alert.
    let all_layers_just_succeeded = (gateway.sent == 0 || gateway.consecutive_failures == 0)
        && any_pub_ok
        && (dns.sent == 0 || dns.consecutive_failures == 0)
        && (https.sent == 0 || https.consecutive_failures == 0);
    let was_hard_outage = matches!(
        prev_state,
        NetworkHealthState::GatewayUnreachable
            | NetworkHealthState::ExternalUnavailable
            | NetworkHealthState::DnsDegraded
            | NetworkHealthState::HttpsUnavailable
            | NetworkHealthState::Recovering
    );
    if was_hard_outage && all_layers_just_succeeded {
        let confirmed_ok = public_targets
            .iter()
            .any(|t| t.consecutive_successes >= 2)
            || https.consecutive_successes >= 2;
        if confirmed_ok {
            return (NetworkHealthState::Recovered, icmp_filtered);
        }
        return (NetworkHealthState::Recovering, icmp_filtered);
    }

    // 4. Packet loss / intermittency (only when ICMP isn't globally filtered)
    if !icmp_filtered {
        let worst_loss = max_pub_loss.max(gw_loss);
        if worst_loss >= 25.0 {
            return (NetworkHealthState::Intermittent, false);
        }
        if worst_loss >= 5.0 {
            return (NetworkHealthState::PacketLoss, false);
        }
    }

    // 5. Elevated / high latency
    if let Some(rtt) = avg_pub_rtt {
        if rtt >= 250.0 {
            return (NetworkHealthState::HighLatency, icmp_filtered);
        }
        if rtt >= 120.0 {
            return (NetworkHealthState::ElevatedLatency, icmp_filtered);
        }
    }

    // 6. Recovery hysteresis for latency / packet-loss incidents
    if prev_state.is_incident() || prev_state == NetworkHealthState::Recovering {
        let confirmed_ok = public_targets
            .iter()
            .any(|t| t.consecutive_successes >= 2)
            || https.consecutive_successes >= 2;
        if confirmed_ok {
            return (NetworkHealthState::Recovered, icmp_filtered);
        }
        return (NetworkHealthState::Recovering, icmp_filtered);
    }

    (NetworkHealthState::Healthy, icmp_filtered)
}

fn incident_history_path() -> PathBuf {
    #[cfg(windows)]
    let base = std::env::var("APPDATA")
        .map(PathBuf::from)
        .unwrap_or_else(|_| PathBuf::from("."));
    #[cfg(not(windows))]
    let base = PathBuf::from(".");
    base.join("friday-desktop").join("network_incidents.json")
}

/// Native Win32 dynamic default gateway discovery via `GetBestRoute` (zero subprocesses).
#[cfg(windows)]
pub fn discover_default_gateway() -> Option<String> {
    use windows::Win32::NetworkManagement::IpHelper::{GetBestRoute, MIB_IPFORWARDROW};

    // Destination 8.8.8.8 in network byte order (big-endian u32 stored in memory)
    let dest = u32::from_ne_bytes([8, 8, 8, 8]);
    let mut row = MIB_IPFORWARDROW::default();
    let res = unsafe { GetBestRoute(dest, 0, &mut row) };
    if res != 0 {
        return None;
    }
    let ip = Ipv4Addr::from(row.dwForwardNextHop.to_ne_bytes());
    if ip.is_unspecified() || ip.is_loopback() {
        return None;
    }
    Some(ip.to_string())
}

#[cfg(not(windows))]
pub fn discover_default_gateway() -> Option<String> {
    None
}

/// Native Win32 ICMP Echo via `IcmpSendEcho` (zero `ping.exe` processes!).
#[cfg(windows)]
pub fn icmp_ping_ipv4(ip_str: &str, timeout_ms: u32) -> ProbeSample {
    use std::ffi::c_void;
    use windows::Win32::NetworkManagement::IpHelper::{
        IcmpCloseHandle, IcmpCreateFile, IcmpSendEcho, ICMP_ECHO_REPLY, IP_DEST_HOST_UNREACHABLE,
        IP_DEST_NET_UNREACHABLE, IP_REQ_TIMED_OUT, IP_SUCCESS,
    };

    let ts = now_epoch_ms();
    let Ok(ip) = ip_str.parse::<Ipv4Addr>() else {
        return ProbeSample {
            timestamp_ms: ts,
            ok: false,
            rtt_ms: None,
            failure: ProbeFailureKind::HostUnreachable,
        };
    };

    let handle = match unsafe { IcmpCreateFile() } {
        Ok(h) if !h.is_invalid() => h,
        _ => {
            return ProbeSample {
                timestamp_ms: ts,
                ok: false,
                rtt_ms: None,
                failure: ProbeFailureKind::IcmpUnsupported,
            };
        }
    };

    let dest_addr = u32::from_ne_bytes(ip.octets());
    let send_data = b"friday-net-probe";
    let mut reply_buf = vec![0u8; std::mem::size_of::<ICMP_ECHO_REPLY>() + send_data.len() + 32];

    let count = unsafe {
        IcmpSendEcho(
            handle,
            dest_addr,
            send_data.as_ptr() as *const c_void,
            send_data.len() as u16,
            None,
            reply_buf.as_mut_ptr() as *mut c_void,
            reply_buf.len() as u32,
            timeout_ms,
        )
    };
    unsafe {
        let _ = IcmpCloseHandle(handle);
    }

    if count > 0 {
        let reply = unsafe { &*(reply_buf.as_ptr() as *const ICMP_ECHO_REPLY) };
        if reply.Status == IP_SUCCESS {
            return ProbeSample {
                timestamp_ms: ts,
                ok: true,
                rtt_ms: Some(reply.RoundTripTime as f32),
                failure: ProbeFailureKind::None,
            };
        }
        let failure = match reply.Status {
            s if s == IP_REQ_TIMED_OUT => ProbeFailureKind::Timeout,
            s if s == IP_DEST_NET_UNREACHABLE => ProbeFailureKind::NetUnreachable,
            s if s == IP_DEST_HOST_UNREACHABLE => ProbeFailureKind::HostUnreachable,
            _ => ProbeFailureKind::Timeout,
        };
        return ProbeSample {
            timestamp_ms: ts,
            ok: false,
            rtt_ms: None,
            failure,
        };
    }

    ProbeSample {
        timestamp_ms: ts,
        ok: false,
        rtt_ms: None,
        failure: ProbeFailureKind::Timeout,
    }
}

#[cfg(not(windows))]
pub fn icmp_ping_ipv4(_ip_str: &str, _timeout_ms: u32) -> ProbeSample {
    ProbeSample {
        timestamp_ms: now_epoch_ms(),
        ok: false,
        rtt_ms: None,
        failure: ProbeFailureKind::IcmpUnsupported,
    }
}

/// Independent OS DNS probe (uses native OS resolver with strict timeout).
pub async fn probe_dns(domain: &str, timeout_ms: u64) -> ProbeSample {
    let ts = now_epoch_ms();
    let t0 = Instant::now();
    let addr = format!("{domain}:443");
    match tokio::time::timeout(
        Duration::from_millis(timeout_ms),
        tokio::net::lookup_host(addr),
    )
    .await
    {
        Ok(Ok(mut iter)) => {
            if iter.next().is_some() {
                ProbeSample {
                    timestamp_ms: ts,
                    ok: true,
                    rtt_ms: Some((t0.elapsed().as_secs_f32() * 1000.0 * 10.0).round() / 10.0),
                    failure: ProbeFailureKind::None,
                }
            } else {
                ProbeSample {
                    timestamp_ms: ts,
                    ok: false,
                    rtt_ms: None,
                    failure: ProbeFailureKind::DnsFailed,
                }
            }
        }
        Ok(Err(_)) => ProbeSample {
            timestamp_ms: ts,
            ok: false,
            rtt_ms: None,
            failure: ProbeFailureKind::DnsFailed,
        },
        Err(_) => ProbeSample {
            timestamp_ms: ts,
            ok: false,
            rtt_ms: None,
            failure: ProbeFailureKind::Timeout,
        },
    }
}

/// Lightweight 0-byte HTTPS HEAD health probe using shared connection pool.
pub async fn probe_https(client: &reqwest::Client, url: &str, timeout_ms: u64) -> ProbeSample {
    let ts = now_epoch_ms();
    let t0 = Instant::now();
    match client
        .head(url)
        .timeout(Duration::from_millis(timeout_ms))
        .send()
        .await
    {
        Ok(resp) if resp.status().as_u16() < 500 => ProbeSample {
            timestamp_ms: ts,
            ok: true,
            rtt_ms: Some((t0.elapsed().as_secs_f32() * 1000.0 * 10.0).round() / 10.0),
            failure: ProbeFailureKind::None,
        },
        Ok(_) => ProbeSample {
            timestamp_ms: ts,
            ok: false,
            rtt_ms: None,
            failure: ProbeFailureKind::HttpsError,
        },
        Err(e) => ProbeSample {
            timestamp_ms: ts,
            ok: false,
            rtt_ms: None,
            failure: if e.is_timeout() {
                ProbeFailureKind::HttpsTimeout
            } else if e.is_connect() {
                ProbeFailureKind::ConnectionRefused
            } else {
                ProbeFailureKind::HttpsError
            },
        },
    }
}

struct ResourceSustainedTracker {
    cpu_high_since: Option<Instant>,
    ram_high_since: Option<Instant>,
    gpu_high_since: Option<Instant>,
    disk_low_since: Option<Instant>,
    app_ram_high_since: Option<Instant>,
    last_alert_at: HashMap<String, Instant>,
}

impl Default for ResourceSustainedTracker {
    fn default() -> Self {
        Self {
            cpu_high_since: None,
            ram_high_since: None,
            gpu_high_since: None,
            disk_low_since: None,
            app_ram_high_since: None,
            last_alert_at: HashMap::new(),
        }
    }
}

struct MonitorInner {
    gateway_ip: Option<String>,
    gateway_win: TargetWindow,
    public_wins: Vec<TargetWindow>,
    dns_win: TargetWindow,
    https_win: TargetWindow,
    state: NetworkHealthState,
    icmp_filtered: bool,
    active_incident: Option<NetworkIncident>,
    incidents: Vec<NetworkIncident>,
    rollups: Vec<NetworkRollupBucket>,
    recent_events: VecDeque<SystemHealthEvent>,
    probe_count: u64,
    probe_error_count: u64,
    last_probe_exec_ms: u64,
    last_probe_ms: u64,
    last_success_ms: u64,
    last_persist_at: Instant,
    last_error: Option<String>,
    monitoring_interval_sec: u64,
    friday_process_ram_mb: f32,
    storage_total_kb: f32,
    resource_tracker: ResourceSustainedTracker,
    history_path: PathBuf,
}

pub struct NetworkHealthMonitor {
    inner: Arc<Mutex<MonitorInner>>,
    http: reqwest::Client,
}

impl NetworkHealthMonitor {
    pub fn new() -> Self {
        Self::with_history_path(incident_history_path())
    }

    pub fn with_history_path(history_path: PathBuf) -> Self {
        let persisted = fs::read_to_string(&history_path)
            .ok()
            .and_then(|s| serde_json::from_str::<PersistedNetworkHistory>(&s).ok())
            .unwrap_or_default();

        let mut incidents = persisted.incidents;
        if incidents.len() > MAX_INCIDENTS {
            incidents.truncate(MAX_INCIDENTS);
        }
        // Any incident persisted as `active` from a prior run before restart should close cleanly as interrupted
        for inc in &mut incidents {
            if inc.active {
                inc.active = false;
                if inc.recovery_result.is_none() {
                    inc.recovery_result = Some("app_restarted".to_string());
                }
            }
        }
        let mut rollups = persisted.rollups;
        if rollups.len() > MAX_ROLLUP_BUCKETS {
            let drain = rollups.len() - MAX_ROLLUP_BUCKETS;
            rollups.drain(0..drain);
        }

        let http = reqwest::Client::builder()
            .pool_max_idle_per_host(2)
            .connect_timeout(Duration::from_millis(2500))
            .timeout(Duration::from_millis(3500))
            .build()
            .unwrap_or_else(|_| reqwest::Client::new());

        let gw = discover_default_gateway();
        let gw_label = gw.clone().unwrap_or_else(|| "gateway".to_string());

        let inner = MonitorInner {
            gateway_ip: gw,
            gateway_win: TargetWindow::new(gw_label),
            public_wins: DEFAULT_PUBLIC_TARGETS
                .iter()
                .map(|t| TargetWindow::new(*t))
                .collect(),
            dns_win: TargetWindow::new(DEFAULT_DNS_TARGETS[0]),
            https_win: TargetWindow::new(DEFAULT_HTTPS_URL),
            state: NetworkHealthState::Unknown,
            icmp_filtered: false,
            active_incident: None,
            incidents,
            rollups,
            recent_events: VecDeque::with_capacity(MAX_DIAG_EVENTS + 1),
            probe_count: 0,
            probe_error_count: 0,
            last_probe_exec_ms: 0,
            last_probe_ms: 0,
            last_success_ms: 0,
            last_persist_at: Instant::now(),
            last_error: None,
            monitoring_interval_sec: 10,
            friday_process_ram_mb: 0.0,
            storage_total_kb: 0.0,
            resource_tracker: ResourceSustainedTracker::default(),
            history_path,
        };

        Self {
            inner: Arc::new(Mutex::new(inner)),
            http,
        }
    }

    pub fn recommended_interval_sec(&self) -> u64 {
        let guard = self.inner.lock().unwrap();
        if guard.state.is_incident()
            || guard.state == NetworkHealthState::Recovering
            || guard.state == NetworkHealthState::Unknown
        {
            5
        } else {
            10
        }
    }

    /// Execute one adaptive monitoring cycle and return any emitted `SystemHealthEvent`s.
    pub async fn run_probe_cycle(
        &self,
        run_public: bool,
        run_dns: bool,
        run_https: bool,
    ) -> Vec<SystemHealthEvent> {
        let t0 = Instant::now();

        // 1. Discover dynamic gateway + ICMP gateway & public targets on blocking thread pool (zero UI impact)
        let (gw_ip, gw_sample, pub_samples) = tokio::task::spawn_blocking(move || {
            let gw = discover_default_gateway();
            let gw_s = gw.as_deref().map(|ip| icmp_ping_ipv4(ip, 1500));
            let mut ps = Vec::new();
            if run_public {
                for ip in DEFAULT_PUBLIC_TARGETS {
                    ps.push((ip.to_string(), icmp_ping_ipv4(ip, 1800)));
                }
            }
            (gw, gw_s, ps)
        })
        .await
        .unwrap_or((None, None, Vec::new()));

        // 2. If both public ICMP targets failed, automatically trigger immediate DNS + HTTPS confirmation
        let all_pub_failed_now = !pub_samples.is_empty() && pub_samples.iter().all(|(_, s)| !s.ok);
        let do_dns = run_dns || all_pub_failed_now;
        let do_https = run_https || all_pub_failed_now;

        let dns_sample = if do_dns {
            let s0 = probe_dns(DEFAULT_DNS_TARGETS[0], 2500).await;
            if s0.ok {
                Some(s0)
            } else {
                // Verify with secondary DNS target before confirming DNS failure
                Some(probe_dns(DEFAULT_DNS_TARGETS[1], 2500).await)
            }
        } else {
            None
        };

        let https_sample = if do_https {
            Some(probe_https(&self.http, DEFAULT_HTTPS_URL, 3500).await)
        } else {
            None
        };

        let exec_ms = t0.elapsed().as_millis() as u64;
        self.apply_probe_results(gw_ip, gw_sample, pub_samples, dns_sample, https_sample, exec_ms)
    }

    /// Pure state transition & incident engine (also directly unit-testable with deterministic samples!).
    pub fn apply_probe_results(
        &self,
        gw_ip: Option<String>,
        gw_sample: Option<ProbeSample>,
        pub_samples: Vec<(String, ProbeSample)>,
        dns_sample: Option<ProbeSample>,
        https_sample: Option<ProbeSample>,
        exec_ms: u64,
    ) -> Vec<SystemHealthEvent> {
        let now_ms = now_epoch_ms();
        let mut events: Vec<SystemHealthEvent> = Vec::new();
        let mut should_persist = false;

        let mut g = self.inner.lock().unwrap();
        g.probe_count = g.probe_count.saturating_add(1);
        g.last_probe_exec_ms = exec_ms;
        g.last_probe_ms = now_ms;

        if let Some(ip) = gw_ip {
            if g.gateway_ip.as_deref() != Some(ip.as_str()) {
                g.gateway_ip = Some(ip.clone());
                g.gateway_win.target = ip;
            }
        } else if g.gateway_ip.is_none() {
            // No route at all (adapter unplugged / Wi-Fi disconnected)
            g.gateway_win.record(ProbeSample {
                timestamp_ms: now_ms,
                ok: false,
                rtt_ms: None,
                failure: ProbeFailureKind::NetUnreachable,
            });
            g.probe_error_count = g.probe_error_count.saturating_add(1);
        }

        if let Some(s) = gw_sample {
            if !s.ok {
                g.probe_error_count = g.probe_error_count.saturating_add(1);
            } else {
                g.last_success_ms = now_ms;
            }
            g.gateway_win.record(s);
        }

        for (target, s) in pub_samples {
            if !s.ok {
                g.probe_error_count = g.probe_error_count.saturating_add(1);
            } else {
                g.last_success_ms = now_ms;
            }
            if let Some(win) = g.public_wins.iter_mut().find(|w| w.target == target) {
                win.record(s);
            }
        }

        if let Some(s) = dns_sample {
            if !s.ok {
                g.probe_error_count = g.probe_error_count.saturating_add(1);
            } else {
                g.last_success_ms = now_ms;
            }
            g.dns_win.record(s);
        }

        if let Some(s) = https_sample {
            if !s.ok {
                g.probe_error_count = g.probe_error_count.saturating_add(1);
            } else {
                g.last_success_ms = now_ms;
            }
            g.https_win.record(s);
        }

        let gw_st = g.gateway_win.stats();
        let pub_sts: Vec<TargetStats> = g.public_wins.iter().map(|w| w.stats()).collect();
        let dns_st = g.dns_win.stats();
        let https_st = g.https_win.stats();

        let prev_state = g.state;
        let (next_state, icmp_filtered) =
            classify_network_signals(&gw_st, &pub_sts, &dns_st, &https_st, prev_state);
        g.icmp_filtered = icmp_filtered;

        // Compute aggregate RTT & packet loss for rollups and incident records
        let pub_rtts: Vec<f32> = pub_sts.iter().filter_map(|t| t.avg_rtt_ms).collect();
        let avg_rtt = if pub_rtts.is_empty() {
            https_st.avg_rtt_ms
        } else {
            Some(((pub_rtts.iter().sum::<f32>() / pub_rtts.len() as f32) * 10.0).round() / 10.0)
        };
        let max_rtt = pub_sts
            .iter()
            .filter_map(|t| t.max_rtt_ms)
            .reduce(f32::max)
            .or(https_st.max_rtt_ms);
        let loss_pct = if icmp_filtered {
            0.0
        } else {
            pub_sts
                .iter()
                .map(|t| t.packet_loss_pct)
                .fold(0.0f32, f32::max)
                .max(gw_st.packet_loss_pct)
        };
        let max_consec_fail = pub_sts
            .iter()
            .map(|t| t.consecutive_failures)
            .max()
            .unwrap_or(0)
            .max(gw_st.consecutive_failures)
            .max(dns_st.consecutive_failures)
            .max(https_st.consecutive_failures);

        // Update 1-minute aggregated rollup bucket (bounded in memory, flushed periodically)
        let bucket_min = now_ms / 60_000;
        let is_healthy_now = matches!(
            next_state,
            NetworkHealthState::Healthy | NetworkHealthState::Recovered
        );
        if let Some(last) = g.rollups.last_mut().filter(|b| b.bucket_epoch_min == bucket_min) {
            last.total_samples += 1;
            if is_healthy_now {
                last.healthy_samples += 1;
            }
            if let Some(r) = avg_rtt {
                last.avg_rtt_ms = Some(match last.avg_rtt_ms {
                    Some(prev) => ((prev * 0.7 + r * 0.3) * 10.0).round() / 10.0,
                    None => r,
                });
            }
            last.packet_loss_pct = loss_pct;
        } else {
            g.rollups.push(NetworkRollupBucket {
                bucket_epoch_min: bucket_min,
                avg_rtt_ms: avg_rtt,
                packet_loss_pct: loss_pct,
                healthy_samples: if is_healthy_now { 1 } else { 0 },
                total_samples: 1,
            });
            while g.rollups.len() > MAX_ROLLUP_BUCKETS {
                g.rollups.remove(0);
            }
        }

        // Handle Incident Lifecycle & Deduplicated Events
        if next_state.is_incident() {
            let (title, body, affected) = build_incident_copy(next_state, &gw_st, avg_rtt, loss_pct);
            let sev = next_state.severity().to_string();
            let gw_str = if gw_st.consecutive_failures >= 2 { "unreachable" } else if gw_st.sent > 0 { "ok" } else { "unknown" };
            let pub_str = if icmp_filtered {
                "icmp_filtered"
            } else if pub_sts.iter().all(|t| t.consecutive_failures >= 2) {
                "unreachable"
            } else if loss_pct >= 5.0 {
                "degraded"
            } else {
                "ok"
            };
            let dns_str = if dns_st.consecutive_failures >= 2 { "failed" } else if dns_st.sent > 0 { "ok" } else { "unknown" };
            let https_str = if https_st.consecutive_failures >= 2 { "failed" } else if https_st.sent > 0 { "ok" } else { "unknown" };

            if let Some(ref mut inc) = g.active_incident {
                let escalated = severity_rank(&sev) > severity_rank(&inc.severity)
                    || (severity_rank(&sev) == severity_rank(&inc.severity) && inc.category != next_state);
                inc.last_observed_ms = now_ms;
                inc.duration_sec = now_ms.saturating_sub(inc.first_observed_ms) / 1000;
                inc.avg_rtt_ms = avg_rtt;
                inc.max_rtt_ms = max_rtt;
                inc.packet_loss_pct = loss_pct;
                inc.consecutive_failures = max_consec_fail;
                inc.gateway_status = gw_str.to_string();
                inc.public_status = pub_str.to_string();
                inc.dns_status = dns_str.to_string();
                inc.https_status = https_str.to_string();
                inc.evidence_summary = body.clone();
                if escalated {
                    inc.category = next_state;
                    inc.severity = sev.clone();
                    inc.affected_target = affected.clone();
                    let ev = SystemHealthEvent {
                        id: format!("she-{now_ms}"),
                        event_type: "network.incident_updated".to_string(),
                        dedup_key: format!("net-incident:{}", inc.id),
                        severity: sev,
                        title,
                        body,
                        source: "system".to_string(),
                        timestamp_ms: now_ms,
                        incident_id: Some(inc.id.clone()),
                        target_tab: "device".to_string(),
                    };
                    events.push(ev);
                    should_persist = true;
                }
            } else {
                let inc_id = format!("net-{now_ms}");
                let inc = NetworkIncident {
                    id: inc_id.clone(),
                    category: next_state,
                    severity: sev.clone(),
                    first_observed_ms: now_ms,
                    last_observed_ms: now_ms,
                    detected_ms: now_ms,
                    recovered_ms: None,
                    affected_target: affected,
                    gateway_status: gw_str.to_string(),
                    public_status: pub_str.to_string(),
                    dns_status: dns_str.to_string(),
                    https_status: https_str.to_string(),
                    avg_rtt_ms: avg_rtt,
                    max_rtt_ms: max_rtt,
                    packet_loss_pct: loss_pct,
                    consecutive_failures: max_consec_fail,
                    duration_sec: 0,
                    recovery_result: None,
                    evidence_summary: body.clone(),
                    active: true,
                };
                g.active_incident = Some(inc);
                let ev = SystemHealthEvent {
                    id: format!("she-{now_ms}"),
                    event_type: "network.incident_detected".to_string(),
                    dedup_key: format!("net-incident:{inc_id}"),
                    severity: sev,
                    title,
                    body,
                    source: "system".to_string(),
                    timestamp_ms: now_ms,
                    incident_id: Some(inc_id),
                    target_tab: "device".to_string(),
                };
                events.push(ev);
                should_persist = true;
            }
        } else if next_state == NetworkHealthState::Recovered {
            if let Some(mut inc) = g.active_incident.take() {
                inc.active = false;
                inc.recovered_ms = Some(now_ms);
                inc.last_observed_ms = now_ms;
                inc.duration_sec = now_ms.saturating_sub(inc.first_observed_ms) / 1000;
                inc.recovery_result = Some(match avg_rtt {
                    Some(r) => format!("Recovered ({r:.0} ms avg RTT)"),
                    None => "Recovered".to_string(),
                });
                let body = match avg_rtt {
                    Some(r) => format!(
                        "Network connectivity has recovered after {}s. Current average RTT is {:.0} ms.",
                        inc.duration_sec, r
                    ),
                    None => format!(
                        "Network connectivity has recovered after {}s.",
                        inc.duration_sec
                    ),
                };
                let inc_id = inc.id.clone();
                g.incidents.insert(0, inc);
                if g.incidents.len() > MAX_INCIDENTS {
                    g.incidents.truncate(MAX_INCIDENTS);
                }
                events.push(SystemHealthEvent {
                    id: format!("she-rec-{now_ms}"),
                    event_type: "network.recovered".to_string(),
                    dedup_key: format!("net-incident:{inc_id}:recovered"),
                    severity: "resolved".to_string(),
                    title: "Network Recovered".to_string(),
                    body,
                    source: "system".to_string(),
                    timestamp_ms: now_ms,
                    incident_id: Some(inc_id),
                    target_tab: "device".to_string(),
                });
                // Clear old outage failure samples from the short probe windows on confirmed recovery
                // (historical rollups & incident ledger remain preserved) so the next healthy probe
                // does not immediately re-trigger PacketLoss on the already-resolved outage.
                g.gateway_win.samples.retain(|s| s.ok);
                for w in &mut g.public_wins {
                    w.samples.retain(|s| s.ok);
                }
                g.dns_win.samples.retain(|s| s.ok);
                g.https_win.samples.retain(|s| s.ok);
                should_persist = true;
            }
        }

        // Transition Recovered -> Healthy after emitting the recovery event
        g.state = if next_state == NetworkHealthState::Recovered {
            NetworkHealthState::Healthy
        } else {
            next_state
        };
        g.monitoring_interval_sec = if g.state.is_incident() || g.state == NetworkHealthState::Recovering {
            5
        } else {
            10
        };

        for ev in &events {
            g.recent_events.push_front(ev.clone());
            while g.recent_events.len() > MAX_DIAG_EVENTS {
                g.recent_events.pop_back();
            }
        }

        // Persist on incident transitions OR every 5 minutes for rollup durability
        if should_persist || g.last_persist_at.elapsed() >= Duration::from_secs(300) {
            g.last_persist_at = Instant::now();
            let mut all_incidents = g.incidents.clone();
            if let Some(ref active) = g.active_incident {
                all_incidents.insert(0, active.clone());
            }
            let payload = PersistedNetworkHistory {
                incidents: all_incidents,
                rollups: g.rollups.clone(),
            };
            let path = g.history_path.clone();
            drop(g);
            persist_history_atomic(&path, &payload);
        }

        events
    }

    /// Evaluate sustained hardware & Friday-process resource thresholds (Phase 8 & 10).
    /// Requires sustained duration so transient CPU/GPU spikes never spam alerts.
    pub fn evaluate_resource_alerts(
        &self,
        metrics: &LocalDeviceMetrics,
        friday_ram_mb: f32,
        storage_total_kb: f32,
    ) -> Vec<SystemHealthEvent> {
        let now = Instant::now();
        let now_ms = now_epoch_ms();
        let mut out = Vec::new();
        let mut g = self.inner.lock().unwrap();
        g.friday_process_ram_mb = (friday_ram_mb * 10.0).round() / 10.0;
        g.storage_total_kb = (storage_total_kb * 10.0).round() / 10.0;

        let cooldown = Duration::from_secs(300);
        let can_alert = |map: &HashMap<String, Instant>, key: &str| -> bool {
            map.get(key)
                .map(|t| now.duration_since(*t) >= cooldown)
                .unwrap_or(true)
        };

        // 1. Sustained high CPU (>= 92% for >= 30s)
        if metrics.cpu_percent >= 92.0 {
            let since = *g.resource_tracker.cpu_high_since.get_or_insert(now);
            if now.duration_since(since) >= Duration::from_secs(30)
                && can_alert(&g.resource_tracker.last_alert_at, "sys:cpu")
            {
                g.resource_tracker.last_alert_at.insert("sys:cpu".to_string(), now);
                out.push(SystemHealthEvent {
                    id: format!("she-cpu-{now_ms}"),
                    event_type: "system.cpu_warning".to_string(),
                    dedup_key: "system:cpu_warning".to_string(),
                    severity: "important".to_string(),
                    title: "Sustained High CPU Load".to_string(),
                    body: format!("CPU utilization has remained above 92% (currently {:.0}%).", metrics.cpu_percent),
                    source: "system".to_string(),
                    timestamp_ms: now_ms,
                    incident_id: None,
                    target_tab: "device".to_string(),
                });
            }
        } else {
            g.resource_tracker.cpu_high_since = None;
        }

        // 2. Critical available RAM (>= 92% or < 1.2 GB free for >= 30s)
        let free_gb = (metrics.ram_total_gb - metrics.ram_used_gb).max(0.0);
        if metrics.ram_total_gb > 0.0 && (metrics.ram_percent >= 92.0 || free_gb < 1.2) {
            let since = *g.resource_tracker.ram_high_since.get_or_insert(now);
            if now.duration_since(since) >= Duration::from_secs(30)
                && can_alert(&g.resource_tracker.last_alert_at, "sys:ram")
            {
                g.resource_tracker.last_alert_at.insert("sys:ram".to_string(), now);
                out.push(SystemHealthEvent {
                    id: format!("she-ram-{now_ms}"),
                    event_type: "system.memory_warning".to_string(),
                    dedup_key: "system:memory_warning".to_string(),
                    severity: "critical".to_string(),
                    title: "Critical Memory Pressure".to_string(),
                    body: format!(
                        "RAM is at {:.0}% ({:.1} GB free of {:.0} GB).",
                        metrics.ram_percent, free_gb, metrics.ram_total_gb
                    ),
                    source: "system".to_string(),
                    timestamp_ms: now_ms,
                    incident_id: None,
                    target_tab: "device".to_string(),
                });
            }
        } else {
            g.resource_tracker.ram_high_since = None;
        }

        // 3. GPU thermal / VRAM pressure (>= 86C or >= 94% VRAM for >= 20s)
        let gpu_hot = metrics.gpu.available && metrics.gpu.temperature_c.map(|t| t >= 86.0).unwrap_or(false);
        let vram_pct = match (metrics.gpu.memory_used_mb, metrics.gpu.memory_total_mb) {
            (Some(u), Some(t)) if t > 0 => (u as f32 / t as f32) * 100.0,
            _ => 0.0,
        };
        if gpu_hot || vram_pct >= 94.0 {
            let since = *g.resource_tracker.gpu_high_since.get_or_insert(now);
            if now.duration_since(since) >= Duration::from_secs(20)
                && can_alert(&g.resource_tracker.last_alert_at, "sys:gpu")
            {
                g.resource_tracker.last_alert_at.insert("sys:gpu".to_string(), now);
                let detail = if gpu_hot {
                    format!("GPU temperature at {:.0}°C.", metrics.gpu.temperature_c.unwrap_or(0.0))
                } else {
                    format!("GPU VRAM at {:.0}%.", vram_pct)
                };
                out.push(SystemHealthEvent {
                    id: format!("she-gpu-{now_ms}"),
                    event_type: "system.gpu_warning".to_string(),
                    dedup_key: "system:gpu_warning".to_string(),
                    severity: "important".to_string(),
                    title: "GPU Pressure Detected".to_string(),
                    body: detail,
                    source: "system".to_string(),
                    timestamp_ms: now_ms,
                    incident_id: None,
                    target_tab: "device".to_string(),
                });
            }
        } else {
            g.resource_tracker.gpu_high_since = None;
        }

        // 4. Low disk space (>= 94% full or < 10 GB free for >= 60s)
        let low_disk = metrics
            .disks
            .iter()
            .find(|d| d.total_gb >= 20.0 && (d.percent >= 94.0 || (d.total_gb - d.used_gb) < 10.0));
        if let Some(d) = low_disk {
            let since = *g.resource_tracker.disk_low_since.get_or_insert(now);
            if now.duration_since(since) >= Duration::from_secs(60)
                && can_alert(&g.resource_tracker.last_alert_at, "sys:disk")
            {
                g.resource_tracker.last_alert_at.insert("sys:disk".to_string(), now);
                let avail = (d.total_gb - d.used_gb).max(0.0);
                out.push(SystemHealthEvent {
                    id: format!("she-disk-{now_ms}"),
                    event_type: "system.disk_warning".to_string(),
                    dedup_key: format!("system:disk_warning:{}", d.mount),
                    severity: "important".to_string(),
                    title: format!("Low Disk Space ({})", d.mount.trim_end_matches('\\')),
                    body: format!("{:.1} GB free ({:.0}% used).", avail, d.percent),
                    source: "system".to_string(),
                    timestamp_ms: now_ms,
                    incident_id: None,
                    target_tab: "device".to_string(),
                });
            }
        } else {
            g.resource_tracker.disk_low_since = None;
        }

        // 5. Unexpected Friday native process RAM growth (>= 350 MB sustained >= 60s)
        if friday_ram_mb >= 350.0 {
            let since = *g.resource_tracker.app_ram_high_since.get_or_insert(now);
            if now.duration_since(since) >= Duration::from_secs(60)
                && can_alert(&g.resource_tracker.last_alert_at, "app:ram")
            {
                g.resource_tracker.last_alert_at.insert("app:ram".to_string(), now);
                out.push(SystemHealthEvent {
                    id: format!("she-app-{now_ms}"),
                    event_type: "application.resource_warning".to_string(),
                    dedup_key: "application:resource_warning".to_string(),
                    severity: "important".to_string(),
                    title: "Elevated Friday Memory Usage".to_string(),
                    body: format!("Friday desktop process memory has remained at {:.0} MB.", friday_ram_mb),
                    source: "system".to_string(),
                    timestamp_ms: now_ms,
                    incident_id: None,
                    target_tab: "device".to_string(),
                });
            }
        } else {
            g.resource_tracker.app_ram_high_since = None;
        }

        for ev in &out {
            g.recent_events.push_front(ev.clone());
            while g.recent_events.len() > MAX_DIAG_EVENTS {
                g.recent_events.pop_back();
            }
        }

        out
    }

    pub fn snapshot(&self) -> NetworkHealthSnapshot {
        let now_ms = now_epoch_ms();
        let g = self.inner.lock().unwrap();
        let gw_st = g.gateway_win.stats();
        let pub_sts: Vec<TargetStats> = g.public_wins.iter().map(|w| w.stats()).collect();
        let dns_st = g.dns_win.stats();
        let https_st = g.https_win.stats();

        let pub_rtts: Vec<f32> = pub_sts.iter().filter_map(|t| t.avg_rtt_ms).collect();
        let avg_rtt_ms = if pub_rtts.is_empty() {
            https_st.avg_rtt_ms
        } else {
            Some(((pub_rtts.iter().sum::<f32>() / pub_rtts.len() as f32) * 10.0).round() / 10.0)
        };
        let jitter_ms = pub_sts
            .iter()
            .filter_map(|t| t.jitter_ms)
            .reduce(f32::max);
        let packet_loss_pct = if g.icmp_filtered {
            0.0
        } else {
            pub_sts
                .iter()
                .map(|t| t.packet_loss_pct)
                .fold(0.0f32, f32::max)
                .max(gw_st.packet_loss_pct)
        };

        let stale = g.last_probe_ms == 0 || now_ms.saturating_sub(g.last_probe_ms) > 45_000;

        let (h_sum, t_sum): (u32, u32) = g
            .rollups
            .iter()
            .fold((0, 0), |(h, t), b| (h + b.healthy_samples, t + b.total_samples));
        let daily_availability_pct = if t_sum == 0 {
            if g.state == NetworkHealthState::Healthy { 100.0 } else { 0.0 }
        } else {
            (((h_sum as f32) / (t_sum as f32)) * 1000.0).round() / 10.0
        };

        let mut recent_incidents = Vec::new();
        if let Some(ref act) = g.active_incident {
            let mut copy = act.clone();
            copy.duration_sec = now_ms.saturating_sub(copy.first_observed_ms) / 1000;
            recent_incidents.push(copy);
        }
        recent_incidents.extend(g.incidents.iter().take(20).cloned());

        NetworkHealthSnapshot {
            state: g.state,
            state_label: g.state.label().to_string(),
            severity: g.state.severity().to_string(),
            gateway_ip: g.gateway_ip.clone(),
            gateway: gw_st,
            public_targets: pub_sts,
            dns: dns_st,
            https: https_st,
            avg_rtt_ms,
            jitter_ms,
            packet_loss_pct,
            icmp_filtered: g.icmp_filtered,
            last_probe_ms: g.last_probe_ms,
            last_success_ms: g.last_success_ms,
            stale,
            daily_availability_pct,
            active_incident: g.active_incident.clone(),
            recent_incidents,
            rollups: g.rollups.clone(),
            monitoring_interval_sec: g.monitoring_interval_sec,
        }
    }

    pub fn diagnostics(&self) -> SystemHealthDiagnostics {
        let g = self.inner.lock().unwrap();
        SystemHealthDiagnostics {
            monitoring_active: g.probe_count > 0,
            probe_count: g.probe_count,
            probe_error_count: g.probe_error_count,
            last_probe_exec_ms: g.last_probe_exec_ms,
            sampling_interval_sec: g.monitoring_interval_sec,
            active_incident_count: usize::from(g.active_incident.is_some()),
            total_incident_count: g.incidents.len() + usize::from(g.active_incident.is_some()),
            friday_process_ram_mb: g.friday_process_ram_mb,
            storage_total_kb: g.storage_total_kb,
            recent_events: g.recent_events.iter().cloned().collect(),
            last_error: g.last_error.clone(),
        }
    }
}

fn severity_rank(s: &str) -> u8 {
    match s {
        "critical" => 3,
        "important" => 2,
        "resolved" => 1,
        _ => 0,
    }
}

fn build_incident_copy(
    state: NetworkHealthState,
    gw: &TargetStats,
    avg_rtt: Option<f32>,
    loss_pct: f32,
) -> (String, String, String) {
    match state {
        NetworkHealthState::GatewayUnreachable => (
            "Local Gateway Unreachable".to_string(),
            format!(
                "Local gateway ({}) is unreachable. Check your Wi-Fi or Ethernet connection.",
                gw.target
            ),
            gw.target.clone(),
        ),
        NetworkHealthState::ExternalUnavailable => (
            "Internet Connectivity Unavailable".to_string(),
            format!(
                "Internet connectivity appears unavailable. Local gateway ({}) remains reachable.",
                gw.target
            ),
            "8.8.8.8, 1.1.1.1".to_string(),
        ),
        NetworkHealthState::DnsDegraded => (
            "DNS Resolution Failing".to_string(),
            "DNS resolution is failing while external IP connectivity remains available.".to_string(),
            "OS DNS Resolver".to_string(),
        ),
        NetworkHealthState::HttpsUnavailable => (
            "HTTPS Connectivity Failing".to_string(),
            "Application-layer HTTPS checks are failing while IP/DNS probes remain reachable.".to_string(),
            "HTTPS".to_string(),
        ),
        NetworkHealthState::Intermittent => (
            "Intermittent Connectivity".to_string(),
            format!(
                "Severe network instability detected ({:.1}% packet loss over the recent monitoring window).",
                loss_pct
            ),
            "Public IPs".to_string(),
        ),
        NetworkHealthState::PacketLoss => (
            "Network Packet Loss".to_string(),
            format!(
                "Network instability detected. Approximately {:.1}% packet loss over the recent monitoring window.",
                loss_pct
            ),
            "Public IPs".to_string(),
        ),
        NetworkHealthState::HighLatency => (
            "High Network Latency".to_string(),
            format!(
                "Network latency is high. Average RTT is {:.0} ms.",
                avg_rtt.unwrap_or(0.0)
            ),
            "Public IPs".to_string(),
        ),
        NetworkHealthState::ElevatedLatency => (
            "Elevated Network Latency".to_string(),
            format!(
                "Network latency is elevated. Average RTT is {:.0} ms.",
                avg_rtt.unwrap_or(0.0)
            ),
            "Public IPs".to_string(),
        ),
        _ => (
            "Network Health Notice".to_string(),
            "Network status changed.".to_string(),
            "Network".to_string(),
        ),
    }
}

fn persist_history_atomic(path: &PathBuf, data: &PersistedNetworkHistory) {
    if let Some(parent) = path.parent() {
        let _ = fs::create_dir_all(parent);
    }
    let tmp = path.with_extension("json.tmp");
    if let Ok(text) = serde_json::to_string_pretty(data) {
        if fs::write(&tmp, text).is_ok() {
            let _ = fs::rename(&tmp, path);
        }
    }
}

/// Measure Friday's current process working set (MB) + total `%APPDATA%\friday-desktop` size (KB).
pub fn sample_friday_footprint() -> (f32, f32) {
    let mut ram_mb = 0.0f32;
    #[cfg(windows)]
    {
        use sysinfo::{Pid, ProcessRefreshKind, ProcessesToUpdate, System};
        let pid = Pid::from_u32(std::process::id());
        let mut sys = System::new();
        sys.refresh_processes_specifics(
            ProcessesToUpdate::Some(&[pid]),
            false,
            ProcessRefreshKind::nothing().with_memory(),
        );
        if let Some(proc) = sys.process(pid) {
            ram_mb = (proc.memory() as f32) / (1024.0 * 1024.0);
        }
    }
    let mut storage_bytes: u64 = 0;
    if let Some(dir) = incident_history_path().parent() {
        fn walk_bytes(p: &std::path::Path, acc: &mut u64, depth: u8) {
            if depth > 2 {
                return;
            }
            if let Ok(rd) = fs::read_dir(p) {
                for ent in rd.flatten() {
                    if let Ok(md) = ent.metadata() {
                        if md.is_file() {
                            *acc = acc.saturating_add(md.len());
                        } else if md.is_dir() {
                            walk_bytes(&ent.path(), acc, depth + 1);
                        }
                    }
                }
            }
        }
        walk_bytes(dir, &mut storage_bytes, 0);
    }
    (ram_mb, (storage_bytes as f32) / 1024.0)
}

#[cfg(test)]
mod tests {
    use super::*;

    fn ok_sample(rtt: f32) -> ProbeSample {
        ProbeSample {
            timestamp_ms: now_epoch_ms(),
            ok: true,
            rtt_ms: Some(rtt),
            failure: ProbeFailureKind::None,
        }
    }

    fn fail_sample(kind: ProbeFailureKind) -> ProbeSample {
        ProbeSample {
            timestamp_ms: now_epoch_ms(),
            ok: false,
            rtt_ms: None,
            failure: kind,
        }
    }

    #[test]
    fn single_failed_probe_does_not_create_incident_or_false_packet_loss() {
        let tmp = std::env::temp_dir().join(format!("friday_net_t1_{}.json", now_epoch_ms()));
        let mon = NetworkHealthMonitor::with_history_path(tmp.clone());

        // 2 healthy probes then 1 single transient failure -> stays Healthy, 0% reported loss, 0 incidents
        for _ in 0..2 {
            let ev = mon.apply_probe_results(
                Some("192.168.0.1".into()),
                Some(ok_sample(2.0)),
                vec![("8.8.8.8".into(), ok_sample(22.0)), ("1.1.1.1".into(), ok_sample(18.0))],
                Some(ok_sample(15.0)),
                Some(ok_sample(40.0)),
                30,
            );
            assert!(ev.is_empty());
        }
        let ev = mon.apply_probe_results(
            Some("192.168.0.1".into()),
            Some(ok_sample(2.0)),
            vec![("8.8.8.8".into(), fail_sample(ProbeFailureKind::Timeout)), ("1.1.1.1".into(), ok_sample(19.0))],
            None,
            None,
            30,
        );
        assert!(ev.is_empty());
        let snap = mon.snapshot();
        assert_eq!(snap.state, NetworkHealthState::Healthy);
        assert_eq!(snap.packet_loss_pct, 0.0);
        assert!(snap.active_incident.is_none());
        let _ = fs::remove_file(&tmp);
    }

    #[test]
    fn icmp_blocked_while_https_works_is_not_classified_as_internet_outage() {
        let tmp = std::env::temp_dir().join(format!("friday_net_t2_{}.json", now_epoch_ms()));
        let mon = NetworkHealthMonitor::with_history_path(tmp.clone());

        for _ in 0..3 {
            let ev = mon.apply_probe_results(
                Some("192.168.0.1".into()),
                Some(ok_sample(1.5)),
                vec![
                    ("8.8.8.8".into(), fail_sample(ProbeFailureKind::Timeout)),
                    ("1.1.1.1".into(), fail_sample(ProbeFailureKind::Timeout)),
                ],
                Some(ok_sample(14.0)),
                Some(ok_sample(42.0)),
                40,
            );
            assert!(ev.is_empty());
        }
        let snap = mon.snapshot();
        assert_eq!(snap.state, NetworkHealthState::Healthy);
        assert!(snap.icmp_filtered);
        assert!(snap.active_incident.is_none());
        let _ = fs::remove_file(&tmp);
    }

    #[test]
    fn distinguishes_gateway_unreachable_vs_external_vs_dns_and_deduplicates_recovery() {
        let tmp = std::env::temp_dir().join(format!("friday_net_t3_{}.json", now_epoch_ms()));
        let mon = NetworkHealthMonitor::with_history_path(tmp.clone());

        // 2 consecutive DNS failures while public IPs work -> DnsDegraded (1 incident created)
        mon.apply_probe_results(
            Some("192.168.0.1".into()),
            Some(ok_sample(2.0)),
            vec![("8.8.8.8".into(), ok_sample(20.0)), ("1.1.1.1".into(), ok_sample(21.0))],
            Some(fail_sample(ProbeFailureKind::DnsFailed)),
            None,
            25,
        );
        let ev2 = mon.apply_probe_results(
            Some("192.168.0.1".into()),
            Some(ok_sample(2.0)),
            vec![("8.8.8.8".into(), ok_sample(20.0)), ("1.1.1.1".into(), ok_sample(21.0))],
            Some(fail_sample(ProbeFailureKind::DnsFailed)),
            None,
            25,
        );
        assert_eq!(ev2.len(), 1);
        assert_eq!(ev2[0].event_type, "network.incident_detected");
        assert_eq!(mon.snapshot().state, NetworkHealthState::DnsDegraded);

        // Repeat same failure -> ZERO duplicate notifications!
        let ev3 = mon.apply_probe_results(
            Some("192.168.0.1".into()),
            Some(ok_sample(2.0)),
            vec![("8.8.8.8".into(), ok_sample(20.0)), ("1.1.1.1".into(), ok_sample(21.0))],
            Some(fail_sample(ProbeFailureKind::DnsFailed)),
            None,
            25,
        );
        assert!(ev3.is_empty());

        // Escalate to GatewayUnreachable (2 consecutive gateway + public + https failures) -> updates SAME incident!
        for _ in 0..2 {
            mon.apply_probe_results(
                Some("192.168.0.1".into()),
                Some(fail_sample(ProbeFailureKind::Timeout)),
                vec![
                    ("8.8.8.8".into(), fail_sample(ProbeFailureKind::Timeout)),
                    ("1.1.1.1".into(), fail_sample(ProbeFailureKind::Timeout)),
                ],
                Some(fail_sample(ProbeFailureKind::DnsFailed)),
                Some(fail_sample(ProbeFailureKind::HttpsTimeout)),
                35,
            );
        }
        assert_eq!(mon.snapshot().state, NetworkHealthState::GatewayUnreachable);
        assert_eq!(mon.snapshot().active_incident.as_ref().unwrap().severity, "critical");

        // Recovery requires 2 consecutive healthy probes (hysteresis)
        let rec1 = mon.apply_probe_results(
            Some("192.168.0.1".into()),
            Some(ok_sample(2.0)),
            vec![("8.8.8.8".into(), ok_sample(23.0)), ("1.1.1.1".into(), ok_sample(20.0))],
            Some(ok_sample(14.0)),
            Some(ok_sample(45.0)),
            20,
        );
        assert!(rec1.is_empty());
        assert_eq!(mon.snapshot().state, NetworkHealthState::Recovering);

        let rec2 = mon.apply_probe_results(
            Some("192.168.0.1".into()),
            Some(ok_sample(2.0)),
            vec![("8.8.8.8".into(), ok_sample(24.0)), ("1.1.1.1".into(), ok_sample(21.0))],
            Some(ok_sample(13.0)),
            Some(ok_sample(42.0)),
            20,
        );
        assert_eq!(rec2.len(), 1);
        assert_eq!(rec2[0].event_type, "network.recovered");
        assert_eq!(mon.snapshot().state, NetworkHealthState::Healthy);
        assert!(mon.snapshot().active_incident.is_none());
        assert_eq!(mon.snapshot().recent_incidents.len(), 1);
        let _ = fs::remove_file(&tmp);
    }

    fn fake_metrics(cpu: f32, ram: f32, gpu_util: f32, gpu_temp: f32, disk_pct: f32) -> LocalDeviceMetrics {
        use crate::device_monitor::{BatteryMetric, DiskMetric, GpuMetric};
        LocalDeviceMetrics {
            device_name: "TestPC".into(),
            os_name: "Windows 11".into(),
            cpu_brand: "Ryzen".into(),
            cpu_percent: cpu,
            cpu_freq_mhz: Some(3600),
            cpu_temp_c: Some(55.0),
            ram_used_gb: 16.0 * (ram / 100.0),
            ram_total_gb: 16.0,
            ram_percent: ram,
            fps: None,
            frametime_ms: None,
            fps_provider: "none".into(),
            gpu: GpuMetric {
                available: true,
                name: "RTX 2060".into(),
                utilization_percent: Some(gpu_util),
                temperature_c: Some(gpu_temp),
                ..Default::default()
            },
            disks: vec![DiskMetric {
                mount: "C:\\".into(),
                used_gb: 500.0 * (disk_pct / 100.0),
                total_gb: 500.0,
                percent: disk_pct,
            }],
            battery: BatteryMetric {
                present: false,
                percent: None,
                charging: false,
                status_label: "AC".into(),
            },
            network_online: true,
            net_rx_kbps: 10.0,
            net_tx_kbps: 2.0,
            fullscreen_active: false,
        }
    }

    #[test]
    fn sustained_resource_warning_ignores_transient_spikes() {
        let tmp = std::env::temp_dir().join(format!("friday_net_t4_{}.json", now_epoch_ms()));
        let mon = NetworkHealthMonitor::with_history_path(tmp.clone());

        // Single high CPU/RAM/GPU/Disk spike MUST NOT fire any alert (requires sustained duration >= 60s/90s/120s)
        let spike = fake_metrics(96.0, 95.0, 98.0, 89.0, 96.0);
        let ev1 = mon.evaluate_resource_alerts(&spike, 500.0, 2000.0);
        assert!(ev1.is_empty(), "transient 1-sample resource spike must not emit alerts");

        // Returning below threshold resets sustained timers cleanly
        let calm = fake_metrics(22.0, 55.0, 15.0, 48.0, 60.0);
        let ev2 = mon.evaluate_resource_alerts(&calm, 42.0, 1200.0);
        assert!(ev2.is_empty());

        let diag = mon.diagnostics();
        assert_eq!(diag.friday_process_ram_mb, 42.0);
        let _ = fs::remove_file(&tmp);
    }

    #[cfg(windows)]
    #[test]
    fn live_windows_gateway_and_icmp_dns_https_probes_work_natively() {
        let gw = discover_default_gateway();
        println!("LIVE_WIN_GATEWAY={:?}", gw);
        if let Some(ip) = gw {
            let s = icmp_ping_ipv4(&ip, 1500);
            println!("LIVE_GW_ICMP={:?}", s);
            assert!(s.ok || s.failure != ProbeFailureKind::IcmpUnsupported);
        }
        let pub_s = icmp_ping_ipv4("1.1.1.1", 2000);
        println!("LIVE_1111_ICMP={:?}", pub_s);
        assert!(pub_s.failure != ProbeFailureKind::IcmpUnsupported);

        let rt = tokio::runtime::Builder::new_current_thread()
            .enable_all()
            .build()
            .unwrap();
        let (dns_s, https_s) = rt.block_on(async {
            let d = probe_dns(DEFAULT_DNS_TARGETS[0], 2500).await;
            let client = reqwest::Client::builder()
                .timeout(Duration::from_millis(3500))
                .build()
                .unwrap();
            let h = probe_https(&client, DEFAULT_HTTPS_URL, 3500).await;
            (d, h)
        });
        println!("LIVE_DNS={:?}", dns_s);
        println!("LIVE_HTTPS={:?}", https_s);
        assert!(dns_s.timestamp_ms > 0);
        assert!(https_s.timestamp_ms > 0);
    }
}
