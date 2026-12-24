"""Deterministic Location Intelligence Layer (`web_intel/location_resolver.py`).

Pure domain module (no API/FastAPI imports, zero LLM calls).
Resolves Indonesian and global place expressions into canonical, provenance-bearing
locations with administrative hierarchy, coordinates, provider IDs (BMKG ADM4),
confidence scores, explicit ambiguity handling, and clearly labeled broader-area
fallbacks when geographically justified.
"""

from __future__ import annotations

import re
import urllib.parse
from datetime import datetime, timedelta, timezone
from typing import Any

WIB = timezone(timedelta(hours=7))
OPEN_METEO_GEOCODING = "https://geocoding-api.open-meteo.com/v1/search"
NOMINATIM_SEARCH = "https://nominatim.openstreetmap.org/search"

_REGISTRY_VERIFIED_AT = "2026-12-24T00:00:00+07:00"

_ADMIN_PREFIX_RE = re.compile(
    r"^(?:kota|kabupaten|kab\.?|kecamatan|kec\.?|kelurahan|kel\.?|desa|ds\.?|provinsi|prov\.?|daerah\s+khusus\s+ibukota)\s+",
    re.IGNORECASE,
)

_INDONESIA_HINT_RE = re.compile(
    r"\b(?:indonesia|jabodetabek|jakarta|dki|jawa\s+(?:barat|tengah|timur)|jabar|jateng|jatim|"
    r"banten|bekasi|depok|bogor|tangerang|tangsel|cikarang|cibitung|tambun|karawang|bandung|"
    r"surabaya|semarang|yogyakarta|jogja|yogya|diy|bali|denpasar|medan|makassar|palembang|"
    r"malang|solo|surakarta|jayapura|ambon|manado|balikpapan|samarinda|pontianak|batam|pekanbaru|"
    r"kec\.?|kecamatan|kel\.?|kelurahan|kab\.?|kabupaten|desa|jaksel|jakpus|jakbar|jaktim|jakut)\b",
    re.IGNORECASE,
)

_INTL_HINT_RE = re.compile(
    r"\b(?:japan|tokyo|osaka|kyoto|singapore|malaysia|kuala\s+lumpur|thailand|bangkok|vietnam|korea|seoul|"
    r"china|taiwan|usa|united\s+states|new\s+york|los\s+angeles|san\s+francisco|chicago|london|uk|"
    r"united\s+kingdom|france|paris|germany|berlin|netherlands|amsterdam|australia|sydney|melbourne|canada|india|dubai)\b",
    re.IGNORECASE,
)

_PRECISE_LOCATION_MARKERS = re.compile(
    r"(?:\b(?:jalan|jl\.?|street|st\.?|road|rd\.?|avenue|ave\.?|gang|gg\.?|rt|rw|unit|apartment|apt\.?|house number)\b|"
    r"\b\d{4,6}\b|@)",
    re.IGNORECASE,
)

_COORD_ONLY_RE = re.compile(
    r"^\s*(?P<lat>-?\d{1,2}(?:\.\d+)?)\s*[,;/\s]\s*(?P<lon>-?\d{1,3}(?:\.\d+)?)\s*$"
)

