"""Editorial Weather Intelligence & Provider Reconciliation Engine (`weather_intelligence.py`).

Pure domain module (never imports `friday_api` or `api.*`).
Transforms normalized weather data from `web_intel.weather.WeatherIntelligence`
(BMKG official forecasts, Open-Meteo model-derived current/hourly data, BMKG CAP
warnings) into:
  1. Concise, humanized Indonesian/English prose tailored to user intent.
  2. A structured `editorial_weather` Generative UI (`aoi-block`) payload for
     rich Memphis-inspired editorial rendering in Friday Chat.
  3. Honest, human-readable provider reconciliation & confidence metadata with
     zero raw API JSON or internal field names leaked into ordinary prose.
  4. Fresh follow-up context extraction and reuse across multi-turn chat.

Honesty invariants:
  - Never invents weather conditions, live traffic, ETA, or station observations.
  - Never averages incompatible forecast validity windows.
  - Never equates high rain probability with heavy rainfall intensity.
  - Never silently modifies user reminders or travel plans.
"""

from __future__ import annotations

import json
import re
from datetime import datetime, timedelta, timezone
from typing import Any

WIB = timezone(timedelta(hours=7))

_AOI_BLOCK_RE = re.compile(r"```aoi-block\s*\n(.*?)\n```", re.DOTALL | re.IGNORECASE)

_RAIN_WORDS_ID = ("hujan", "gerimis", "petir", "guntur", "badai")
_RAIN_WORDS_EN = ("rain", "drizzle", "shower", "thunder", "storm")

_INDONESIAN_MARKERS = re.compile(
    r"\b(?:cuaca|hujan|gerimis|gimana|bagaimana|sekarang|nanti|malam|malem|sore|pagi|siang|"
    r"besok|lusa|berangkat|pulang|aman|gak|nggak|enggak|tidak|bandingin|bandingkan|sama|"
    r"cek|aja|naik|motor|mobil|jalan|macet|kemungkinan|reda|berpotensi|peringatan|waspada|"
    r"di|ke|dari|gw|gue|aku|saya|lu|kamu|kapan|terakhir|kalau|kalo|buat)\b",
    re.IGNORECASE,
)

_FOLLOWUP_PATTERNS = re.compile(
    r"(?:^\s*(?:kalau|kalo|gimana\s+kalau|bagaimana\s+kalau|what\s+if|how\s+about)\b|"
    r"\bbandingin\s+sama\b|\bbandingkan\s+dengan\b|\bcompare\s+(?:it\s+)?(?:with|to)\b|"
    r"\b(?:cek|lihat|check)\s+[a-z\s]{2,28}\s+(?:aja|saja|only)\b|"
    r"\b(?:reda|berhenti|awet|lama|clear\s+up|stop\s+raining)\b|"
    r"\b(?:naik\s+motor|pake\s+motor|pakai\s+motor|ride|motorbike|car|mobil|jalan\s+kaki|walk)\b|"
    r"^\s*(?:jam|pukul|at)\s*\d{1,2}(?:[:.]\d{2})?\s*\??\s*$)",
    re.IGNORECASE,
)

_WMO_ID_LABELS: dict[str, str] = {
    "clear sky": "Cerah",
    "mainly clear": "Cerah berawan",
    "partly cloudy": "Berawan sebagian",
    "overcast": "Mendung",
    "fog": "Berkabut",
    "depositing rime fog": "Berkabut tebal",
    "light drizzle": "Gerimis ringan",
    "moderate drizzle": "Gerimis sedang",
    "dense drizzle": "Gerimis lebat",
    "slight rain": "Hujan ringan",
    "moderate rain": "Hujan sedang",
    "heavy rain": "Hujan lebat",
    "slight rain showers": "Hujan ringan singkat",
    "moderate rain showers": "Hujan sedang singkat",
    "violent rain showers": "Hujan sangat lebat",
    "thunderstorm": "Hujan petir",
    "thunderstorm with slight hail": "Badai petir ringan",
    "heavy thunderstorm": "Badai petir kuat",
    "thunderstorm with heavy hail": "Badai petir ekstrem",
}

_BMKG_EN_LABELS: dict[str, str] = {
    "cerah": "Clear",
    "cerah berawan": "Partly cloudy",
    "berawan": "Cloudy",
    "berawan tebal": "Overcast",
    "udara kabur": "Hazy",
    "kabut": "Fog",
    "hujan ringan": "Light rain",
    "hujan sedang": "Moderate rain",
    "hujan lebat": "Heavy rain",
    "hujan lokal": "Localized rain",
    "hujan petir": "Thunderstorm",
    "gerimis": "Drizzle",
}

_KNOWN_SHORT_NAMES: dict[str, str] = {
    "pekayon jaya": "Pekayon",
    "waluya": "Waluya",
    "simpangan": "Simpangan",
    "gambir": "Jakarta",
    "pancoran mas": "Depok",
    "paledang": "Bogor",
    "sukarasa": "Tangerang",
    "bekasijaya": "Bekasi Kota",
    "wanasari": "Cibitung",
    "tanjung duren": "UNDIRA",
}


# ---------------------------------------------------------------------------
# Low-level normalization helpers
# ---------------------------------------------------------------------------


def _as_num(value: Any) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        n = float(value)
    except (TypeError, ValueError):
        return None
    if n != n or n in (float("inf"), float("-inf")):
        return None
    return n


def _safe_text(value: Any, limit: int = 200) -> str:
    text = re.sub(r"[\x00-\x1f<>`]", " ", str(value or ""))
    return " ".join(text.split())[:limit]


def _fmt_temp(value: Any, *, decimals: int = 0) -> str | None:
    n = _as_num(value)
    if n is None:
        return None
    if decimals <= 0:
        return f"{round(n):.0f}°C"
    return f"{n:.{decimals}f}°C".replace(".0°C", "°C")


def _fmt_mm(value: Any, lang: str = "id") -> str | None:
    n = _as_num(value)
    if n is None:
        return None
    formatted = f"{n:.1f}".rstrip("0").rstrip(".") if n >= 1 else f"{n:.1f}"
    if lang == "id":
        formatted = formatted.replace(".", ",")
    return f"{formatted} mm"


def _parse_wib(value: Any, *, naive_tz: timezone = WIB) -> datetime | None:
    if not value:
        return None
    text = str(value).strip()
    if not text:
        return None
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(text)
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=naive_tz)
    return dt.astimezone(WIB)


def _human_time(dt: datetime | None, *, lang: str = "id", include_date: bool = False) -> str:
    if dt is None:
        return "waktu tidak tersedia" if lang == "id" else "time unavailable"
    hhmm = dt.strftime("%H.%M") if lang == "id" else dt.strftime("%H:%M")
    if include_date:
        return f"{dt.strftime('%d/%m')} {hhmm} WIB"
    return f"{hhmm} WIB"


def _iso_wib(dt: datetime | None, fallback: Any = None) -> str:
    if dt is not None:
        return dt.isoformat(timespec="seconds") + " WIB"
    raw = _safe_text(fallback, 64)
    return f"{raw} WIB" if raw and not raw.endswith("WIB") else (raw or "time unavailable")


def _human_cache_age(seconds: Any, lang: str = "id") -> str:
    n = _as_num(seconds)
    if n is None:
        return "Tidak tercatat" if lang == "id" else "Not recorded"
    sec = max(0, int(round(n)))
    if sec < 60:
        return f"{sec} detik lalu" if lang == "id" else f"{sec}s ago"
    mins = sec // 60
    if mins < 60:
        return f"{mins} menit lalu" if lang == "id" else f"{mins} min ago"
    hrs = mins // 60
    rem = mins % 60
    if lang == "id":
        return f"{hrs} jam {rem} menit lalu" if rem else f"{hrs} jam lalu"
    return f"{hrs}h {rem}m ago" if rem else f"{hrs}h ago"


def _human_freshness(freshness: Any, status: Any, lang: str = "id") -> str:
    raw = str(freshness or status or "").strip().casefold()
    if raw in {"fresh", "live", "ok"}:
        return "Segar" if lang == "id" else "Fresh"
    if raw == "cached":
        return "Tersimpan (segar)" if lang == "id" else "Cached"
    if raw == "stale":
        return "Perlu pembaruan (stale)" if lang == "id" else "Stale (may be outdated)"
    if raw == "unavailable":
        return "Tidak tersedia" if lang == "id" else "Unavailable"
    return raw.capitalize() if raw else ("Tidak diketahui" if lang == "id" else "Unknown")


def _human_precip_interval(validity: Any, lang: str = "id") -> str | None:
    raw = str(validity or "").strip().casefold()
    if not raw or raw == "provider_interval_unspecified":
        return None
    m = re.fullmatch(r"preceding_(\d+)_seconds", raw)
    if m:
        secs = int(m.group(1))
        if secs >= 60 and secs % 60 == 0:
            mins = secs // 60
            return f"{mins} menit terakhir" if lang == "id" else f"preceding {mins} min"
        return f"{secs} detik terakhir" if lang == "id" else f"preceding {secs} seconds"
    if raw == "preceding_hour":
        return "1 jam terakhir" if lang == "id" else "preceding hour"
    return raw.replace("_", " ")


def _localize_condition(condition: Any, lang: str = "id") -> str:
    raw = _safe_text(condition, 80)
    if not raw:
        return "Kondisi belum tersedia" if lang == "id" else "Condition unavailable"
    key = raw.casefold()
    if lang == "id":
        if key in _WMO_ID_LABELS:
            return _WMO_ID_LABELS[key]
        return raw
    if key in _BMKG_EN_LABELS:
        return _BMKG_EN_LABELS[key]
    return raw


