use reqwest::Client;
use serde::{Deserialize, Serialize};
use std::collections::HashMap;
use std::fs;
use std::path::PathBuf;
use std::time::{Duration, SystemTime, UNIX_EPOCH};

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct LyricsResult {
    pub found: bool,
    pub track_name: String,
    pub artist_name: String,
    pub album_name: String,
    pub synced_lyrics: Option<String>,
    pub plain_lyrics: Option<String>,
    pub instrumental: bool,
    pub source: String,
    pub cached: bool,
    pub fetched_at_sec: u64,
}

#[derive(Debug, Deserialize)]
#[serde(rename_all = "camelCase")]
struct LrcLibResponse {
    track_name: Option<String>,
    artist_name: Option<String>,
    album_name: Option<String>,
    synced_lyrics: Option<String>,
    plain_lyrics: Option<String>,
    instrumental: Option<bool>,
}

const CACHE_TTL_SEC: u64 = 7 * 24 * 3600;

fn now_sec() -> u64 {
    SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map(|d| d.as_secs())
        .unwrap_or(0)
}

fn cache_path() -> PathBuf {
    #[cfg(windows)]
    let base = std::env::var("APPDATA")
        .map(PathBuf::from)
        .unwrap_or_else(|_| PathBuf::from("."));
    #[cfg(not(windows))]
    let base = std::env::var("HOME")
        .map(|h| PathBuf::from(h).join(".config"))
        .unwrap_or_else(|_| PathBuf::from("."));

    base.join("friday-desktop").join("lyrics_cache.json")
}

fn load_cache() -> HashMap<String, LyricsResult> {
    fs::read_to_string(cache_path())
        .ok()
        .and_then(|raw| serde_json::from_str::<HashMap<String, LyricsResult>>(&raw).ok())
        .unwrap_or_default()
}

fn save_cache(map: &HashMap<String, LyricsResult>) {
    let path = cache_path();
    if let Some(parent) = path.parent() {
        let _ = fs::create_dir_all(parent);
    }
    if let Ok(json) = serde_json::to_string(map) {
        let _ = fs::write(&path, json);
    }
}

fn make_cache_key(title: &str, artist: &str) -> String {
    format!(
        "{}::{}",
        title.trim().to_lowercase(),
        artist.trim().to_lowercase()
    )
}

/// Fetch synchronized (LRC) and plain lyrics from LRCLIB (open, documented API) with 7-day local cache.
pub async fn fetch_lyrics(
    title: String,
    artist: String,
    album: Option<String>,
    duration_sec: Option<u32>,
) -> Result<LyricsResult, String> {
    let clean_title = title.trim().to_string();
    let clean_artist = artist.trim().to_string();
    if clean_title.is_empty() {
        return Ok(LyricsResult {
            found: false,
            track_name: clean_title,
            artist_name: clean_artist,
            album_name: album.unwrap_or_default(),
            synced_lyrics: None,
            plain_lyrics: None,
            instrumental: false,
            source: "LRCLIB".to_string(),
            cached: false,
            fetched_at_sec: now_sec(),
        });
    }

    let key = make_cache_key(&clean_title, &clean_artist);
    let mut cache = load_cache();
    if let Some(hit) = cache.get(&key) {
        if now_sec().saturating_sub(hit.fetched_at_sec) < CACHE_TTL_SEC {
            let mut copy = hit.clone();
            copy.cached = true;
            return Ok(copy);
        }
    }

    let client = Client::builder()
        .timeout(Duration::from_secs(10))
        .user_agent("FridayDesktop/0.2.0 (https://github.com/halfthew0rldaway/aoi)")
        .build()
        .map_err(|e| e.to_string())?;

    // 1. Exact lookup via /api/get (matches track, artist, album, duration to avoid wrong versions)
    let mut params: Vec<(&str, String)> = vec![
        ("track_name", clean_title.clone()),
        ("artist_name", clean_artist.clone()),
    ];
    if let Some(ref alb) = album {
        if !alb.trim().is_empty() {
            params.push(("album_name", alb.trim().to_string()));
        }
    }
    if let Some(dur) = duration_sec {
        if dur > 10 {
            params.push(("duration", dur.to_string()));
        }
    }

    let mut matched: Option<LrcLibResponse> = None;
    if let Ok(resp) = client
        .get("https://lrclib.net/api/get")
        .query(&params)
        .send()
        .await
    {
        if resp.status().is_success() {
            matched = resp.json::<LrcLibResponse>().await.ok();
        }
    }

    // 2. Fallback to /api/search if exact duration/album match wasn't found
    if matched.is_none() {
        let q = if clean_artist.is_empty() {
            clean_title.clone()
        } else {
            format!("{clean_title} {clean_artist}")
        };
        if let Ok(resp) = client
            .get("https://lrclib.net/api/search")
            .query(&[("q", q)])
            .send()
            .await
        {
            if resp.status().is_success() {
                if let Ok(list) = resp.json::<Vec<LrcLibResponse>>().await {
                    // Prefer entries with synced lyrics first
                    matched = list
                        .iter()
                        .position(|item| item.synced_lyrics.as_deref().is_some_and(|s| !s.trim().is_empty()))
                        .and_then(|idx| list.into_iter().nth(idx));
                }
            }
        }
    }

    let result = match matched {
        Some(item) => {
            let synced = item.synced_lyrics.filter(|s| !s.trim().is_empty());
            let plain = item.plain_lyrics.filter(|s| !s.trim().is_empty());
            let inst = item.instrumental.unwrap_or(false);
            LyricsResult {
                found: synced.is_some() || plain.is_some() || inst,
                track_name: item.track_name.unwrap_or(clean_title),
                artist_name: item.artist_name.unwrap_or(clean_artist),
                album_name: item.album_name.unwrap_or_else(|| album.unwrap_or_default()),
                synced_lyrics: synced,
                plain_lyrics: plain,
                instrumental: inst,
                source: "LRCLIB".to_string(),
                cached: false,
                fetched_at_sec: now_sec(),
            }
        }
        None => LyricsResult {
            found: false,
            track_name: clean_title,
            artist_name: clean_artist,
            album_name: album.unwrap_or_default(),
            synced_lyrics: None,
            plain_lyrics: None,
            instrumental: false,
            source: "LRCLIB".to_string(),
            cached: false,
            fetched_at_sec: now_sec(),
        },
    };

    if cache.len() > 120 {
        cache.clear();
    }
    cache.insert(key, result.clone());
    save_cache(&cache);
    Ok(result)
}