# Canonical reusable location registry.
# Preserves exact keys/BMKG ADM4s expected by existing AOI contracts while adding
# structured Indonesian administrative hierarchies so kecamatan/kelurahan/kabupaten/kota
# are distinguished cleanly and never conflated.
KNOWN_LOCATIONS: dict[str, dict[str, Any]] = {
    "pekayon": {
        "name": "Pekayon Jaya",
        "display": "Pekayon Jaya, Bekasi Selatan, Kota Bekasi",
        "aliases": (
            "pekayon jaya", "pekayon", "bekasi selatan", "home", "rumah",
            "kelurahan pekayon jaya", "kecamatan bekasi selatan",
        ),
        "hierarchy": {
            "kelurahan": "Pekayon Jaya",
            "kecamatan": "Bekasi Selatan",
            "kabupaten_kota": "Kota Bekasi",
            "provinsi": "Jawa Barat",
            "country": "Indonesia",
        },
        "country_code": "ID",
        "country": "Indonesia",
        "admin1": "Jawa Barat",
        "admin2": "Kota Bekasi",
        "latitude": -6.265,
        "longitude": 106.979,
        "adm4": "32.75.04.1001",
        "timezone": "Asia/Jakarta",
        "representative": True,
    },
    "waluya": {
        "name": "Waluya",
        "display": "Waluya, Cikarang Utara, Kabupaten Bekasi",
        "aliases": (
            "waluya", "cikarang utara", "cikarang", "work", "workplace", "kantor", "tempat kerja",
            "desa waluya", "kecamatan cikarang utara",
        ),
        "hierarchy": {
            "kelurahan": "Waluya",
            "kecamatan": "Cikarang Utara",
            "kabupaten_kota": "Kabupaten Bekasi",
            "provinsi": "Jawa Barat",
            "country": "Indonesia",
        },
        "country_code": "ID",
        "country": "Indonesia",
        "admin1": "Jawa Barat",
        "admin2": "Kabupaten Bekasi",
        "latitude": -6.2611,
        "longitude": 107.1903,
        "adm4": "32.16.09.2004",
        "timezone": "Asia/Jakarta",
        "representative": True,
    },
    "simpangan": {
        "name": "Simpangan",
        "display": "Simpangan, Cikarang Utara, Kabupaten Bekasi",
        "aliases": ("simpangan", "lemahabang cikarang", "lemahabang cikarang utara", "desa simpangan"),
        "hierarchy": {
            "kelurahan": "Simpangan",
            "kecamatan": "Cikarang Utara",
            "kabupaten_kota": "Kabupaten Bekasi",
            "provinsi": "Jawa Barat",
            "country": "Indonesia",
        },
        "country_code": "ID",
        "country": "Indonesia",
        "admin1": "Jawa Barat",
        "admin2": "Kabupaten Bekasi",
        "latitude": -6.274837654,
        "longitude": 107.177424173,
        "adm4": "32.16.09.2007",
        "timezone": "Asia/Jakarta",
        "representative": True,
    },
    "cikarang_pusat": {
        "name": "Cikarang Pusat",
        "display": "Sukamahi, Cikarang Pusat, Kabupaten Bekasi",
        "aliases": ("cikarang pusat", "sukamahi", "deltamas", "kota deltamas"),
        "hierarchy": {
            "kelurahan": "Sukamahi",
            "kecamatan": "Cikarang Pusat",
            "kabupaten_kota": "Kabupaten Bekasi",
            "provinsi": "Jawa Barat",
            "country": "Indonesia",
        },
        "country_code": "ID",
        "country": "Indonesia",
        "admin1": "Jawa Barat",
        "admin2": "Kabupaten Bekasi",
        "latitude": -6.3649,
        "longitude": 107.1725,
        "adm4": "32.16.20.2001",
        "timezone": "Asia/Jakarta",
        "representative": True,
    },
    "cikarang_barat": {
        "name": "Cikarang Barat",
        "display": "Telaga Asih, Cikarang Barat, Kabupaten Bekasi",
        "aliases": ("cikarang barat", "telaga asih", "mm2100"),
        "hierarchy": {
            "kelurahan": "Telaga Asih",
            "kecamatan": "Cikarang Barat",
            "kabupaten_kota": "Kabupaten Bekasi",
            "provinsi": "Jawa Barat",
            "country": "Indonesia",
        },
        "country_code": "ID",
        "country": "Indonesia",
        "admin1": "Jawa Barat",
        "admin2": "Kabupaten Bekasi",
        "latitude": -6.2745,
        "longitude": 107.0997,
        "adm4": "32.16.08.1001",
        "timezone": "Asia/Jakarta",
        "representative": True,
    },
    "cikarang_timur": {
        "name": "Cikarang Timur",
        "display": "Sertajaya, Cikarang Timur, Kabupaten Bekasi",
        "aliases": ("cikarang timur", "sertajaya", "jababeka timur"),
        "hierarchy": {
            "kelurahan": "Sertajaya",
            "kecamatan": "Cikarang Timur",
            "kabupaten_kota": "Kabupaten Bekasi",
            "provinsi": "Jawa Barat",
            "country": "Indonesia",
        },
        "country_code": "ID",
        "country": "Indonesia",
        "admin1": "Jawa Barat",
        "admin2": "Kabupaten Bekasi",
        "latitude": -6.3065,
        "longitude": 107.2073,
        "adm4": "32.16.11.2001",
        "timezone": "Asia/Jakarta",
        "representative": True,
    },
    "kabupaten_bekasi": {
        "name": "Kabupaten Bekasi",
        "display": "Cikarang Pusat, Kabupaten Bekasi (representative for Kabupaten Bekasi)",
        "aliases": ("kabupaten bekasi", "kab bekasi", "kab. bekasi", "bekasi kabupaten", "bekasi regency"),
        "hierarchy": {
            "kelurahan": "Sukamahi",
            "kecamatan": "Cikarang Pusat",
            "kabupaten_kota": "Kabupaten Bekasi",
            "provinsi": "Jawa Barat",
            "country": "Indonesia",
        },
        "country_code": "ID",
        "country": "Indonesia",
        "admin1": "Jawa Barat",
        "admin2": "Kabupaten Bekasi",
        "latitude": -6.3649,
        "longitude": 107.1725,
        "adm4": "32.16.20.2001",
        "timezone": "Asia/Jakarta",
        "representative": True,
        "precision_override": "regency_representative",
    },
    "bekasi_kota": {
        "name": "Bekasijaya",
        "display": "Bekasijaya, Kota Bekasi (representative for Bekasi Kota)",
        "aliases": ("bekasi kota", "kota bekasi", "bekasijaya", "bekasi timur"),
        "hierarchy": {
            "kelurahan": "Bekasijaya",
            "kecamatan": "Bekasi Timur",
            "kabupaten_kota": "Kota Bekasi",
            "provinsi": "Jawa Barat",
            "country": "Indonesia",
        },
        "country_code": "ID",
        "country": "Indonesia",
        "admin1": "Jawa Barat",
        "admin2": "Kota Bekasi",
        "adm4": "32.75.01.1001",
        "geocode_name": "Bekasijaya, Indonesia",
        "timezone": "Asia/Jakarta",
        "representative": True,
    },
    "bekasi_utara": {
        "name": "Bekasi Utara",
        "display": "Harapan Jaya, Bekasi Utara, Kota Bekasi",
        "aliases": ("bekasi utara", "harapan jaya", "kaliabang tengah", "summarecon bekasi"),
        "hierarchy": {
            "kelurahan": "Harapan Jaya",
            "kecamatan": "Bekasi Utara",
            "kabupaten_kota": "Kota Bekasi",
            "provinsi": "Jawa Barat",
            "country": "Indonesia",
        },
        "country_code": "ID",
        "country": "Indonesia",
        "admin1": "Jawa Barat",
        "admin2": "Kota Bekasi",
        "latitude": -6.2050,
        "longitude": 107.0110,
        "adm4": "32.75.03.1002",
        "timezone": "Asia/Jakarta",
        "representative": True,
    },
    "bekasi_barat": {
        "name": "Bekasi Barat",
        "display": "Kota Baru, Bekasi Barat, Kota Bekasi",
        "aliases": ("bekasi barat", "bintara", "kranji", "jaka sampurna", "jakasampurna"),
        "hierarchy": {
            "kelurahan": "Kota Baru",
            "kecamatan": "Bekasi Barat",
            "kabupaten_kota": "Kota Bekasi",
            "provinsi": "Jawa Barat",
            "country": "Indonesia",
        },
        "country_code": "ID",
        "country": "Indonesia",
        "admin1": "Jawa Barat",
        "admin2": "Kota Bekasi",
        "latitude": -6.2248,
        "longitude": 106.9688,
        "adm4": "32.75.02.1001",
        "timezone": "Asia/Jakarta",
        "representative": True,
    },
    "cibitung": {
        "name": "Wanasari",
        "display": "Wanasari, Cibitung, Kabupaten Bekasi",
        "aliases": ("cibitung", "wanasari"),
        "hierarchy": {
            "kelurahan": "Wanasari",
            "kecamatan": "Cibitung",
            "kabupaten_kota": "Kabupaten Bekasi",
            "provinsi": "Jawa Barat",
            "country": "Indonesia",
        },
        "country_code": "ID",
        "country": "Indonesia",
        "admin1": "Jawa Barat",
        "admin2": "Kabupaten Bekasi",
        "adm4": "32.16.07.1001",
        "geocode_name": "Wanasari, Indonesia",
        "timezone": "Asia/Jakarta",
        "representative": True,
    },
    "jakarta": {
        "name": "Gambir",
        "display": "Gambir, Jakarta Pusat (representative for Jakarta)",
        "aliases": ("jakarta", "dki jakarta", "gambir", "jakarta pusat", "jakpus", "jkt"),
        "hierarchy": {
            "kelurahan": "Gambir",
            "kecamatan": "Gambir",
            "kabupaten_kota": "Jakarta Pusat",
            "provinsi": "DKI Jakarta",
            "country": "Indonesia",
        },
        "country_code": "ID",
        "country": "Indonesia",
        "admin1": "DKI Jakarta",
        "admin2": "Jakarta Pusat",
        "adm4": "31.71.01.1001",
        "geocode_name": "Gambir, Indonesia",
        "timezone": "Asia/Jakarta",
        "representative": True,
    },
    "jakarta_selatan": {
        "name": "Jakarta Selatan",
        "display": "Kebayoran Baru, Jakarta Selatan, DKI Jakarta",
        "aliases": ("jakarta selatan", "jaksel", "kebayoran baru", "kemang", "tebet", "scbd", "senopati"),
        "hierarchy": {
            "kelurahan": "Selong",
            "kecamatan": "Kebayoran Baru",
            "kabupaten_kota": "Jakarta Selatan",
            "provinsi": "DKI Jakarta",
            "country": "Indonesia",
        },
        "country_code": "ID",
        "country": "Indonesia",
        "admin1": "DKI Jakarta",
        "admin2": "Jakarta Selatan",
        "latitude": -6.2442,
        "longitude": 106.8006,
        "adm4": "31.74.07.1001",
        "timezone": "Asia/Jakarta",
        "representative": True,
    },
    "jakarta_barat": {
        "name": "Jakarta Barat",
        "display": "Tanjung Duren, Grogol Petamburan, Jakarta Barat",
        "aliases": ("jakarta barat", "jakbar", "grogol", "grogol petamburan", "tanjung duren", "kebon jeruk"),
        "hierarchy": {
            "kelurahan": "Tanjung Duren Utara",
            "kecamatan": "Grogol Petamburan",
            "kabupaten_kota": "Jakarta Barat",
            "provinsi": "DKI Jakarta",
            "country": "Indonesia",
        },
        "country_code": "ID",
        "country": "Indonesia",
        "admin1": "DKI Jakarta",
        "admin2": "Jakarta Barat",
        "latitude": -6.174,
        "longitude": 106.789,
        "adm4": "31.73.02.1005",
        "timezone": "Asia/Jakarta",
        "representative": True,
    },
    "jakarta_timur": {
        "name": "Jakarta Timur",
        "display": "Jatinegara, Jakarta Timur, DKI Jakarta",
        "aliases": ("jakarta timur", "jaktim", "jatinegara", "rawamangun", "cakung", "cibubur"),
        "hierarchy": {
            "kelurahan": "Bali Mester",
            "kecamatan": "Jatinegara",
            "kabupaten_kota": "Jakarta Timur",
            "provinsi": "DKI Jakarta",
            "country": "Indonesia",
        },
        "country_code": "ID",
        "country": "Indonesia",
        "admin1": "DKI Jakarta",
        "admin2": "Jakarta Timur",
        "latitude": -6.2250,
        "longitude": 106.8700,
        "adm4": "31.75.03.1001",
        "timezone": "Asia/Jakarta",
        "representative": True,
    },
    "jakarta_utara": {
        "name": "Jakarta Utara",
        "display": "Kelapa Gading, Jakarta Utara, DKI Jakarta",
        "aliases": ("jakarta utara", "jakut", "kelapa gading", "tanjung priok", "pluit", "pik"),
        "hierarchy": {
            "kelurahan": "Kelapa Gading Timur",
            "kecamatan": "Kelapa Gading",
            "kabupaten_kota": "Jakarta Utara",
            "provinsi": "DKI Jakarta",
            "country": "Indonesia",
        },
        "country_code": "ID",
        "country": "Indonesia",
        "admin1": "DKI Jakarta",
        "admin2": "Jakarta Utara",
        "latitude": -6.1574,
        "longitude": 106.9045,
        "adm4": "31.72.06.1001",
        "timezone": "Asia/Jakarta",
        "representative": True,
    },
    "depok": {
        "name": "Pancoran Mas",
        "display": "Pancoran Mas, Depok (representative for Depok)",
        "aliases": ("depok", "kota depok", "pancoran mas", "margonda"),
        "hierarchy": {
            "kelurahan": "Pancoran Mas",
            "kecamatan": "Pancoran Mas",
            "kabupaten_kota": "Kota Depok",
            "provinsi": "Jawa Barat",
            "country": "Indonesia",
        },
        "country_code": "ID",
        "country": "Indonesia",
        "admin1": "Jawa Barat",
        "admin2": "Kota Depok",
        "adm4": "32.76.01.1008",
        "geocode_name": "Pancoran Mas, Indonesia",
        "timezone": "Asia/Jakarta",
        "representative": True,
    },
    "bogor": {
        "name": "Paledang",
        "display": "Paledang, Kota Bogor (representative for Bogor)",
        "aliases": ("bogor", "kota bogor", "paledang"),
        "hierarchy": {
            "kelurahan": "Paledang",
            "kecamatan": "Bogor Tengah",
            "kabupaten_kota": "Kota Bogor",
            "provinsi": "Jawa Barat",
            "country": "Indonesia",
        },
        "country_code": "ID",
        "country": "Indonesia",
        "admin1": "Jawa Barat",
        "admin2": "Kota Bogor",
        "adm4": "32.71.03.1002",
        "geocode_name": "Paledang, Indonesia",
        "timezone": "Asia/Jakarta",
        "representative": True,
    },
    "tangerang": {
        "name": "Sukarasa",
        "display": "Sukarasa, Kota Tangerang (representative for Tangerang)",
        "aliases": ("tangerang", "kota tangerang", "sukarasa"),
        "hierarchy": {
            "kelurahan": "Sukarasa",
            "kecamatan": "Tangerang",
            "kabupaten_kota": "Kota Tangerang",
            "provinsi": "Banten",
            "country": "Indonesia",
        },
        "country_code": "ID",
        "country": "Indonesia",
        "admin1": "Banten",
        "admin2": "Kota Tangerang",
        "adm4": "36.71.01.1001",
        "geocode_name": "Sukarasa, Indonesia",
        "timezone": "Asia/Jakarta",
        "representative": True,
    },
    "tangerang_selatan": {
        "name": "Tangerang Selatan",
        "display": "Serpong, Tangerang Selatan, Banten",
        "aliases": ("tangerang selatan", "tangsel", "bsd", "bsd city", "serpong", "bintaro", "ciputat", "pamulang"),
        "hierarchy": {
            "kelurahan": "Serpong",
            "kecamatan": "Serpong",
            "kabupaten_kota": "Kota Tangerang Selatan",
            "provinsi": "Banten",
            "country": "Indonesia",
        },
        "country_code": "ID",
        "country": "Indonesia",
        "admin1": "Banten",
        "admin2": "Kota Tangerang Selatan",
        "latitude": -6.3006,
        "longitude": 106.6669,
        "adm4": "36.74.01.1001",
        "timezone": "Asia/Jakarta",
        "representative": True,
    },
    "undira": {
        "name": "Tanjung Duren",
        "display": "Tanjung Duren, Jakarta Barat (representative for UNDIRA)",
        "aliases": ("undira", "universitas dian nusantara", "kampus undira", "kampus", "undira tanjung duren", "kampus undira tanjung duren"),
        "hierarchy": {
            "kelurahan": "Tanjung Duren Utara",
            "kecamatan": "Grogol Petamburan",
            "kabupaten_kota": "Jakarta Barat",
            "provinsi": "DKI Jakarta",
            "country": "Indonesia",
        },
        "country_code": "ID",
        "country": "Indonesia",
        "admin1": "DKI Jakarta",
        "admin2": "Jakarta Barat",
        "latitude": -6.174,
        "longitude": 106.789,
        "timezone": "Asia/Jakarta",
        "representative": True,
    },
    "karawang": {
        "name": "Karawang",
        "display": "Karawang Barat, Kabupaten Karawang, Jawa Barat",
        "aliases": ("karawang", "kabupaten karawang", "karawang barat"),
        "hierarchy": {
            "kecamatan": "Karawang Barat",
            "kabupaten_kota": "Kabupaten Karawang",
            "provinsi": "Jawa Barat",
            "country": "Indonesia",
        },
        "country_code": "ID",
        "country": "Indonesia",
        "admin1": "Jawa Barat",
        "admin2": "Kabupaten Karawang",
        "latitude": -6.3054,
        "longitude": 107.3020,
        "adm4": "32.15.01.1001",
        "timezone": "Asia/Jakarta",
        "representative": True,
    },
}