def _condition_icon_and_tone(
    condition: Any,
    weather_code: Any = None,
    rain_prob: float | None = None,
    precip_mm: float | None = None,
) -> tuple[str, str]:
    """Return (icon_kind, tone) constrained to clean weather semantics."""
    code = int(_as_num(weather_code) or -1)
    text = str(condition or "").casefold()
    if code in {95, 96, 97, 99} or any(w in text for w in ("petir", "guntur", "thunder", "storm", "badai")):
        return "storm", "storm"
    if (
        code in {65, 82}
        or any(w in text for w in ("lebat", "heavy rain", "violent"))
        or ((precip_mm or 0) >= 4.0)
    ):
        return "heavy_rain", "risk"
    if (
        (51 <= code <= 67)
        or (80 <= code <= 81)
        or any(w in text for w in (*_RAIN_WORDS_ID, *_RAIN_WORDS_EN))
        or ((precip_mm or 0) >= 0.2)
    ):
        return "rain", "rain"
    if code in {45, 48} or any(w in text for w in ("kabut", "fog", "haze", "kabur")):
        return "fog", "cloudy"
    if code == 3 or "mendung" in text or "overcast" in text or "berawan tebal" in text:
        return "cloudy", "cloudy"
    if code in {1, 2} or "berawan" in text or "cloudy" in text or "partly" in text:
        if (rain_prob or 0) >= 60:
            return "rain_chance", "rain"
        return "partly_cloudy", "cloudy"
    if code == 0 or "cerah" in text or "clear" in text or "sunny" in text:
        if (rain_prob or 0) >= 60:
            return "rain_chance", "rain"
        return "sunny", "sunny"
    if (rain_prob or 0) >= 65:
        return "rain_chance", "rain"
    return "partly_cloudy", "neutral"


def _short_place_name(location: dict[str, Any], fallback: str = "") -> str:
    requested = _safe_text(location.get("requested") or fallback, 64)
    name = _safe_text(location.get("name") or "", 64)
    resolved = _safe_text(location.get("resolved") or "", 120)
    if name.casefold() in _KNOWN_SHORT_NAMES:
        return _KNOWN_SHORT_NAMES[name.casefold()]
    if requested:
        req_low = requested.casefold()
        if req_low in {"home", "rumah"}:
            return "Pekayon"
        if req_low in {"work", "workplace", "kantor", "tempat kerja"}:
            return "Waluya"
        if len(requested) <= 22:
            return requested[0].upper() + requested[1:] if requested[0].islower() else requested
    if name:
        return name
    if resolved:
        return resolved.split(",", 1)[0].strip()
    return fallback or "Lokasi"


def _is_rain_signal_text(condition: Any) -> bool:
    text = str(condition or "").casefold()
    return any(w in text for w in (*_RAIN_WORDS_ID, *_RAIN_WORDS_EN))


# ---------------------------------------------------------------------------
# Intent, Language & Follow-up Detection
# ---------------------------------------------------------------------------


def detect_weather_language(user_message: str) -> str:
    raw = str(user_message or "").strip()
    if not raw:
        return "id"
    if _INDONESIAN_MARKERS.search(raw):
        return "id"
    en_hits = len(re.findall(r"\b(?:the|is|it|will|rain|weather|now|today|tonight|tomorrow|compare|how|what|leave|at|in)\b", raw, re.I))
    return "en" if en_hits >= 1 else "id"


def detect_weather_intent(user_message: str, result: dict[str, Any] | None = None) -> str:
    raw = str(user_message or "").casefold().strip()
    if isinstance(result, dict):
        if result.get("warning_count") is not None or ("warnings" in result and "providers" not in result and "route" not in result and "locations" not in result):
            return "warning"
        if isinstance(result.get("route"), dict):
            if re.search(r"\b(?:jam|pukul|at|around|sekitar)\s*\d{1,2}", raw) and re.search(r"\b(?:aman|safe|berangkat|leave|depart|pulang)\b", raw):
                return "departure_check"
            return "commute"
        if isinstance(result.get("locations"), list) and len(result["locations"]) >= 2:
            return "compare"

    if re.search(r"\b(?:bandingin|bandingkan|compare|vs\.?|versus)\b", raw):
        return "compare"
    if re.search(r"\b(?:peringatan|warning|alert|waspada|ekstrem|extreme)\b", raw):
        return "warning"
    if re.search(r"\b(?:aman|safe)\b", raw) and re.search(r"\b(?:berangkat|pulang|jalan|leave|depart|jam|pukul|at)\b", raw):
        return "departure_check"
    if re.search(r"\b(?:pulang|berangkat|perjalanan|komuter|commute|rute|route|trip|kantor|kampus)\b", raw):
        return "commute"
    if re.search(r"\b(?:malam|malem|tonight|this evening|nanti malam|nanti malem)\b", raw):
        return "tonight"
    if re.search(r"\b(?:reda|berhenti|awet|clear up|stop raining|naik motor|pake motor|pakai motor)\b", raw):
        return "followup"
    return "current"


def extract_recent_weather_context(messages: list[dict[str, Any]] | None) -> dict[str, Any] | None:
    """Pull the latest `editorial_weather` snapshot embedded in recent assistant messages."""
    if not messages:
        return None
    for msg in reversed(messages[-8:]):
        if not isinstance(msg, dict) or msg.get("role") != "assistant":
            continue
        content = str(msg.get("content") or "")
        if "editorial_weather" not in content:
            continue
        for match in _AOI_BLOCK_RE.finditer(content):
            raw = match.group(1).strip()
            try:
                block = json.loads(raw)
            except (json.JSONDecodeError, TypeError):
                continue
            if isinstance(block, dict) and block.get("type") == "editorial_weather":
                return block
    return None


def is_weather_context_fresh(
    context_block: dict[str, Any] | None,
    *,
    max_age_minutes: int = 30,
    now: datetime | None = None,
) -> bool:
    """Return True only when the embedded weather snapshot was retrieved recently."""
    if not isinstance(context_block, dict):
        return False
    current = (now or datetime.now(WIB)).astimezone(WIB)
    timestamps: list[datetime] = []
    for loc in context_block.get("locations") or []:
        if not isinstance(loc, dict):
            continue
        for detail in loc.get("source_details") or []:
            if not isinstance(detail, dict):
                continue
            raw_ts = str(detail.get("retrieved_at") or "").replace(" WIB", "").strip()
            dt = _parse_wib(raw_ts)
            if dt is not None:
                timestamps.append(dt)
    if not timestamps:
        return False
    newest = min(timestamps)
    return (current - newest) <= timedelta(minutes=max(1, max_age_minutes))


def detect_weather_followup(user_message: str, messages: list[dict[str, Any]] | None) -> bool:
    """True when the user is asking a short follow-up about a recent weather report."""
    raw = str(user_message or "").strip()
    if not raw or len(raw) > 120:
        return False
    ctx = extract_recent_weather_context(messages)
    if ctx is None:
        return False
    return bool(_FOLLOWUP_PATTERNS.search(raw))


def strip_editorial_weather_blocks(text: str) -> str:
    """Remove `aoi-block` JSON fences for plain-text or Telegram surfaces."""
    if not text or "aoi-block" not in text.lower():
        return text
    cleaned = _AOI_BLOCK_RE.sub("", text)
    return re.sub(r"\n{3,}", "\n\n", cleaned).strip()


# ---------------------------------------------------------------------------
# Rain Risk, Trend & Provider Reconciliation
# ---------------------------------------------------------------------------


def interpret_rain_risk(
    *,
    probability_pct: float | None = None,
    precip_mm: float | None = None,
    condition: Any = None,
    wet_hours_count: int = 0,
    total_hours_count: int = 0,
    lang: str = "id",
) -> dict[str, Any]:
    """Separate probability, expected amount, condition, and persistence honestly."""
    p = probability_pct
    mm = precip_mm
    has_cond_rain = _is_rain_signal_text(condition)
    if p is None and mm is None and not condition:
        return {
            "level": "unknown",
            "label": "Belum dapat dipastikan" if lang == "id" else "Uncertain",
            "short_label": "—" if lang == "id" else "—",
            "detail": "",
            "intensity_note": "",
        }

    # Intensity label based on measured/forecast amount ONLY (never probability alone!)
    intensity_note = ""
    if mm is not None:
        mm_txt = _fmt_mm(mm, lang)
        if mm >= 10.0:
            intensity_note = f"potensi curah tinggi ({mm_txt}/jam)" if lang == "id" else f"potentially heavy ({mm_txt}/h)"
        elif mm >= 2.5:
            intensity_note = f"intensitas sedang ({mm_txt}/jam)" if lang == "id" else f"moderate amount ({mm_txt}/h)"
        elif mm >= 0.2:
            intensity_note = f"cenderung ringan ({mm_txt}/jam)" if lang == "id" else f"light amount ({mm_txt}/h)"
        elif mm == 0:
            intensity_note = "curah hujan minimal" if lang == "id" else "minimal expected rainfall"

    persisting = total_hours_count >= 3 and wet_hours_count >= 3
    if persisting and ((p or 0) >= 60 or (mm or 0) >= 0.5):
        level = "persisting"
        label = "Hujan berpotensi bertahan" if lang == "id" else "Rain likely to persist"
        short_label = "Berpotensi awet" if lang == "id" else "Persisting"
    elif (p is not None and p >= 65) or (mm is not None and mm >= 2.0):
        level = "likely"
        label = "Hujan cukup berpotensi" if lang == "id" else "High chance of rain"
        short_label = "Berpotensi hujan" if lang == "id" else "High chance"
    elif (p is not None and p >= 35) or (mm is not None and mm >= 0.3) or has_cond_rain:
        level = "possible"
        label = "Hujan mungkin turun" if lang == "id" else "Rain possible"
        short_label = "Mungkin hujan" if lang == "id" else "Possible"
    else:
        level = "low"
        label = "Peluang hujan rendah" if lang == "id" else "Low chance of rain"
        short_label = "Relatif aman" if lang == "id" else "Low chance"

    parts: list[str] = []
    if p is not None:
        parts.append(f"{round(p):.0f}%")
    if intensity_note:
        parts.append(intensity_note)
    detail = " · ".join(parts)
    return {
        "level": level,
        "label": label,
        "short_label": short_label,
        "detail": detail,
        "intensity_note": intensity_note,
    }