ALIAS_TO_KEY: dict[str, str] = {
    alias: key
    for key, location in KNOWN_LOCATIONS.items()
    for alias in location["aliases"]
}

GEOCODING_ALIASES: dict[str, str] = {
    "jogja": "Yogyakarta, Indonesia",
    "yogya": "Yogyakarta, Indonesia",
    "diy": "Yogyakarta, Indonesia",
    "jkt": "Jakarta, Indonesia",
    "bdg": "Bandung, Indonesia",
    "sby": "Surabaya, Indonesia",
    "smg": "Semarang, Indonesia",
    "solo": "Surakarta, Indonesia",
    "sby": "Surabaya, Indonesia",
    "mlg": "Malang, Indonesia",
    "dps": "Denpasar, Indonesia",
    "mdn": "Medan, Indonesia",
    "mks": "Makassar, Indonesia",
}

AMBIGUOUS_CANDIDATES: dict[str, list[dict[str, str]]] = {
    "lemahabang": [
        {
            "label": "Lemahabang railway station area, Simpangan, Cikarang Utara, Bekasi",
            "note": "Nearby BMKG representative point: Simpangan (ADM4 32.16.09.2007).",
        },
        {
            "label": "Lemahabang village, Karawang",
            "note": "BMKG administrative forecast area ADM4 32.15.19.2007.",
        },
    ],
    "bekasi": [
        {
            "label": "Kota Bekasi (Bekasijaya / Bekasi Selatan / Bekasi Utara)",
            "note": "Wilayah administrasi Kota Bekasi (contoh: Pekayon Jaya, Bekasi Selatan, Bekasi Utara).",
        },
        {
            "label": "Kabupaten Bekasi (Cikarang Utara / Cikarang Pusat / Cibitung)",
            "note": "Wilayah administrasi Kabupaten Bekasi (contoh: Cikarang Utara, Waluya, Cibitung).",
        },
    ],
}


def strip_admin_prefix(name: str) -> str:
    text = " ".join(str(name or "").split()).strip()
    while True:
        stripped = _ADMIN_PREFIX_RE.sub("", text).strip()
        if not stripped or stripped == text:
            break
        text = stripped
    return text or name


def _normalize_segment(text: str) -> str:
    clean = re.sub(r"[()\[\]]", " ", str(text or ""))
    clean = re.sub(r"\s+", " ", clean).strip(" ,.-/")
    return clean.casefold()


def parse_location_expression(requested: str) -> dict[str, Any]:
    """Parse raw location expression into normalized primary + parent hierarchy segments."""
    raw = " ".join(str(requested or "").strip().split())
    # Split on comma, semicolon, or Indonesian hierarchical separators like " - "
    raw_segments = [s.strip() for s in re.split(r"[,;/]|\s+-\s+", raw) if s.strip()]
    normalized_segments: list[str] = []
    stripped_segments: list[str] = []
    for seg in raw_segments:
        norm = _normalize_segment(seg)
        if norm:
            normalized_segments.append(norm)
            stripped_segments.append(strip_admin_prefix(norm).casefold())
    return {
        "raw": raw,
        "normalized": _normalize_segment(raw),
        "raw_segments": raw_segments,
        "normalized_segments": normalized_segments,
        "stripped_segments": stripped_segments,
        "has_indonesia_hint": bool(_INDONESIA_HINT_RE.search(raw)),
        "has_intl_hint": bool(_INTL_HINT_RE.search(raw)),
    }


def _damerau_levenshtein(a: str, b: str, max_dist: int = 2) -> int:
    if a == b:
        return 0
    if abs(len(a) - len(b)) > max_dist:
        return max_dist + 1
    la, lb = len(a), len(b)
    dp = [[0] * (lb + 1) for _ in range(la + 1)]
    for i in range(la + 1):
        dp[i][0] = i
    for j in range(lb + 1):
        dp[0][j] = j
    for i in range(1, la + 1):
        row_min = max_dist + 1
        for j in range(1, lb + 1):
            cost = 0 if a[i - 1] == b[j - 1] else 1
            val = min(dp[i - 1][j] + 1, dp[i][j - 1] + 1, dp[i - 1][j - 1] + cost)
            if i > 1 and j > 1 and a[i - 1] == b[j - 2] and a[i - 2] == b[j - 1]:
                val = min(val, dp[i - 2][j - 2] + 1)
            dp[i][j] = val
            if val < row_min:
                row_min = val
        if row_min > max_dist:
            return max_dist + 1
    return dp[la][lb]