def detect_forecast_trend(timeline: list[dict[str, Any]], lang: str = "id") -> dict[str, Any]:
    """Identify meaningful shifts across the hourly timeline without noise."""
    if len(timeline) < 2:
        return {"kind": "steady", "label": "Stabil" if lang == "id" else "Steady", "detail": ""}

    probs = [float(p["rain_prob_pct"]) for p in timeline if p.get("rain_prob_pct") is not None]
    temps = [float(p["temp_c"]) for p in timeline if p.get("temp_c") is not None]

    if len(probs) >= 2:
        first_half = sum(probs[: len(probs) // 2]) / max(1, len(probs) // 2)
        second_half = sum(probs[len(probs) // 2 :]) / max(1, len(probs) - len(probs) // 2)
        delta_p = second_half - first_half
        if all(p >= 60 for p in probs[: min(4, len(probs))]) and len(probs) >= 3:
            return {
                "kind": "persisting",
                "label": "Bertahan" if lang == "id" else "Persisting",
                "detail": (
                    "Peluang hujan tetap tinggi di beberapa jam ke depan."
                    if lang == "id"
                    else "Rain chances remain elevated over the next few hours."
                ),
            }
        if delta_p >= 20:
            return {
                "kind": "rising_rain",
                "label": "Naik" if lang == "id" else "Rising rain",
                "detail": (
                    "Peluang hujan cenderung meningkat."
                    if lang == "id"
                    else "Rain probability trends upward."
                ),
            }
        if delta_p <= -20:
            return {
                "kind": "easing_rain",
                "label": "Mereda" if lang == "id" else "Improving",
                "detail": (
                    "Peluang hujan cenderung menurun."
                    if lang == "id"
                    else "Rain risk trends downward later."
                ),
            }

    if len(temps) >= 2 and (temps[-1] - temps[0]) <= -3.0:
        return {
            "kind": "temp_drop",
            "label": "Mendingin" if lang == "id" else "Cooling",
            "detail": (
                "Suhu diperkirakan turun beberapa derajat."
                if lang == "id"
                else "Temperature drops noticeably over the window."
            ),
        }

    return {"kind": "steady", "label": "Stabil" if lang == "id" else "Steady", "detail": ""}


def reconcile_providers(
    open_meteo: dict[str, Any] | None,
    bmkg: dict[str, Any] | None,
    comparison: dict[str, Any] | None,
    disagreement_flag: bool | None,
    *,
    lang: str = "id",
) -> dict[str, Any]:
    """Reconcile Open-Meteo and BMKG honestly with human-readable messaging."""
    om_ok = isinstance(open_meteo, dict) and open_meteo.get("ok") is not False and bool(open_meteo.get("current") or open_meteo.get("hourly"))
    bmkg_ok = isinstance(bmkg, dict) and bmkg.get("ok") is not False and bool(bmkg.get("forecast"))

    if not om_ok and not bmkg_ok:
        return {
            "status": "unavailable",
            "confidence_level": "unavailable",
            "label": "Sumber belum tersedia" if lang == "id" else "Sources unavailable",
            "summary": (
                "Kedua sumber cuaca belum memberikan data yang dapat diverifikasi saat ini."
                if lang == "id"
                else "Neither weather provider returned usable data right now."
            ),
        }
    if om_ok and not bmkg_ok:
        return {
            "status": "single_provider",
            "confidence_level": "moderate",
            "label": "1 sumber (Open-Meteo)" if lang == "id" else "Single source (Open-Meteo)",
            "summary": (
                "Laporan ini mengacu pada model cuaca Open-Meteo karena prakiraan BMKG belum tersedia untuk lokasi ini."
                if lang == "id"
                else "Based on Open-Meteo model data; BMKG forecast is unavailable for this point."
            ),
        }
    if bmkg_ok and not om_ok:
        return {
            "status": "single_provider",
            "confidence_level": "moderate",
            "label": "1 sumber (BMKG)" if lang == "id" else "Single source (BMKG)",
            "summary": (
                "Laporan ini mengacu pada prakiraan resmi BMKG karena data Open-Meteo sedang tidak tersedia."
                if lang == "id"
                else "Based on the official BMKG forecast; Open-Meteo data is unavailable right now."
            ),
        }

    comp_status = str((comparison or {}).get("status") or "").casefold()
    if disagreement_flag is True or comp_status == "disagree":
        om_rain = (comparison or {}).get("open_meteo_rain_signal")
        bmkg_cond = _safe_text((comparison or {}).get("bmkg_condition") or "", 48)
        if om_rain is True and bmkg_cond:
            summary = (
                f"Open-Meteo membaca sinyal hujan, sementara BMKG memprakirakan {bmkg_cond.lower()} di rentang waktu yang berdekatan — tetap siapkan perlindungan hujan untuk jaga-jaga."
                if lang == "id"
                else f"Open-Meteo signals rain while BMKG forecasts {bmkg_cond.lower()} for the matching period — carrying rain gear is the safer call."
            )
        else:
            summary = (
                "BMKG dan Open-Meteo berbeda pendapat soal potensi hujan di jam yang sama, jadi sebaiknya tetap antisipasi perubahan cuaca."
                if lang == "id"
                else "BMKG and Open-Meteo disagree on the rain signal for the comparable window, so plan conservatively."
            )
        return {
            "status": "aligned_disagree",
            "confidence_level": "limited",
            "label": "Sumber berbeda sinyal" if lang == "id" else "Providers diverge",
            "summary": summary,
        }

    if comp_status == "incomparable":
        return {
            "status": "window_mismatch",
            "confidence_level": "moderate",
            "label": "Waktu prakiraan berbeda" if lang == "id" else "Different valid windows",
            "summary": (
                "Data dari kedua sumber belum bisa dibandingkan secara langsung karena waktu prakiraannya berbeda."
                if lang == "id"
                else "The two sources cannot be compared directly because their forecast valid times do not overlap closely."
            ),
        }

    if comp_status == "agree" or disagreement_flag is False:
        return {
            "status": "aligned_agree",
            "confidence_level": "strong",
            "label": "BMKG & Open-Meteo sejalan" if lang == "id" else "BMKG & Open-Meteo agree",
            "summary": (
                "Kedua sumber sejalan pada periode yang berdekatan sehingga keyakinan prakiraan lebih kuat, meski cuaca lokal tetap dapat berubah."
                if lang == "id"
                else "Both sources align on the matching window, increasing forecast confidence while local variations remain possible."
            ),
        }

    # Check timestamps manually when comparison wasn't computed by backend
    om_cur = (open_meteo or {}).get("current") or {}
    bmkg_rows = (bmkg or {}).get("forecast") or []
    om_dt = _parse_wib(om_cur.get("valid_at"))
    nearest = None
    for row in bmkg_rows:
        b_dt = _parse_wib(row.get("valid_at_local") or row.get("valid_at_utc"), naive_tz=timezone.utc if not row.get("valid_at_local") else WIB)
        if om_dt and b_dt:
            gap = abs((b_dt - om_dt).total_seconds())
            if nearest is None or gap < nearest[0]:
                nearest = (gap, row, b_dt)
    if nearest is None or nearest[0] > 90 * 60:
        return {
            "status": "window_mismatch",
            "confidence_level": "moderate",
            "label": "Waktu prakiraan berbeda" if lang == "id" else "Different valid windows",
            "summary": (
                "Data dari kedua sumber belum bisa dibandingkan secara langsung karena waktu prakiraannya berbeda."
                if lang == "id"
                else "The two sources cannot be compared directly because their forecast valid times differ."
            ),
        }
    return {
        "status": "aligned_agree",
        "confidence_level": "moderate",
        "label": "2 sumber tersedia" if lang == "id" else "2 sources available",
        "summary": (
            "Data Open-Meteo (model) dan BMKG (prakiraan resmi) tersedia untuk melengkapi satu sama lain."
            if lang == "id"
            else "Open-Meteo model data and the official BMKG forecast are both available."
        ),
    }


# ---------------------------------------------------------------------------
# Location Card Normalization
# ---------------------------------------------------------------------------


def _build_source_detail_rows(
    providers: dict[str, Any],
    *,
    location_label: str,
    reconciliation: dict[str, Any],
    lang: str = "id",
) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for key in ("open_meteo", "bmkg"):
        p = providers.get(key)
        if not isinstance(p, dict):
            continue
        is_om = key == "open_meteo"
        name = "Open-Meteo" if is_om else "BMKG"
        origin_label = (
            ("Model cuaca (bukan observasi stasiun)" if lang == "id" else "Model-derived (not station observation)")
            if is_om
            else ("Prakiraan resmi BMKG" if lang == "id" else "Official BMKG forecast")
        )
        ok = p.get("ok") is not False and bool(p.get("current") or p.get("hourly") or p.get("forecast"))
        retrieved_raw = p.get("retrieved_at")
        retrieved_dt = _parse_wib(retrieved_raw)
        metrics: list[dict[str, str]] = []
        validity_display = ""

        if is_om and ok:
            cur = p.get("current") if isinstance(p.get("current"), dict) else {}
            if cur:
                c_dt = _parse_wib(cur.get("valid_at"))
                validity_display = _iso_wib(c_dt, cur.get("valid_at"))
                if cur.get("condition"):
                    metrics.append({"label": "Kondisi" if lang == "id" else "Condition", "value": _localize_condition(cur.get("condition"), lang)})
                if cur.get("temperature_c") is not None:
                    metrics.append({"label": "Suhu" if lang == "id" else "Temperature", "value": _fmt_temp(cur.get("temperature_c"), decimals=1) or ""})
                if cur.get("apparent_temperature_c") is not None:
                    metrics.append({"label": "Terasa seperti" if lang == "id" else "Feels like", "value": _fmt_temp(cur.get("apparent_temperature_c"), decimals=1) or ""})
                if cur.get("humidity_pct") is not None:
                    metrics.append({"label": "Kelembapan" if lang == "id" else "Humidity", "value": f"{round(_as_num(cur.get('humidity_pct')) or 0)}%"})
                if cur.get("wind_speed_kmh") is not None:
                    metrics.append({"label": "Angin" if lang == "id" else "Wind", "value": f"{_as_num(cur.get('wind_speed_kmh')):g} km/h"})
                if cur.get("precipitation_mm") is not None:
                    interval = _human_precip_interval(cur.get("precipitation_validity"), lang)
                    mm_txt = _fmt_mm(cur.get("precipitation_mm"), lang) or ""
                    metrics.append({
                        "label": "Curah hujan" if lang == "id" else "Precipitation",
                        "value": f"{mm_txt} ({interval})" if interval else mm_txt,
                    })
            hourly = p.get("hourly") if isinstance(p.get("hourly"), list) else []
            if hourly:
                first_h = hourly[0]
                last_h = hourly[-1]
                if not validity_display:
                    validity_display = f"{_iso_wib(_parse_wib(first_h.get('valid_at')), first_h.get('valid_at'))} – {_iso_wib(_parse_wib(last_h.get('valid_at')), last_h.get('valid_at'))}"
                peak = max(
                    (h for h in hourly if _as_num(h.get("precipitation_probability_pct")) is not None),
                    key=lambda h: float(_as_num(h.get("precipitation_probability_pct")) or 0),
                    default=None,
                )
                if peak:
                    p_dt = _parse_wib(peak.get("valid_at"))
                    p_prob = round(float(_as_num(peak.get("precipitation_probability_pct")) or 0))
                    p_mm = _fmt_mm(peak.get("precipitation_mm"), lang)
                    metrics.append({
                        "label": "Puncak peluang hujan" if lang == "id" else "Peak rain chance",
                        "value": f"{p_prob}%" + (f" · {p_mm}" if p_mm else "") + f" ({_human_time(p_dt, lang=lang)})",
                    })
        elif not is_om and ok:
            rows_b = p.get("forecast") if isinstance(p.get("forecast"), list) else []
            if rows_b:
                first_b = rows_b[0]
                b_raw = first_b.get("valid_at_local") or first_b.get("valid_at_utc")
                b_dt = _parse_wib(b_raw, naive_tz=timezone.utc if not first_b.get("valid_at_local") else WIB)
                validity_display = _iso_wib(b_dt, b_raw)
                if first_b.get("condition"):
                    metrics.append({"label": "Kondisi resmi" if lang == "id" else "Official condition", "value": _localize_condition(first_b.get("condition"), lang)})
                if first_b.get("temperature_c") is not None:
                    metrics.append({"label": "Suhu" if lang == "id" else "Temperature", "value": _fmt_temp(first_b.get("temperature_c"), decimals=0) or ""})
                if first_b.get("humidity_pct") is not None:
                    metrics.append({"label": "Kelembapan" if lang == "id" else "Humidity", "value": f"{round(_as_num(first_b.get('humidity_pct')) or 0)}%"})
                if first_b.get("wind_speed_kmh") is not None:
                    metrics.append({"label": "Angin" if lang == "id" else "Wind", "value": f"{_as_num(first_b.get('wind_speed_kmh')):g} km/h"})
                if len(rows_b) > 1:
                    next_b = rows_b[-1]
                    n_raw = next_b.get("valid_at_local") or next_b.get("valid_at_utc")
                    n_dt = _parse_wib(n_raw, naive_tz=timezone.utc if not next_b.get("valid_at_local") else WIB)
                    if n_dt and next_b.get("condition"):
                        metrics.append({
                            "label": f"Prakiraan {_human_time(n_dt, lang=lang)}",
                            "value": _localize_condition(next_b.get("condition"), lang),
                        })

        rows.append({
            "location": location_label,
            "provider": name,
            "ok": ok,
            "data_origin": origin_label,
            "freshness": _human_freshness(p.get("freshness"), p.get("source_status"), lang),
            "retrieved_at": _iso_wib(retrieved_dt, retrieved_raw) if retrieved_raw else ("Tidak tercatat" if lang == "id" else "Not recorded"),
            "cache_age": _human_cache_age(p.get("cache_age_seconds"), lang),
            "validity": validity_display or ("Waktu tidak tersedia" if lang == "id" else "Not specified"),
            "note": reconciliation.get("summary") if len(rows) == 0 else "",
            "metrics": [m for m in metrics if m.get("value")],
        })
    return rows


def _extract_location_card(
    item: dict[str, Any],
    *,
    role: str = "point",
    lang: str = "id",
    departure_window: tuple[datetime | None, datetime | None] = (None, None),
    tonight_mode: bool = False,
) -> dict[str, Any]:
    loc = item.get("location") if isinstance(item.get("location"), dict) else {}
    req_label = _safe_text(item.get("requested_location") or loc.get("requested") or loc.get("name") or "Lokasi", 64)
    short_name = _short_place_name(loc, req_label)
    display_name = _safe_text(loc.get("resolved") or req_label, 120)
    providers = item.get("providers") if isinstance(item.get("providers"), dict) else {}
    om = providers.get("open_meteo") if isinstance(providers.get("open_meteo"), dict) else None
    bmkg = providers.get("bmkg") if isinstance(providers.get("bmkg"), dict) else None
    om_cur = (om.get("current") if isinstance(om, dict) and isinstance(om.get("current"), dict) else {}) or {}
    om_hourly = (om.get("hourly") if isinstance(om, dict) and isinstance(om.get("hourly"), list) else []) or []
    bmkg_rows = (bmkg.get("forecast") if isinstance(bmkg, dict) and isinstance(bmkg.get("forecast"), list) else []) or []

    timeline: list[dict[str, Any]] = []
    dep_start, dep_end = departure_window
    for row in om_hourly[:10]:
        if not isinstance(row, dict):
            continue
        dt = _parse_wib(row.get("valid_at"))
        if dt is None:
            continue
        hour_label = dt.strftime("%H.%M") if lang == "id" else dt.strftime("%H:%M")
        rain_prob = _as_num(row.get("precipitation_probability_pct"))
        precip = _as_num(row.get("precipitation_mm"))
        temp = _as_num(row.get("temperature_c"))
        cond_raw = row.get("condition")
        icon_kind, _ = _condition_icon_and_tone(cond_raw, row.get("weather_code"), rain_prob, precip)
        in_dep = bool(dep_start and dep_end and (dep_start - timedelta(minutes=30)) <= dt <= (dep_end + timedelta(minutes=30)))
        is_evening = tonight_mode and 18 <= dt.hour <= 23
        timeline.append({
            "hour": hour_label,
            "valid_at": dt.isoformat(timespec="seconds"),
            "temp_c": round(temp, 1) if temp is not None else None,
            "rain_prob_pct": round(rain_prob) if rain_prob is not None else None,
            "precip_mm": round(precip, 2) if precip is not None else None,
            "condition": _localize_condition(cond_raw, lang) if cond_raw else "",
            "icon_kind": icon_kind,
            "is_departure_window": in_dep,
            "is_highlighted": in_dep or is_evening,
        })

    # If Open-Meteo hourly missing, fall back cleanly to BMKG forecast timeline
    if not timeline and bmkg_rows:
        for row in bmkg_rows[:8]:
            if not isinstance(row, dict):
                continue
            b_raw = row.get("valid_at_local") or row.get("valid_at_utc")
            dt = _parse_wib(b_raw, naive_tz=timezone.utc if not row.get("valid_at_local") else WIB)
            if dt is None:
                continue
            cond_raw = row.get("condition")
            icon_kind, _ = _condition_icon_and_tone(cond_raw)
            timeline.append({
                "hour": dt.strftime("%H.%M") if lang == "id" else dt.strftime("%H:%M"),
                "valid_at": dt.isoformat(timespec="seconds"),
                "temp_c": round(_as_num(row.get("temperature_c")), 1) if _as_num(row.get("temperature_c")) is not None else None,
                "rain_prob_pct": None,
                "precip_mm": None,
                "condition": _localize_condition(cond_raw, lang) if cond_raw else "",
                "icon_kind": icon_kind,
                "is_departure_window": False,
                "is_highlighted": tonight_mode and 18 <= dt.hour <= 23,
            })

    # Mark peak rain hour inside timeline if nothing highlighted yet
    peak_entry = max(
        (t for t in timeline if t.get("rain_prob_pct") is not None),
        key=lambda t: float(t.get("rain_prob_pct") or 0),
        default=None,
    )
    if peak_entry and not any(t.get("is_highlighted") for t in timeline) and (peak_entry.get("rain_prob_pct") or 0) >= 35:
        peak_entry["is_highlighted"] = True

    # Choose representative condition / metrics for the card
    primary_temp = _as_num(om_cur.get("temperature_c"))
    if primary_temp is None and timeline:
        primary_temp = _as_num(timeline[0].get("temp_c"))
    if primary_temp is None and bmkg_rows:
        primary_temp = _as_num(bmkg_rows[0].get("temperature_c"))

    feels_like = _as_num(om_cur.get("apparent_temperature_c"))
    humidity = _as_num(om_cur.get("humidity_pct"))
    if humidity is None and bmkg_rows:
        humidity = _as_num(bmkg_rows[0].get("humidity_pct"))
    wind = _as_num(om_cur.get("wind_speed_kmh"))
    if wind is None and bmkg_rows:
        wind = _as_num(bmkg_rows[0].get("wind_speed_kmh"))
    cur_precip = _as_num(om_cur.get("precipitation_mm"))
    if cur_precip is None and peak_entry:
        cur_precip = _as_num(peak_entry.get("precip_mm"))

    raw_cond = om_cur.get("condition")
    weather_code = om_cur.get("weather_code")
    if not raw_cond and peak_entry and peak_entry.get("condition"):
        raw_cond = peak_entry["condition"]
    if not raw_cond and bmkg_rows:
        raw_cond = bmkg_rows[0].get("condition")

    # Rain risk anchored to departure window / evening when applicable, else peak in timeline
    relevant_hours = [t for t in timeline if t.get("is_departure_window")] or ([t for t in timeline if t.get("is_highlighted")] if tonight_mode else timeline[:6])
    probs = [float(t["rain_prob_pct"]) for t in relevant_hours if t.get("rain_prob_pct") is not None]
    mms = [float(t["precip_mm"]) for t in relevant_hours if t.get("precip_mm") is not None]
    max_prob = max(probs) if probs else None
    max_mm = max(mms) if mms else cur_precip
    wet_hours = sum(1 for t in relevant_hours if (t.get("rain_prob_pct") or 0) >= 55 or (t.get("precip_mm") or 0) >= 0.4)

    rain_risk = interpret_rain_risk(
        probability_pct=max_prob,
        precip_mm=max_mm,
        condition=raw_cond,
        wet_hours_count=wet_hours,
        total_hours_count=len(relevant_hours),
        lang=lang,
    )
    trend = detect_forecast_trend(timeline, lang=lang)
    icon_kind, tone = _condition_icon_and_tone(raw_cond, weather_code, max_prob, max_mm)
    reconciliation = reconcile_providers(
        om,
        bmkg,
        item.get("provider_comparison") if isinstance(item.get("provider_comparison"), dict) else None,
        item.get("provider_disagreement"),
        lang=lang,
    )
    bmkg_first_cond = _localize_condition(bmkg_rows[0].get("condition"), lang) if bmkg_rows and bmkg_rows[0].get("condition") else ""

    return {
        "id": re.sub(r"[^a-z0-9]+", "-", short_name.casefold()).strip("-") or "loc",
        "name": short_name,
        "display_name": display_name,
        "precision": loc.get("precision") or "geocoded",
        "role": role,
        "condition": _localize_condition(raw_cond, lang) if raw_cond else (bmkg_first_cond or ("Kondisi belum tersedia" if lang == "id" else "Unavailable")),
        "bmkg_condition": bmkg_first_cond or None,
        "icon_kind": icon_kind,
        "tone": tone,
        "temp_c": round(primary_temp, 1) if primary_temp is not None else None,
        "feels_like_c": round(feels_like, 1) if feels_like is not None else None,
        "humidity_pct": round(humidity) if humidity is not None else None,
        "wind_kmh": round(wind, 1) if wind is not None else None,
        "precip_mm": round(max_mm, 2) if max_mm is not None else None,
        "rain_prob_pct": round(max_prob) if max_prob is not None else None,
        "peak_hour": peak_entry.get("hour") if peak_entry else None,
        "rain_risk": rain_risk,
        "trend": trend,
        "timeline": timeline,
        "reconciliation": reconciliation,
        "source_details": _build_source_detail_rows(
            providers,
            location_label=display_name,
            reconciliation=reconciliation,
            lang=lang,
        ),
        "is_highest_risk": False,
        "ok": bool(item.get("ok", bool(providers))),
        "error": _safe_text(item.get("error") or "", 140) if not providers and item.get("error") else None,
        "candidates": [
            {"label": _safe_text(c.get("label"), 100), "note": _safe_text(c.get("note"), 120)}
            for c in (item.get("candidates") or [])[:5]
            if isinstance(c, dict) and c.get("label")
        ] if isinstance(item.get("candidates"), list) else [],
    }


def _risk_score(card: dict[str, Any]) -> tuple[int, float, float]:
    level = ((card.get("rain_risk") or {}).get("level")) or "unknown"
    rank = {"persisting": 4, "likely": 3, "possible": 2, "low": 1, "unknown": 0}.get(level, 0)
    return (
        rank,
        float(card.get("rain_prob_pct") or 0.0),
        float(card.get("precip_mm") or 0.0),
    )


# ---------------------------------------------------------------------------
# Headline, Narrative & Recommendation Generators
# ---------------------------------------------------------------------------


def _build_headline(
    intent: str,
    cards: list[dict[str, Any]],
    lead_card: dict[str, Any],
    *,
    lang: str = "id",
) -> str:
    level = ((lead_card.get("rain_risk") or {}).get("level")) or "unknown"
    tone = lead_card.get("tone") or "neutral"
    trend_kind = ((lead_card.get("trend") or {}).get("kind")) or "steady"
    name = lead_card.get("name") or "area ini"

    if intent == "warning":
        return "Pantau peringatan cuaca resmi terlebih dahulu." if lang == "id" else "Check active weather warnings first."
    if tone == "storm":
        if intent in {"commute", "departure_check"}:
            return "Waspada petir di rute perjalanan." if lang == "id" else "Watch for thunderstorms along your route."
        return f"Potensi hujan petir di {name}." if lang == "id" else f"Thunderstorm risk around {name}."
    if intent in {"commute", "departure_check"}:
        if level == "persisting":
            return "Hujan berpotensi menemani perjalanan." if lang == "id" else "Rain may persist along your trip."
        if level == "likely":
            return "Hujan masih mengintai perjalanan pulang." if lang == "id" else "Rain is still looming over your trip."
        if level == "possible":
            return "Siapkan jas hujan untuk berjaga-jaga." if lang == "id" else "Keep rain gear handy for the trip."
        if level == "low":
            return "Rute terlihat relatif bersahabat." if lang == "id" else "Your route looks mostly calm."
        return "Cakupan prakiraan rute belum lengkap." if lang == "id" else "Route forecast coverage is incomplete."
    if intent == "tonight":
        if level in {"likely", "persisting"}:
            return "Malam ini hujan cukup berpotensi turun." if lang == "id" else "Rain looks likely later tonight."
        if level == "possible":
            return "Malam ini berawan, hujan ringan mungkin mampir." if lang == "id" else "Cloudy tonight, with a chance of passing rain."
        if level == "low":
            return "Malam lebih tenang, udara tetap lembap." if lang == "id" else "A calmer night ahead, though still humid." if (lead_card.get("humidity_pct") or 0) >= 75 else "A calm evening ahead."
    if intent == "compare" and len(cards) >= 2:
        a, b = cards[0], cards[1]
        sa, sb = _risk_score(a), _risk_score(b)
        if sa[0] > sb[0] + 0 or (sa[1] - sb[1]) >= 20:
            return f"{a['name']} lebih berisiko hujan dibanding {b['name']}." if lang == "id" else f"{a['name']} carries higher rain risk than {b['name']}."
        if sb[0] > sa[0] or (sb[1] - sa[1]) >= 20:
            return f"{b['name']} lebih berisiko hujan dibanding {a['name']}." if lang == "id" else f"{b['name']} carries higher rain risk than {a['name']}."
        return f"Cuaca {a['name']} dan {b['name']} cukup mirip." if lang == "id" else f"{a['name']} and {b['name']} look fairly similar."

    # Default current-weather editorial headlines
    if level == "persisting":
        return "Sore ini, jangan lupa jas hujan." if lang == "id" else "Keep your raincoat close today."
    if level == "likely":
        if trend_kind == "easing_rain":
            return "Sempat berpotensi hujan, lalu berangsur mereda." if lang == "id" else "Rain risk first, easing later."
        return "Hujan masih cukup berpotensi." if lang == "id" else "Rain remains quite likely."
    if level == "possible":
        return "Cuaca cenderung berawan, siaga hujan ringan." if lang == "id" else "Mostly cloudy, with light rain possible."
    if level == "low":
        return "Cuaca relatif bersahabat sampai nanti." if lang == "id" else "Weather looks fairly comfortable ahead."
    return f"Ringkasan cuaca untuk {name}." if lang == "id" else f"Weather briefing for {name}."


def _build_recommendations(
    intent: str,
    lead_card: dict[str, Any],
    cards: list[dict[str, Any]],
    *,
    is_route: bool,
    warnings_info: dict[str, Any] | None,
    lang: str = "id",
) -> list[dict[str, Any]]:
    recs: list[dict[str, Any]] = []
    level = ((lead_card.get("rain_risk") or {}).get("level")) or "unknown"
    tone = lead_card.get("tone") or "neutral"
    trend_kind = ((lead_card.get("trend") or {}).get("kind")) or "steady"
    humidity = lead_card.get("humidity_pct")
    feels = lead_card.get("feels_like_c")
    temp = lead_card.get("temp_c")
    reconcile_status = ((lead_card.get("reconciliation") or {}).get("status")) or ""

    if warnings_info and warnings_info.get("items"):
        recs.append({
            "id": "warning",
            "icon": "alert",
            "priority": "high",
            "title": "Perhatikan peringatan resmi BMKG" if lang == "id" else "Review active BMKG warning",
            "detail": (
                f"Ada {len(warnings_info['items'])} peringatan aktif yang relevan — cek detail sumber sebelum bepergian."
                if lang == "id"
                else f"{len(warnings_info['items'])} relevant warning(s) active — check source details before heading out."
            ),
        })
    elif warnings_info and warnings_info.get("incomplete_note"):
        recs.append({
            "id": "warning-incomplete",
            "icon": "info",
            "priority": "medium",
            "title": "Status peringatan belum lengkap" if lang == "id" else "Warning status incomplete",
            "detail": warnings_info["incomplete_note"],
        })

    if tone == "storm":
        recs.append({
            "id": "storm-safety",
            "icon": "storm",
            "priority": "high",
            "title": "Tunda bila memungkinkan" if lang == "id" else "Delay travel if flexible",
            "detail": (
                "Ada sinyal petir. Lindungi perangkat elektronik dan hindari berteduh di bawah pohon."
                if lang == "id"
                else "Thunderstorm signals are present. Protect electronics and stay clear of exposed trees."
            ),
        })
    elif level in {"likely", "persisting"}:
        recs.append({
            "id": "rain-gear",
            "icon": "umbrella",
            "priority": "high",
            "title": "Siapkan jas hujan & pelindung tas" if lang == "id" else "Pack a raincoat & bag cover",
            "detail": (
                f"Peluang hujan tertinggi di {lead_card['name']}"
                + (f" sekitar pukul {lead_card['peak_hour']}" if lead_card.get("peak_hour") else "")
                + ". Amankan laptop atau elektronik kalau naik motor."
                if lang == "id"
                else f"Peak rain chance sits near {lead_card['name']}"
                + (f" around {lead_card['peak_hour']}" if lead_card.get("peak_hour") else "")
                + ". Protect electronics if riding."
            ),
        })
        if is_route and trend_kind == "easing_rain":
            recs.append({
                "id": "flex-window",
                "icon": "clock",
                "priority": "medium",
                "title": "Punya fleksibilitas waktu?" if lang == "id" else "Flexible departure window?",
                "detail": (
                    "Peluang hujan cenderung turun setelah jam puncak. Kalau tidak terburu-buru, pertimbangkan geser keberangkatan."
                    if lang == "id"
                    else "Rain chances ease after the peak hour. Consider shifting departure if your schedule allows."
                ),
                "action_prompt": "Kalau berangkat 1 jam lebih malam gimana?" if lang == "id" else "What if I leave 1 hour later?",
            })
    elif level == "possible":
        recs.append({
            "id": "rain-backup",
            "icon": "umbrella",
            "priority": "medium",
            "title": "Bawa perlengkapan hujan ringan" if lang == "id" else "Keep light rain gear handy",
            "detail": (
                "Hujan belum pasti turun merata, tapi tetap aman menyiapkan jas hujan atau payung lipat."
                if lang == "id"
                else "Rain isn't guaranteed across the whole window, but a compact raincoat or umbrella is smart."
            ),
        })
    elif level == "low":
        recs.append({
            "id": "clear-plan",
            "icon": "sun",
            "priority": "low",
            "title": "Aman untuk aktivitas luar" if lang == "id" else "Good window for heading out",
            "detail": (
                "Sinyal hujan rendah pada rentang yang dicek; tetap pantau ulang jika rencana baru dimulai beberapa jam lagi."
                if lang == "id"
                else "Rain risk stays low in this window; check again closer to departure if leaving much later."
            ),
        })

    if feels is not None and temp is not None and (feels - temp) >= 3.0:
        recs.append({
            "id": "heat-index",
            "icon": "humidity",
            "priority": "low",
            "title": "Udara terasa lebih gerah" if lang == "id" else "Feels noticeably warmer",
            "detail": (
                f"Suhu {_fmt_temp(temp)}, tapi terasa seperti {_fmt_temp(feels)}"
                + (f" dengan kelembapan {humidity}%." if humidity is not None else ".")
                if lang == "id"
                else f"Actual {_fmt_temp(temp)}, feels closer to {_fmt_temp(feels)}"
                + (f" at {humidity}% humidity." if humidity is not None else ".")
            ),
        })
    elif humidity is not None and humidity >= 82:
        recs.append({
            "id": "humidity",
            "icon": "humidity",
            "priority": "low",
            "title": "Kelembapan cukup tinggi" if lang == "id" else "Noticeably humid",
            "detail": (
                f"Kelembapan sekitar {humidity}% — udara bisa terasa agak pengap meski suhu sedang."
                if lang == "id"
                else f"Humidity is around {humidity}% — air may feel muggy despite moderate temperature."
            ),
        })

    if reconcile_status == "aligned_disagree":
        recs.append({
            "id": "recheck",
            "icon": "refresh",
            "priority": "medium",
            "title": "Cek ulang mendekati berangkat" if lang == "id" else "Re-check closer to departure",
            "detail": (
                "Karena sinyal kedua sumber berbeda, memantau ulang sesaat sebelum jalan akan lebih akurat."
                if lang == "id"
                else "Because BMKG and Open-Meteo diverge here, a quick re-check before leaving helps."
            ),
        })

    if is_route:
        recs.append({
            "id": "traffic-note",
            "icon": "route",
            "priority": "low",
            "title": "Kondisi lalu lintas belum dicek" if lang == "id" else "Live traffic not checked",
            "detail": (
                "Laporan ini hanya mencakup cuaca koridor; belum tersedia data kemacetan atau estimasi waktu tempuh langsung."
                if lang == "id"
                else "This covers corridor weather only; live traffic and travel-time estimates were not checked."
            ),
        })

    return recs[:5]


def _build_follow_ups(
    intent: str,
    cards: list[dict[str, Any]],
    *,
    is_route: bool,
    lang: str = "id",
) -> list[str]:
    if lang == "en":
        if is_route and len(cards) >= 2:
            return [
                "What if I leave at 6 PM?",
                f"Focus on {cards[0]['name']} only",
                "Any chance the rain clears up?",
            ]
        return [
            "Will it rain tonight?",
            "What about my commute home?",
            "Any chance the rain eases?",
        ]
    if is_route and len(cards) >= 2:
        return [
            "Kalau berangkat jam 6?",
            f"Cek {cards[0]['name']} aja",
            "Ada kemungkinan hujan reda?",
        ]
    if intent == "compare" and len(cards) >= 2:
        return [
            f"Cek {cards[0]['name']} aja",
            f"Cek {cards[1]['name']} aja",
            "Nanti malam hujan gak?",
        ]
    return [
        "Kalau berangkat jam 6?",
        "Nanti malam hujan gak?",
        "Kalau gw naik motor gimana?",
    ]


def _format_warnings_info(result: dict[str, Any], *, lang: str = "id") -> dict[str, Any] | None:
    warning_data = result.get("warnings") if isinstance(result.get("warnings"), dict) else None
    if warning_data is None and (
        result.get("warning_count") is not None
        or ("provider" in result and "provinces" in result and "warnings" in result)
    ):
        warning_data = result
    if not isinstance(warning_data, dict):
        return None
    if "provider" not in warning_data and "warning_count" not in warning_data and "warnings" not in warning_data:
        return None
    provider = warning_data.get("provider") if isinstance(warning_data.get("provider"), dict) else {}
    scope = ", ".join(_safe_text(item, 48) for item in (warning_data.get("provinces") or [])) or ("area ini" if lang == "id" else "requested area")
    retrieved_raw = provider.get("retrieved_at")
    retrieved_dt = _parse_wib(retrieved_raw)
    freshness = _human_freshness(provider.get("freshness"), provider.get("source_status"), lang)
    rows = warning_data.get("warnings")
    ok = warning_data.get("ok") is True and isinstance(rows, list) and warning_data.get("warning_count") is not None
    items: list[dict[str, str]] = []
    if isinstance(rows, list):
        for w in rows[:4]:
            if not isinstance(w, dict):
                continue
            eff = _parse_wib(w.get("effective"))
            exp = _parse_wib(w.get("expires"))
            timing = ""
            if eff and exp:
                timing = f"{_human_time(eff, lang=lang)} – {_human_time(exp, lang=lang)}"
            elif eff:
                timing = f"mulai {_human_time(eff, lang=lang)}" if lang == "id" else f"from {_human_time(eff, lang=lang)}"
            elif exp:
                timing = f"s.d. {_human_time(exp, lang=lang)}" if lang == "id" else f"until {_human_time(exp, lang=lang)}"
            items.append({
                "event": _safe_text(w.get("event") or w.get("headline") or "Peringatan cuaca", 100),
                "severity": _safe_text(w.get("severity") or "", 32),
                "areas": ", ".join(_safe_text(a, 60) for a in (w.get("areas") or [])),
                "timing": timing,
            })

    incomplete_note = None
    if not ok:
        incomplete_note = (
            "Status peringatan resmi BMKG sedang belum lengkap atau tidak tersedia, jadi kondisi bebas peringatan belum dapat dipastikan."
            if lang == "id"
            else "BMKG warning status is incomplete or unavailable right now, so an all-clear cannot be confirmed."
        )
    return {
        "ok": ok,
        "status": _safe_text(warning_data.get("status") or ("ok" if ok else "unavailable"), 24),
        "scope": scope,
        "freshness": freshness,
        "retrieved_at_display": _iso_wib(retrieved_dt, retrieved_raw) if retrieved_raw else None,
        "items": items,
        "incomplete_note": incomplete_note,
    }


def _build_narrative(
    *,
    intent: str,
    headline: str,
    cards: list[dict[str, Any]],
    lead_card: dict[str, Any],
    is_route: bool,
    warnings_info: dict[str, Any] | None,
    route_label: str | None,
    lang: str = "id",
) -> str:
    """Write natural, concise editorial prose — zero raw JSON or internal field names."""
    parts: list[str] = [f"**{headline}**"]
    name = lead_card["name"]
    cond = str(lead_card.get("condition") or "").lower()
    temp = _fmt_temp(lead_card.get("temp_c"))
    feels = _fmt_temp(lead_card.get("feels_like_c"))
    prob = lead_card.get("rain_prob_pct")
    mm_txt = _fmt_mm(lead_card.get("precip_mm"), lang)
    risk = lead_card.get("rain_risk") or {}
    reconcile = lead_card.get("reconciliation") or {}
    trend = lead_card.get("trend") or {}

    if is_route and cards:
        if lang == "id":
            lead_line = f"Di sepanjang rute **{route_label}**, risiko hujan paling tinggi diperkirakan berada di **{name}**"
            if lead_card.get("peak_hour"):
                lead_line += f" sekitar pukul **{lead_card['peak_hour']} WIB**"
            if prob is not None:
                lead_line += f" (peluang sekitar **{prob}%**"
                if mm_txt and risk.get("intensity_note"):
                    lead_line += f" · {risk['intensity_note'].replace(' (', ', ').replace(')', '')}"
                lead_line += ")"
            lead_line += "."
            if trend.get("detail"):
                lead_line += f" {trend['detail']}"
            parts.append(lead_line)
            if len(cards) > 1:
                stop_bits = []
                for c in cards:
                    bit = f"**{c['name']}** {c['condition'].lower()}"
                    if c.get("temp_c") is not None:
                        bit += f" {_fmt_temp(c['temp_c'])}"
                    if c.get("rain_prob_pct") is not None:
                        bit += f" ({c['rain_prob_pct']}%)"
                    stop_bits.append(bit)
                parts.append("Ringkasan titik rute: " + " · ".join(stop_bits) + ".")
            parts.append("Kondisi lalu lintas dan waktu tempuh belum dicek langsung.")
        else:
            lead_line = f"Along **{route_label}**, the highest rain risk sits around **{name}**"
            if lead_card.get("peak_hour"):
                lead_line += f" near **{lead_card['peak_hour']} WIB**"
            if prob is not None:
                lead_line += f" (about **{prob}%** chance"
                if mm_txt and risk.get("intensity_note"):
                    lead_line += f", {risk['intensity_note']}"
                lead_line += ")"
            lead_line += "."
            if trend.get("detail"):
                lead_line += f" {trend['detail']}"
            parts.append(lead_line)
            parts.append("Live traffic and travel time were not checked.")
    elif intent == "compare" and len(cards) >= 2:
        if lang == "id":
            lines = []
            for c in cards[:4]:
                seg = f"**{c['name']}**: {c['condition']}"
                if c.get("temp_c") is not None:
                    seg += f", {_fmt_temp(c['temp_c'])}"
                if c.get("rain_prob_pct") is not None:
                    seg += f", peluang hujan {c['rain_prob_pct']}%"
                lines.append(f"- {seg}")
            parts.append("\n".join(lines))
        else:
            lines = []
            for c in cards[:4]:
                seg = f"**{c['name']}**: {c['condition']}"
                if c.get("temp_c") is not None:
                    seg += f", {_fmt_temp(c['temp_c'])}"
                if c.get("rain_prob_pct") is not None:
                    seg += f", {c['rain_prob_pct']}% rain chance"
                lines.append(f"- {seg}")
            parts.append("\n".join(lines))
    else:
        if lang == "id":
            s = f"Di **{name}**, kondisi saat ini cenderung {cond}"
            if temp:
                s += f" di suhu **{temp}**"
            if feels and feels != temp:
                s += f" (terasa sekitar **{feels}**)"
            s += "."
            if prob is not None:
                intensity = f" · {risk['intensity_note'].replace(' (', ', ').replace(')', '')}" if risk.get("intensity_note") else ""
                s += f" Peluang hujan di periode terdekat sekitar **{prob}%**{intensity}."
            if lead_card.get("bmkg_condition") and reconcile.get("status") != "aligned_agree":
                s += f" Prakiraan BMKG menampilkan kondisi {lead_card['bmkg_condition'].lower()}."
            parts.append(s)
        else:
            s = f"Around **{name}**, conditions are currently {cond}"
            if temp:
                s += f" at **{temp}**"
            if feels and feels != temp:
                s += f" (feels like **{feels}**)"
            s += "."
            if prob is not None:
                intensity = f", {risk['intensity_note']}" if risk.get("intensity_note") else ""
                s += f" Near-term rain chance is around **{prob}%**{intensity}."
            if lead_card.get("bmkg_condition") and reconcile.get("status") != "aligned_agree":
                s += f" BMKG forecasts {lead_card['bmkg_condition'].lower()}."
            parts.append(s)

    # Calm reconciliation note (never raw technical warning dump)
    if reconcile.get("status") in {"window_mismatch", "aligned_disagree"} and reconcile.get("summary"):
        parts.append(str(reconcile["summary"]))

    if warnings_info:
        if warnings_info.get("items"):
            first = warnings_info["items"][0]
            if lang == "id":
                parts.append(
                    f"Catatan peringatan BMKG: **{first['event']}**"
                    + (f" ({first['areas']})" if first.get("areas") else "")
                    + (f", berlaku {first['timing']}" if first.get("timing") else "")
                    + "."
                )
            else:
                parts.append(
                    f"Active BMKG warning: **{first['event']}**"
                    + (f" ({first['areas']})" if first.get("areas") else "")
                    + (f", valid {first['timing']}" if first.get("timing") else "")
                    + "."
                )
        elif warnings_info.get("incomplete_note"):
            parts.append(str(warnings_info["incomplete_note"]))

    return "\n\n".join(p for p in parts if p).strip()


# ---------------------------------------------------------------------------
# Public Entry Points
# ---------------------------------------------------------------------------


def build_editorial_weather_report(result: dict[str, Any], user_message: str = "") -> dict[str, Any]:
    """Convert a normalized weather tool result into humanized prose + `editorial_weather` block."""
    lang = detect_weather_language(user_message)

    # 1. Cache-metadata-only query
    if not isinstance(result, dict):
        msg = "Data cuaca belum dapat diverifikasi dari sumber saat ini." if lang == "id" else "I couldn't verify weather from a structured source right now."
        return {"prose": msg, "block": None, "follow_ups": []}

    if isinstance(result.get("sources"), list) and result.get("network_requested") is False:
        sources = [s for s in result["sources"] if isinstance(s, dict) and s.get("retrieved_at")]
        if not sources:
            msg = (
                "Belum ada waktu pembaruan cuaca yang tersimpan di cache lokal. Pemeriksaan ini tidak menghubungi penyedia cuaca."
                if lang == "id"
                else "No cached weather update timestamp was found locally. This check did not contact weather providers."
            )
            return {"prose": msg, "block": None, "follow_ups": []}
        lines = [
            "Pembaruan cuaca terakhir di cache lokal:" if lang == "id" else "Latest weather timestamps in the local cache:"
        ]
        for s in sources[:6]:
            s_name = _safe_text(s.get("source") or "Sumber cuaca", 48)
            s_dt = _parse_wib(s.get("retrieved_at"))
            age = _human_cache_age(s.get("cache_age_seconds"), lang)
            fresh = _human_freshness(s.get("freshness"), s.get("source_status"), lang)
            lines.append(f"- **{s_name}**: {_human_time(s_dt, lang=lang, include_date=True)} ({fresh}, {age}).")
        return {"prose": "\n".join(lines), "block": None, "follow_ups": []}

    # 2. Ambiguous location (never invent weather!)
    candidates = result.get("candidates")
    if result.get("status") == "ambiguous" and isinstance(candidates, list):
        req = _safe_text((result.get("location") or {}).get("requested") if isinstance(result.get("location"), dict) else "lokasi tersebut", 64)
        header = (
            f"Ada lebih dari satu lokasi bernama **{req}**. Yang mana yang dimaksud?"
            if lang == "id"
            else f"I found more than one place named **{req}**. Which one do you mean?"
        )
        lines = [header]
        for c in candidates[:5]:
            if isinstance(c, dict) and c.get("label"):
                note = _safe_text(c.get("note"), 120)
                lines.append(f"- {_safe_text(c['label'], 100)}" + (f" — {note}" if note else ""))
        return {"prose": "\n".join(lines), "block": None, "follow_ups": []}

    intent = detect_weather_intent(user_message, result)
    warnings_info = _format_warnings_info(result, lang=lang)
    route = result.get("route") if isinstance(result.get("route"), dict) else None
    is_route = route is not None
    tonight_mode = intent == "tonight"

    dep_window: tuple[datetime | None, datetime | None] = (None, None)
    win = result.get("window") if isinstance(result.get("window"), dict) else {}
    if win:
        dep_window = (
            _parse_wib(win.get("evaluated_from") or win.get("departure_time") or win.get("start")),
            _parse_wib(win.get("evaluated_through") or win.get("arrival_time") or win.get("end")),
        )

    cards: list[dict[str, Any]] = []
    route_label: str | None = None

    if is_route:
        origin = _safe_text(route.get("origin") or "Asal", 48)
        dest = _safe_text(route.get("destination") or "Tujuan", 48)
        route_label = f"{origin} → {dest}"
        stops = [s for s in (result.get("stops") or []) if isinstance(s, dict)]
        for i, stop in enumerate(stops[:6]):
            role = "origin" if i == 0 else ("destination" if i == len(stops) - 1 else "corridor")
            cards.append(_extract_location_card(stop, role=role, lang=lang, departure_window=dep_window, tonight_mode=tonight_mode))
    elif isinstance(result.get("locations"), list):
        locs = [item for item in result["locations"] if isinstance(item, dict)]
        for item in locs[:8]:
            cards.append(_extract_location_card(item, role="point", lang=lang, departure_window=dep_window, tonight_mode=tonight_mode))
    elif isinstance(result.get("providers"), dict):
        cards.append(_extract_location_card(result, role="point", lang=lang, departure_window=dep_window, tonight_mode=tonight_mode))
    elif warnings_info is not None:
        # Warnings-only response
        headline = _build_headline("warning", [], {"rain_risk": {"level": "unknown"}, "name": warnings_info["scope"]}, lang=lang)
        if warnings_info["items"]:
            lines = [f"**{headline}**"]
            for item in warnings_info["items"]:
                seg = f"- **{item['event']}**"
                if item.get("severity"):
                    seg += f" ({item['severity']})"
                if item.get("areas"):
                    seg += f" — {item['areas']}"
                if item.get("timing"):
                    seg += f" · {item['timing']}"
                lines.append(seg)
            if warnings_info.get("incomplete_note"):
                lines.append("")
                lines.append(str(warnings_info["incomplete_note"]))
            prose = "\n".join(lines)
        elif warnings_info.get("incomplete_note"):
            prose = f"**{headline}**\n\n{warnings_info['incomplete_note']}"
        else:
            prose = (
                f"**Tidak ada peringatan cuaca aktif untuk {warnings_info['scope']}.**"
                if lang == "id"
                else f"**No active BMKG warnings for {warnings_info['scope']} at this check.**"
            )
        block = {
            "type": "editorial_weather",
            "version": 1,
            "intent": "warning",
            "language": lang,
            "eyebrow": "PERINGATAN CUACA · BMKG" if lang == "id" else "OFFICIAL WARNING · BMKG",
            "headline": headline,
            "summary": warnings_info.get("incomplete_note") or (
                f"Cakupan: {warnings_info['scope']} ({len(warnings_info['items'])} peringatan aktif)."
                if lang == "id"
                else f"Scope: {warnings_info['scope']} ({len(warnings_info['items'])} active warning(s))."
            ),
            "tone": "risk" if warnings_info["items"] else "neutral",
            "locations": [],
            "warnings": warnings_info,
            "recommendations": _build_recommendations("warning", {"name": warnings_info["scope"], "rain_risk": {"level": "unknown"}}, [], is_route=False, warnings_info=warnings_info, lang=lang),
            "reconciliation": {
                "status": "single_provider" if warnings_info["ok"] else "unavailable",
                "confidence_level": "strong" if warnings_info["ok"] else "unavailable",
                "label": "BMKG CAP Nowcast",
                "summary": warnings_info.get("incomplete_note") or ("Sumber peringatan resmi BMKG." if lang == "id" else "Official BMKG nowcast feed."),
            },
            "follow_ups": _build_follow_ups("warning", [], is_route=False, lang=lang),
        }
        return {"prose": prose, "block": block, "follow_ups": block["follow_ups"]}
    else:
        status = _safe_text(result.get("status") or "unavailable", 32)
        error = _safe_text(result.get("error") or ("Data cuaca belum tersedia." if lang == "id" else "No verified weather data returned."), 180)
        return {
            "prose": f"Cuaca belum bisa diverifikasi saat ini ({status}): {error}" if lang == "id" else f"I couldn't verify weather right now ({status}): {error}",
            "block": None,
            "follow_ups": [],
        }

    # Select lead card (highest rain risk on routes/comparisons)
    usable_cards = [c for c in cards if c.get("ok") or c.get("temp_c") is not None or c.get("timeline")]
    lead_card = max(usable_cards or cards, key=_risk_score)
    if (is_route or len(cards) >= 2) and _risk_score(lead_card)[0] >= 2:
        lead_card["is_highest_risk"] = True

    headline = _build_headline(intent, cards, lead_card, lang=lang)
    eyebrow_map_id = {
        "current": "BRIEFING CUACA",
        "commute": "CUACA PERJALANAN",
        "departure_check": "CEK KEBERANGKATAN",
        "tonight": "PRAKIRAAN MALAM",
        "compare": "PERBANDINGAN CUACA",
        "warning": "PERINGATAN CUACA",
        "followup": "LANJUTAN CUACA",
    }
    eyebrow_map_en = {
        "current": "WEATHER BRIEFING",
        "commute": "COMMUTE WEATHER",
        "departure_check": "DEPARTURE CHECK",
        "tonight": "TONIGHT OUTLOOK",
        "compare": "WEATHER COMPARISON",
        "warning": "WEATHER WARNING",
        "followup": "WEATHER FOLLOW-UP",
    }
    eyebrow = (eyebrow_map_id if lang == "id" else eyebrow_map_en).get(intent, "WEATHER BRIEFING")

    recommendations = _build_recommendations(
        intent,
        lead_card,
        cards,
        is_route=is_route,
        warnings_info=warnings_info,
        lang=lang,
    )
    follow_ups = _build_follow_ups(intent, cards, is_route=is_route, lang=lang)
    prose = _build_narrative(
        intent=intent,
        headline=headline,
        cards=cards,
        lead_card=lead_card,
        is_route=is_route,
        warnings_info=warnings_info,
        route_label=route_label,
        lang=lang,
    )

    summary_line = (
        prose.split("\n\n", 2)[1].replace("**", "")
        if len(prose.split("\n\n", 2)) >= 2
        else headline
    )

    block: dict[str, Any] = {
        "type": "editorial_weather",
        "version": 1,
        "intent": intent,
        "language": lang,
        "eyebrow": eyebrow,
        "headline": headline,
        "summary": summary_line[:320],
        "route_label": route_label,
        "tone": lead_card.get("tone") or "neutral",
        "lead_location_id": lead_card.get("id"),
        "window_label": (
            f"{_human_time(dep_window[0], lang=lang)} – {_human_time(dep_window[1], lang=lang)}"
            if dep_window[0] and dep_window[1]
            else None
        ),
        "traffic_note": (
            ("Lalu lintas & estimasi waktu tempuh belum dicek langsung." if lang == "id" else "Live traffic and travel time were not checked.")
            if is_route
            else None
        ),
        "reconciliation": lead_card.get("reconciliation"),
        "locations": [
            {
                "id": c["id"],
                "name": c["name"],
                "display_name": c["display_name"],
                "precision": c["precision"],
                "role": c["role"],
                "condition": c["condition"],
                "bmkg_condition": c.get("bmkg_condition"),
                "icon_kind": c["icon_kind"],
                "tone": c["tone"],
                "temp_c": c["temp_c"],
                "feels_like_c": c["feels_like_c"],
                "humidity_pct": c["humidity_pct"],
                "wind_kmh": c["wind_kmh"],
                "precip_mm": c["precip_mm"],
                "rain_prob_pct": c["rain_prob_pct"],
                "peak_hour": c["peak_hour"],
                "rain_risk": c["rain_risk"],
                "trend": c["trend"],
                "timeline": c["timeline"],
                "is_highest_risk": c["is_highest_risk"],
                "reconciliation": c["reconciliation"],
                "source_details": c["source_details"],
                "ok": c["ok"],
                "error": c["error"],
                "candidates": c["candidates"],
            }
            for c in cards[:6]
        ],
        "recommendations": recommendations,
        "warnings": warnings_info,
        "follow_ups": follow_ups,
    }
    return {"prose": prose, "block": block, "follow_ups": follow_ups}


def format_editorial_weather_message(result: dict[str, Any], user_message: str = "") -> str:
    """Render natural editorial prose plus compact `aoi-block` payload for Friday Chat."""
    built = build_editorial_weather_report(result, user_message)
    prose = built["prose"]
    block = built["block"]
    if not block:
        return prose
    block_json = json.dumps(block, ensure_ascii=False, separators=(",", ":"))
    if len(block_json) > 18_000:
        # Trim timeline density if huge multi-stop payload approaches cache limit
        for loc in block.get("locations") or []:
            if isinstance(loc.get("timeline"), list):
                loc["timeline"] = loc["timeline"][:6]
        block_json = json.dumps(block, ensure_ascii=False, separators=(",", ":"))
    return f"{prose}\n\n```aoi-block\n{block_json}\n```"


def answer_weather_followup_from_context(
    user_message: str,
    context_block: dict[str, Any] | None,
) -> str | None:
    """Answer short follow-up questions directly from a fresh `editorial_weather` snapshot when covered."""
    if not isinstance(context_block, dict) or context_block.get("type") != "editorial_weather":
        return None
    locations = [loc for loc in (context_block.get("locations") or []) if isinstance(loc, dict)]
    if not locations:
        return None

    lang = detect_weather_language(user_message)
    raw = str(user_message or "").casefold().strip()

    # Check if user asked specifically for one location already in context
    matched_loc = next(
        (loc for loc in locations if str(loc.get("name") or "").casefold() and str(loc.get("name") or "").casefold() in raw),
        None,
    )
    target = matched_loc or next(
        (loc for loc in locations if loc.get("id") == context_block.get("lead_location_id")),
        locations[0],
    )
    timeline = [t for t in (target.get("timeline") or []) if isinstance(t, dict)]

    # 1. "Cek Pekayon aja"
    if matched_loc and re.search(r"\b(?:aja|saja|only|fokus)\b", raw):
        t_cond = str(target.get("condition") or "").lower()
        t_temp = _fmt_temp(target.get("temp_c"))
        t_prob = target.get("rain_prob_pct")
        t_trend = ((target.get("trend") or {}).get("detail")) or ""
        prose = (
            f"**Fokus di {target['name']}:** kondisi {t_cond}"
            + (f" ({t_temp})" if t_temp else "")
            + (f", peluang hujan sekitar **{t_prob}%**" if t_prob is not None else "")
            + "."
            + (f" {t_trend}" if t_trend else "")
            if lang == "id"
            else f"**Focusing on {target['name']}:** {t_cond}"
            + (f" ({t_temp})" if t_temp else "")
            + (f", about **{t_prob}%** rain chance" if t_prob is not None else "")
            + "."
            + (f" {t_trend}" if t_trend else "")
        )
        return prose

    # 2. "Kalau berangkat jam 6?" / "jam 18"
    hm = re.search(r"(?:jam|pukul|at)\s*(\d{1,2})(?:[:.](\d{2}))?", raw)
    if hm and timeline:
        hour_num = int(hm.group(1))
        if hour_num < 12 and any(k in raw for k in ("sore", "malam", "malem", "pm")):
            hour_num += 12
        elif hour_num <= 8 and re.search(r"\b(?:berangkat|pulang|malam|malem|sore)\b", raw):
            # Evening commute ambiguity when prior timeline only covers afternoon/evening
            pm_match = next((t for t in timeline if _parse_wib(t.get("valid_at")) and _parse_wib(t["valid_at"]).hour == hour_num + 12), None)
            if pm_match:
                hour_num += 12
        slot = next((t for t in timeline if _parse_wib(t.get("valid_at")) and _parse_wib(t["valid_at"]).hour == hour_num), None)
        if slot:
            hh = slot.get("hour") or f"{hour_num:02d}.00"
            prob = slot.get("rain_prob_pct")
            temp = _fmt_temp(slot.get("temp_c"))
            mm_txt = _fmt_mm(slot.get("precip_mm"), lang)
            risk = interpret_rain_risk(probability_pct=prob, precip_mm=_as_num(slot.get("precip_mm")), condition=slot.get("condition"), lang=lang)
            if lang == "id":
                line = f"**Sekitar pukul {hh} WIB di {target['name']}:** {risk['label'].lower()}"
                if prob is not None:
                    line += f" (peluang **{prob}%**"
                    if mm_txt and risk.get("intensity_note"):
                        line += f", {risk['intensity_note']}"
                    line += ")"
                if temp:
                    line += f", suhu sekitar **{temp}**"
                line += "."
                return line
            line = f"**Around {hh} WIB near {target['name']}:** {risk['label'].lower()}"
            if prob is not None:
                line += f" (**{prob}%** chance"
                if mm_txt and risk.get("intensity_note"):
                    line += f", {risk['intensity_note']}"
                line += ")"
            if temp:
                line += f", around **{temp}**"
            return line + "."
        # Requested hour isn't inside the cached window → signal fresh fetch needed
        return None

    # 3. "Ada kemungkinan hujan reda?"
    if re.search(r"\b(?:reda|berhenti|awet|clear\s+up|stop\s+raining)\b", raw) and timeline:
        later_dry = next((t for t in timeline if (t.get("rain_prob_pct") is not None and float(t["rain_prob_pct"]) < 40)), None)
        if later_dry:
            return (
                f"Berdasarkan prakiraan terakhir di **{target['name']}**, peluang hujan mulai turun di bawah 40% sekitar pukul **{later_dry['hour']} WIB** ({later_dry['rain_prob_pct']}%)."
                if lang == "id"
                else f"Based on the latest forecast for **{target['name']}**, rain chance drops below 40% around **{later_dry['hour']} WIB** ({later_dry['rain_prob_pct']}%)."
            )
        return (
            f"Dalam rentang jam yang sudah dicek untuk **{target['name']}**, belum terlihat penurunan tajam di bawah 40% — hujan masih berpotensi bertahan."
            if lang == "id"
            else f"Across the checked window for **{target['name']}**, rain chances stay at or above 40% — no clear break is visible yet."
        )

    # 4. "Kalau gw naik motor gimana?"
    if re.search(r"\b(?:motor|motorbike|ride)\b", raw):
        level = ((target.get("rain_risk") or {}).get("level")) or "unknown"
        if level in {"likely", "persisting"}:
            return (
                f"Untuk naik motor di sekitar **{target['name']}**, sebaiknya siapkan jas hujan (bukan payung), bungkus tas/elektronik dengan plastik kedap air, dan kurangi kecepatan karena jalan berpotensi licin. Kondisi lalu lintas belum dicek langsung."
                if lang == "id"
                else f"For riding near **{target['name']}**, bring a proper raincoat, waterproof your bag/electronics, and leave extra braking margin for wet roads. Live traffic was not checked."
            )
        if level == "possible":
            return (
                f"Masih cukup memungkinkan naik motor di sekitar **{target['name']}**, tapi simpan jas hujan di jok/tas karena hujan ringan masih mungkin turun."
                if lang == "id"
                else f"Riding near **{target['name']}** looks reasonable, though keeping a raincoat packed is wise since passing rain is possible."
            )
        return (
            f"Dari sisi cuaca, naik motor di sekitar **{target['name']}** terlihat cukup aman pada rentang ini. Tetap cek ulang jika berangkat jauh lebih malam."
            if lang == "id"
            else f"Weather-wise, riding near **{target['name']}** looks fairly comfortable in this window."
        )

    return None