def _entry_hierarchy_haystack(entry: dict[str, Any]) -> str:
    h = entry.get("hierarchy") if isinstance(entry.get("hierarchy"), dict) else {}
    bits = [
        str(entry.get("name") or ""),
        str(entry.get("display") or ""),
        str(entry.get("admin1") or ""),
        str(entry.get("admin2") or ""),
        str(entry.get("country") or ""),
        *(str(v) for v in h.values() if v),
        *(str(a) for a in (entry.get("aliases") or ())),
    ]
    return " ".join(bits).casefold()


def _qualifiers_consistent(entry: dict[str, Any], parent_segments: list[str]) -> tuple[bool, float]:
    """Check whether parent qualifiers (e.g. 'Bekasi', 'Jawa Barat') match an entry's hierarchy."""
    if not parent_segments:
        return True, 0.0
    haystack = _entry_hierarchy_haystack(entry)
    matched = 0
    for seg in parent_segments:
        clean = strip_admin_prefix(seg).casefold()
        if not clean or clean in {"indonesia", "id"}:
            matched += 1
            continue
        # Reject explicit Kota vs Kabupaten contradiction (e.g., "Cikarang Utara, Kota Bekasi")
        if "kota bekasi" in seg and "kabupaten bekasi" in haystack and "kota bekasi" not in haystack:
            return False, -1.0
        if ("kabupaten bekasi" in seg or "kab bekasi" in seg or "kab. bekasi" in seg) and "kota bekasi" in haystack and "kabupaten bekasi" not in haystack:
            return False, -1.0
        if clean in haystack:
            matched += 1
        elif clean in {"jabar", "west java"} and "jawa barat" in haystack:
            matched += 1
        elif clean in {"jateng", "central java"} and "jawa tengah" in haystack:
            matched += 1
        elif clean in {"jatim", "east java"} and "jawa timur" in haystack:
            matched += 1
        else:
            return False, -1.0
    return True, min(0.05 * matched, 0.12)


def _match_local_registry(
    parsed: dict[str, Any],
    *,
    extra_aliases: dict[str, str] | None = None,
) -> dict[str, Any] | None:
    """Deterministically match local registry with hierarchy consistency and typo rescue."""
    norm = parsed["normalized"]
    segments = parsed["normalized_segments"]
    stripped = parsed["stripped_segments"]

    # 0. Check saved user aliases first (e.g. "rumah", "kantor", "kampus")
    if extra_aliases:
        alias_target = extra_aliases.get(norm) or (extra_aliases.get(stripped[0]) if len(stripped) == 1 else None)
        if alias_target and alias_target.casefold() != norm:
            reparsed = parse_location_expression(alias_target)
            matched = _match_local_registry(reparsed, extra_aliases=None)
            if matched is not None:
                matched["resolution_source"] = "user_saved_alias"
                matched["resolution_explanation"] = (
                    f"Resolved saved alias '{parsed['raw']}' to {matched['display']}."
                )
                return matched

    # 1. Exact full-string alias match
    exact_key = ALIAS_TO_KEY.get(norm)
    if not exact_key and len(stripped) == 1:
        exact_key = ALIAS_TO_KEY.get(stripped[0])
    if exact_key:
        entry = dict(KNOWN_LOCATIONS[exact_key])
        return {
            **entry,
            "registry_key": exact_key,
            "confidence": 0.96,
            "precision": entry.get("precision_override") or "representative_area",
            "broader_fallback": False,
            "resolution_source": "local_admin_registry",
            "resolution_explanation": f"Matched canonical registry entry '{entry['display']}'.",
            "verified_at": _REGISTRY_VERIFIED_AT,
        }

    # 2. Hierarchical multi-segment match: e.g. "Cikarang Utara, Bekasi" or "Pekayon Jaya, Bekasi Selatan, Kota Bekasi"
    if len(segments) >= 2:
        primary_candidates = (segments[0], stripped[0])
        parent_quals = segments[1:]
        for cand in primary_candidates:
            k = ALIAS_TO_KEY.get(cand)
            if k:
                entry = dict(KNOWN_LOCATIONS[k])
                ok, bonus = _qualifiers_consistent(entry, parent_quals)
                if ok:
                    return {
                        **entry,
                        "registry_key": k,
                        "confidence": round(min(0.99, 0.92 + bonus), 2),
                        "precision": entry.get("precision_override") or "representative_area",
                        "broader_fallback": False,
                        "resolution_source": "local_admin_registry_hierarchy",
                        "resolution_explanation": (
                            f"Matched '{parsed['raw_segments'][0]}' within '{', '.join(parsed['raw_segments'][1:])}' "
                            f"to verified point {entry['display']}."
                        ),
                        "verified_at": _REGISTRY_VERIFIED_AT,
                    }

        # Combined two-segment alias (e.g. "Lemahabang, Cikarang Utara")
        joined_first_two = f"{stripped[0]} {stripped[1]}"
        k2 = ALIAS_TO_KEY.get(joined_first_two)
        if k2:
            entry = dict(KNOWN_LOCATIONS[k2])
            ok, bonus = _qualifiers_consistent(entry, segments[2:])
            if ok:
                return {
                    **entry,
                    "registry_key": k2,
                    "confidence": round(min(0.98, 0.91 + bonus), 2),
                    "precision": entry.get("precision_override") or "representative_area",
                    "broader_fallback": False,
                    "resolution_source": "local_admin_registry_hierarchy",
                    "resolution_explanation": f"Matched combined area '{parsed['raw']}' to {entry['display']}.",
                    "verified_at": _REGISTRY_VERIFIED_AT,
                }

    # 2b. Space-separated compound Indonesian location without commas:
    # e.g. "Pekayon Jaya Bekasi", "Cikarang Utara Bekasi", "Waluya Cikarang Utara"
    if len(segments) == 1 and " " in stripped[0]:
        candidate_text = stripped[0]
        for alias in sorted(ALIAS_TO_KEY.keys(), key=len, reverse=True):
            if len(alias) < 5:
                continue
            if candidate_text.startswith(alias + " "):
                remainder = candidate_text[len(alias) + 1 :].strip()
                k = ALIAS_TO_KEY[alias]
                entry = dict(KNOWN_LOCATIONS[k])
                ok, bonus = _qualifiers_consistent(entry, [remainder])
                if ok:
                    return {
                        **entry,
                        "registry_key": k,
                        "confidence": round(min(0.98, 0.91 + bonus), 2),
                        "precision": entry.get("precision_override") or "representative_area",
                        "broader_fallback": False,
                        "resolution_source": "local_admin_registry_compound",
                        "resolution_explanation": (
                            f"Matched compound area '{parsed['raw']}' to verified point {entry['display']}."
                        ),
                        "verified_at": _REGISTRY_VERIFIED_AT,
                    }

    # 3. Deterministic typo rescue on primary segment (only for >= 6 chars, edit distance <= 2, unique best)
    primary = stripped[0] if stripped else norm
    if len(primary) >= 6 and primary not in AMBIGUOUS_CANDIDATES:
        scored_fuzzy: list[tuple[int, str, str]] = []
        for alias, key in ALIAS_TO_KEY.items():
            if len(alias) < 6:
                continue
            dist = _damerau_levenshtein(primary, alias, max_dist=2)
            max_allowed = 1 if len(primary) <= 7 else 2
            if dist <= max_allowed:
                entry = KNOWN_LOCATIONS[key]
                ok, _ = _qualifiers_consistent(entry, segments[1:])
                if ok:
                    scored_fuzzy.append((dist, key, alias))
        if scored_fuzzy:
            scored_fuzzy.sort(key=lambda item: item[0])
            best_dist, best_key, best_alias = scored_fuzzy[0]
            competing_keys = {k for d, k, _ in scored_fuzzy if d == best_dist}
            if len(competing_keys) == 1:
                entry = dict(KNOWN_LOCATIONS[best_key])
                return {
                    **entry,
                    "registry_key": best_key,
                    "confidence": 0.86 if best_dist == 1 else 0.78,
                    "precision": entry.get("precision_override") or "representative_area",
                    "broader_fallback": False,
                    "resolution_source": "local_admin_registry_fuzzy",
                    "resolution_explanation": (
                        f"Matched spelling variant '{parsed['raw']}' to '{best_alias}' ({entry['display']})."
                    ),
                    "verified_at": _REGISTRY_VERIFIED_AT,
                }

    return None


def _match_broader_parent_fallback(parsed: dict[str, Any]) -> dict[str, Any] | None:
    """When an exact subdistrict/village cannot be found, offer a clearly labeled parent area fallback."""
    segments = parsed["normalized_segments"]
    stripped = parsed["stripped_segments"]
    if len(segments) < 2:
        return None
    for idx in range(1, len(segments)):
        for cand in (segments[idx], stripped[idx]):
            key = ALIAS_TO_KEY.get(cand)
            if key:
                entry = dict(KNOWN_LOCATIONS[key])
                parent_raw = parsed["raw_segments"][idx]
                return {
                    **entry,
                    "registry_key": key,
                    "confidence": 0.62,
                    "precision": "broader_area_fallback",
                    "broader_fallback": True,
                    "broader_area_label": entry["display"],
                    "resolution_source": "broader_admin_fallback",
                    "resolution_explanation": (
                        f"Exact sub-area '{parsed['raw_segments'][0]}' could not be verified directly; "
                        f"using broader parent administrative area '{parent_raw}' ({entry['display']}) as approximation."
                    ),
                    "verified_at": _REGISTRY_VERIFIED_AT,
                }
    return None


def _as_number(value: Any) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        n = float(value)
    except (TypeError, ValueError):
        return None
    if n != n or n in (float("inf"), float("-inf")):
        return None
    return n


async def resolve_location_structured(
    requested: str,
    web_intel: Any,
    *,
    extra_aliases: dict[str, str] | None = None,
    allow_broader_fallback: bool = True,
) -> dict[str, Any]:
    """Full 9-step deterministic location resolution pipeline."""
    raw = " ".join(str(requested or "").strip().split())
    parsed = parse_location_expression(raw)
    normalized = parsed["normalized"]

    if not normalized:
        return {
            "status": "unavailable",
            "failure_stage": "location_extraction",
            "error_code": "empty_location",
            "error": "Location is required.",
        }

    if normalized in {"here", "di sini", "sini", "current location", "my location", "lokasi saya"}:
        return {
            "status": "unavailable",
            "failure_stage": "location_resolution",
            "error_code": "device_location_unavailable",
            "error": "A device location is not available; specify a place instead.",
        }

    # Direct coordinates ("-6.2611, 107.1903")
    coord_m = _COORD_ONLY_RE.match(raw)
    if coord_m:
        lat = float(coord_m.group("lat"))
        lon = float(coord_m.group("lon"))
        if -85.0 <= lat <= 85.0 and -180.0 <= lon <= 180.0:
            in_id = -11.5 <= lat <= 6.5 and 94.5 <= lon <= 141.5
            return {
                "status": "resolved",
                "name": f"{lat:.4f}, {lon:.4f}",
                "display": f"Coordinates ({lat:.4f}°, {lon:.4f}°)",
                "latitude": round(lat, 5),
                "longitude": round(lon, 5),
                "country_code": "ID" if in_id else None,
                "country": "Indonesia" if in_id else None,
                "timezone": "Asia/Jakarta" if in_id else None,
                "precision": "coordinates",
                "representative": False,
                "broader_fallback": False,
                "confidence": 1.0,
                "resolution_source": "direct_coordinates",
                "resolution_explanation": "Resolved directly from user-provided coordinates.",
                "verified_at": datetime.now(WIB).isoformat(timespec="seconds"),
            }

    if len(raw) > 96 or _PRECISE_LOCATION_MARKERS.search(raw):
        return {
            "status": "unavailable",
            "failure_stage": "location_resolution",
            "error_code": "precise_address_blocked",
            "error": "Please provide a neighborhood or city; precise addresses are not sent to weather providers.",
        }

    # Apply saved user aliases before both local registry AND external geocoding
    # so aliases pointing to any city (e.g. "studio lama" -> "Kota Bandung") resolve cleanly.
    applied_user_alias: str | None = None
    if extra_aliases:
        alias_target = extra_aliases.get(normalized) or (
            extra_aliases.get(parsed["stripped_segments"][0]) if len(parsed["stripped_segments"]) == 1 else None
        )
        if alias_target and alias_target.casefold() != normalized:
            applied_user_alias = raw
            raw = " ".join(str(alias_target).strip().split())
            parsed = parse_location_expression(raw)
            normalized = parsed["normalized"]

    # Explicit standalone ambiguity check ("lemahabang", bare "bekasi")
    if normalized in AMBIGUOUS_CANDIDATES:
        return {
            "status": "ambiguous",
            "failure_stage": "location_resolution",
            "error_code": "ambiguous_location",
            "candidates": AMBIGUOUS_CANDIDATES[normalized],
            "message": f"Specify which {raw} you mean before I check weather.",
        }

    # Step 4: Deterministic local administrative registry + saved user aliases
    local_match = _match_local_registry(parsed, extra_aliases=None)
    if local_match and applied_user_alias:
        local_match["resolution_source"] = "user_saved_alias"
        local_match["resolution_explanation"] = (
            f"Resolved saved alias '{applied_user_alias}' to {local_match['display']}."
        )
    point: dict[str, Any] = dict(local_match) if local_match else {
        "name": strip_admin_prefix(parsed["raw_segments"][0] if parsed["raw_segments"] else raw),
        "representative": False,
        "broader_fallback": False,
    }

    # If local match already has verified coordinates, return immediately (zero external geocoding latency!)
    if local_match and point.get("latitude") is not None and point.get("longitude") is not None:
        point["status"] = "resolved"
        if not point.get("display"):
            point["display"] = point["name"]
        return point

    # Step 5: External geocoder resolution (Open-Meteo Geocoding primary)
    query_name = str(
        point.get("geocode_name")
        if local_match and point.get("geocode_name")
        else GEOCODING_ALIASES.get(normalized, raw)
    )
    stripped_query = strip_admin_prefix(query_name)
    has_id_hint = bool(local_match or parsed["has_indonesia_hint"] or _INDONESIA_HINT_RE.search(query_name))
    has_intl_hint = bool(parsed["has_intl_hint"] or _INTL_HINT_RE.search(query_name))

    geocode_params: dict[str, Any] = {"name": stripped_query, "count": 10, "language": "en"}
    if has_id_hint and not has_intl_hint:
        geocode_params["countryCode"] = "ID"
        geocode_params["language"] = "id"

    url = f"{OPEN_METEO_GEOCODING}?{urllib.parse.urlencode(geocode_params)}"
    fetched = await web_intel.fetch_structured(
        url,
        response_format="json",
        ttl_seconds=86400,
        stale_max_age_seconds=7 * 86400,
    )
    results = ((fetched.get("data") or {}).get("results") or []) if fetched.get("ok") else []

    qualifier_tokens: list[str] = []
    if not results and "," in stripped_query:
        parts = [p.strip() for p in stripped_query.split(",") if p.strip()]
        qualifier_tokens = [strip_admin_prefix(p).casefold() for p in parts[1:] if p.strip()]
        retry_params = {**geocode_params, "name": strip_admin_prefix(parts[0])}
        retry_url = f"{OPEN_METEO_GEOCODING}?{urllib.parse.urlencode(retry_params)}"
        fetched = await web_intel.fetch_structured(
            retry_url,
            response_format="json",
            ttl_seconds=86400,
            stale_max_age_seconds=7 * 86400,
        )
        results = ((fetched.get("data") or {}).get("results") or []) if fetched.get("ok") else []

    candidates = [
        r for r in results
        if not geocode_params.get("countryCode") or str(r.get("country_code") or "").upper() == "ID"
    ]
    if qualifier_tokens and candidates:
        filtered = [
            c for c in candidates
            if all(
                tok in " ".join(str(c.get(f) or "") for f in ("admin1", "admin2", "admin3", "admin4", "country", "country_code")).casefold()
                for tok in qualifier_tokens
                if tok not in {"indonesia", "id"}
            )
        ]
        if filtered:
            candidates = filtered

    exact_names = {
        str(point.get("name") or raw).casefold(),
        strip_admin_prefix(str(point.get("name") or raw)).casefold(),
        query_name.split(",", 1)[0].strip().casefold(),
        strip_admin_prefix(query_name.split(",", 1)[0].strip()).casefold(),
    }
    exact = [
        c for c in candidates
        if str(c.get("name") or "").casefold() in exact_names
        or strip_admin_prefix(str(c.get("name") or "")).casefold() in exact_names
    ]

    selected = None
    if len(exact) == 1:
        selected = exact[0]
    elif len(exact) > 1:
        admins = {
            (
                str(item.get("country_code") or "").casefold(),
                str(item.get("admin1") or "").casefold(),
                str(item.get("admin2") or "").casefold(),
                str(item.get("admin3") or "").casefold(),
            )
            for item in exact
        }
        coordinates = {
            (_as_number(item.get("latitude")), _as_number(item.get("longitude")))
            for item in exact
            if item.get("latitude") is not None and item.get("longitude") is not None
        }
        distinct_points = len(coordinates) > 1 or len(coordinates) != len(exact)
        if len(admins) > 1 or distinct_points:
            ranked = sorted(
                exact,
                key=lambda item: (
                    int(_as_number(item.get("population")) or 0),
                    1 if str(item.get("feature_code") or "") in {"PPLC", "PPLA"} else 0,
                ),
                reverse=True,
            )
            top, runner_up = ranked[0], ranked[1]
            top_pop = int(_as_number(top.get("population")) or 0)
            second_pop = int(_as_number(runner_up.get("population")) or 0)
            top_fc = str(top.get("feature_code") or "")
            clearly_dominant = (
                top_pop >= 100_000
                and (
                    (top_fc in {"PPLC", "PPLA"} and top_pop >= 5 * max(second_pop, 1))
                    or top_pop >= 10 * max(second_pop, 1)
                )
            )
            if clearly_dominant:
                selected = top
            else:
                return {
                    "status": "ambiguous",
                    "failure_stage": "location_resolution",
                    "error_code": "ambiguous_geocoder_candidates",
                    "candidates": [
                        {
                            "label": ", ".join(
                                str(v) for v in (item.get("name"), item.get("admin2"), item.get("admin1"), item.get("country")) if v
                            ),
                            **(
                                {"note": "More than one exact-name geocoder point matched; specify a district, state, or country."}
                                if distinct_points
                                else {}
                            ),
                        }
                        for item in exact[:5]
                    ],
                }
        else:
            selected = exact[0]

    if not exact and candidates:
        return {
            "status": "ambiguous",
            "failure_stage": "location_resolution",
            "error_code": "non_exact_geocoder_candidates",
            "candidates": [
                {
                    "label": ", ".join(
                        str(v) for v in (item.get("name"), item.get("admin2"), item.get("admin1"), item.get("country")) if v
                    ),
                    "note": "Closest geocoder candidate; exact place-name match required before checking weather.",
                }
                for item in candidates[:5]
            ],
        }

    if selected:
        point.update(
            {
                "status": "resolved",
                "name": str(selected.get("name") or point["name"]),
                "display": point.get("display") if local_match else ", ".join(
                    str(v) for v in (selected.get("name"), selected.get("admin2"), selected.get("admin1"), selected.get("country")) if v
                ),
                "latitude": _as_number(selected.get("latitude")),
                "longitude": _as_number(selected.get("longitude")),
                "country_code": selected.get("country_code") or point.get("country_code"),
                "country": selected.get("country") or point.get("country"),
                "admin1": selected.get("admin1") or point.get("admin1"),
                "admin2": selected.get("admin2") or point.get("admin2"),
                "timezone": selected.get("timezone") or point.get("timezone"),
                "representative": bool(local_match),
                "precision": point.get("precision") or ("representative_area" if local_match else "geocoded"),
                "confidence": point.get("confidence") or 0.90,
                "resolution_source": point.get("resolution_source") or "open_meteo_geocoding",
                "resolution_explanation": point.get("resolution_explanation")
                or f"Resolved via Open-Meteo Geocoding to {selected.get('name')}.",
                "verified_at": datetime.now(WIB).isoformat(timespec="seconds"),
            }
        )
        return point

    # Step 6: Secondary Geocoder Fallback (OpenStreetMap Nominatim) ONLY when Open-Meteo returned 0 candidates
    if not local_match and not candidates:
        nom_params: dict[str, Any] = {
            "q": raw if not has_id_hint or "indonesia" in normalized else f"{raw}, Indonesia",
            "format": "jsonv2",
            "addressdetails": 1,
            "limit": 5,
        }
        if has_id_hint and not has_intl_hint:
            nom_params["countrycodes"] = "id"
        nom_url = f"{NOMINATIM_SEARCH}?{urllib.parse.urlencode(nom_params)}"
        nom_fetched = await web_intel.fetch_structured(
            nom_url,
            response_format="json",
            ttl_seconds=7 * 86400,
            stale_max_age_seconds=30 * 86400,
        )
        nom_rows = nom_fetched.get("data") if nom_fetched.get("ok") and isinstance(nom_fetched.get("data"), list) else []
        if nom_rows:
            best_nom = _select_best_nominatim(nom_rows, parsed)
            if best_nom is not None:
                return best_nom

    # Step 7: Geographically justified, explicitly labeled broader parent-area fallback
    if allow_broader_fallback and not local_match:
        broader = _match_broader_parent_fallback(parsed)
        if broader is not None and broader.get("latitude") is not None and broader.get("longitude") is not None:
            broader["status"] = "resolved"
            return broader

    if local_match:
        point["status"] = "resolved"
        if not point.get("display"):
            point["display"] = point["name"]
        return point

    scope_label = "Indonesian " if geocode_params.get("countryCode") == "ID" else ""
    return {
        "status": "unavailable",
        "failure_stage": "location_resolution",
        "error_code": "location_not_found",
        "error": f"No {scope_label}location matched {raw!r}.",
    }


def _select_best_nominatim(rows: list[Any], parsed: dict[str, Any]) -> dict[str, Any] | None:
    """Rank Nominatim candidates by administrative & geographic consistency."""
    primary = parsed["stripped_segments"][0] if parsed["stripped_segments"] else parsed["normalized"]
    parents = parsed["stripped_segments"][1:]
    scored: list[tuple[float, dict[str, Any]]] = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        lat = _as_number(row.get("lat"))
        lon = _as_number(row.get("lon"))
        if lat is None or lon is None:
            continue
        display = str(row.get("display_name") or "").strip()
        name = str(row.get("name") or display.split(",", 1)[0]).strip()
        addr = row.get("address") if isinstance(row.get("address"), dict) else {}
        haystack = (display + " " + " ".join(str(v) for v in addr.values())).casefold()
        score = 0.0
        name_low = strip_admin_prefix(name).casefold()
        if name_low == primary:
            score += 3.0
        elif primary in name_low or primary in haystack:
            score += 1.8
        else:
            continue
        parent_mismatch = False
        for p in parents:
            if p in {"indonesia", "id"}:
                continue
            if p in haystack:
                score += 1.2
            else:
                parent_mismatch = True
        if parent_mismatch:
            continue
        if str(row.get("class") or "") in {"boundary", "place"}:
            score += 0.6
        scored.append((score, row))

    if not scored:
        return None
    scored.sort(key=lambda x: x[0], reverse=True)
    top_score, top = scored[0]
    addr = top.get("address") if isinstance(top.get("address"), dict) else {}
    cc = str(addr.get("country_code") or "").upper() or None
    admin1 = addr.get("state") or addr.get("region")
    admin2 = addr.get("county") or addr.get("city") or addr.get("municipality")
    district = addr.get("city_district") or addr.get("suburb") or addr.get("town") or addr.get("village")
    short_parts = [p for p in (top.get("name") or district, admin2, admin1, addr.get("country")) if p]
    display_clean = ", ".join(dict.fromkeys(str(p) for p in short_parts)) or str(top.get("display_name") or parsed["raw"])
    return {
        "status": "resolved",
        "name": str(top.get("name") or parsed["raw_segments"][0]),
        "display": display_clean,
        "latitude": round(float(top["lat"]), 5),
        "longitude": round(float(top["lon"]), 5),
        "country_code": cc,
        "country": addr.get("country"),
        "admin1": admin1,
        "admin2": admin2,
        "hierarchy": {
            "kelurahan": addr.get("village") or addr.get("suburb"),
            "kecamatan": addr.get("city_district") or addr.get("town"),
            "kabupaten_kota": admin2,
            "provinsi": admin1,
            "country": addr.get("country"),
        },
        "timezone": "Asia/Jakarta" if cc == "ID" else None,
        "representative": False,
        "precision": "geocoded",
        "broader_fallback": False,
        "confidence": round(min(0.92, 0.72 + 0.05 * top_score), 2),
        "resolution_source": "nominatim_osm",
        "resolution_explanation": f"Resolved via OpenStreetMap Nominatim to {display_clean}.",
        "verified_at": datetime.now(WIB).isoformat(timespec="seconds"),
    }
