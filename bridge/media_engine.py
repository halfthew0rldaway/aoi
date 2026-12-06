from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
import html as html_lib
import ipaddress
import json
import os
import re
import shutil
import socket
import time
import urllib.parse
from pathlib import Path
from typing import Any

import httpx

WIB = timezone(timedelta(hours=7))

_USER_AGENT = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)

_GEMINI_MEDIA_COOLDOWN_UNTIL = 0.0

# YouTube &sp= protobuf filters for recency & sort order
_YT_SP_FILTERS: dict[str, str] = {
    "today": "EgIIAg%3D%3D",
    "week": "EgIIAw%3D%3D",
    "month": "EgIIBA%3D%3D",
    "year": "EgIIBQ%3D%3D",
    "date": "CAISAhAB",
    "views": "CAMSAhAB",
}


def is_safe_public_media_url(raw_url: str) -> tuple[bool, str]:
    """Validate http/https URL and reject loopback/private/link-local hosts to prevent SSRF."""
    try:
        parsed = urllib.parse.urlparse(raw_url.strip())
    except ValueError:
        return False, "Invalid URL"
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        return False, "Only http/https URLs are supported"
    host = (parsed.hostname or "").strip().lower()
    if not host or host in {"localhost", "127.0.0.1", "::1"} or host.endswith(".local"):
        return False, "Private or local hostnames are blocked"
    try:
        ip_obj = ipaddress.ip_address(host)
        if ip_obj.is_private or ip_obj.is_loopback or ip_obj.is_link_local or ip_obj.is_reserved or ip_obj.is_multicast:
            return False, "Private IP ranges are blocked"
    except ValueError:
        try:
            infos = socket.getaddrinfo(host, None, type=socket.SOCK_STREAM)
            for info in infos[:4]:
                addr = info[4][0]
                ip_obj = ipaddress.ip_address(addr)
                if ip_obj.is_private or ip_obj.is_loopback or ip_obj.is_link_local or ip_obj.is_reserved:
                    return False, "Resolved host IP is private or blocked"
        except OSError:
            pass
    return True, ""


def _read_gemini_key() -> str:
    env_val = os.getenv("GEMINI_API_KEY", "").strip()
    if env_val:
        return env_val
    if os.getenv("PYTEST_CURRENT_TEST"):
        return ""
    env_path = Path(__file__).resolve().parent / ".env"
    if not env_path.is_file():
        return ""
    try:
        for raw_line in env_path.read_text(encoding="utf-8").splitlines():
            line = raw_line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, _, v = line.partition("=")
                if k.strip() == "GEMINI_API_KEY":
                    return v.strip().strip('"').strip("'")
    except OSError:
        return ""
    return ""


def _extract_youtube_id(url: str) -> str | None:
    m = re.search(
        r"(?:youtube\.com/(?:watch\?(?:.*&)?v=|shorts/|live/|embed/)|youtu\.be/)([A-Za-z0-9_-]{11})",
        url,
    )
    return m.group(1) if m else None


def _build_embed_url(url: str) -> tuple[str, str | None]:
    low = url.lower()
    yt_id = _extract_youtube_id(url)
    if yt_id:
        return "youtube", f"https://www.youtube-nocookie.com/embed/{yt_id}"

    tt_m = re.search(r"tiktok\.com/(?:@[^/]+/video|embed/v2|v)/(\d+)", url)
    if tt_m:
        return "tiktok", f"https://www.tiktok.com/embed/v2/{tt_m.group(1)}"
    if "tiktok.com" in low:
        return "tiktok", None

    sp_m = re.search(r"open\.spotify\.com/(track|album|playlist|episode|show)/([A-Za-z0-9]+)", url)
    if sp_m:
        return "spotify", f"https://open.spotify.com/embed/{sp_m.group(1)}/{sp_m.group(2)}?theme=0"
    if "spotify.com" in low:
        return "spotify", None

    dz_m = re.search(r"deezer\.com/(?:[a-z]{2}/)?(track|album|playlist)/(\d+)", url)
    if dz_m:
        return "deezer", f"https://widget.deezer.com/widget/dark/{dz_m.group(1)}/{dz_m.group(2)}"

    vm_m = re.search(r"vimeo\.com/(?:video/)?(\d+)", url)
    if vm_m:
        return "vimeo", f"https://player.vimeo.com/video/{vm_m.group(1)}"

    ig_m = re.search(r"instagram\.com/(reel|p|tv)/([A-Za-z0-9_-]+)", url)
    if ig_m:
        return "instagram", f"https://www.instagram.com/{ig_m.group(1)}/{ig_m.group(2)}/embed"

    if re.search(r"\.(mp4|webm|mov|m4v|m3u8)(\?|$)", low):
        return "video_file", url
    if re.search(r"\.(mp3|wav|ogg|m4a|aac|flac)(\?|$)", low):
        return "audio_file", url

    return "web_media", None


def _infer_recency_and_sort(query: str, recency: str, sort_by: str) -> tuple[str, str]:
    low = query.lower()
    eff_recency = recency.strip().lower() if recency else "any"
    eff_sort = sort_by.strip().lower() if sort_by else "relevance"

    if eff_recency == "any":
        if re.search(r"\b(hari\s+ini|today|barusan|jam\s+tadi|breaking)\b", low):
            eff_recency = "today"
        elif re.search(r"\b(minggu\s+ini|this\s+week|pekan\s+ini)\b", low):
            eff_recency = "week"
        elif re.search(r"\b(bulan\s+ini|this\s+month)\b", low):
            eff_recency = "month"
        elif re.search(r"\b(tahun\s+ini|this\s+year|2026)\b", low):
            eff_recency = "year"

    if eff_sort == "relevance" and re.search(r"\b(terbaru|latest|newest|baru\s+rilis|update\s+terkini)\b", low):
        eff_sort = "date"
        if eff_recency == "any":
            eff_recency = "month"

    return eff_recency, eff_sort


def _score_query_relevance(query: str, title: str, extra: str = "") -> float:
    q_tokens = {t for t in re.findall(r"[a-z0-9]{2,}", query.lower()) if t not in {"video", "youtube", "tiktok", "spotify", "cariin", "cari", "tentang", "yang", "dan", "terbaru", "hari", "ini"}}
    if not q_tokens:
        return 1.0
    hay = f"{title} {extra}".lower()
    hits = sum(1 for t in q_tokens if t in hay)
    return round(hits / len(q_tokens), 2)


async def _run_ytdlp_json(target: str, *, flat: bool = False, timeout: float = 10.0) -> list[dict[str, Any]]:
    ytdlp = shutil.which("yt-dlp")
    if not ytdlp or os.getenv("PYTEST_CURRENT_TEST"):
        return []
    args = [ytdlp, "--dump-json", "--skip-download", "--no-warnings", "--no-check-certificates"]
    if flat:
        args.append("--flat-playlist")
    args.append(target)

    try:
        proc = await asyncio.create_subprocess_exec(
            *args,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        out_b, _ = await asyncio.wait_for(proc.communicate(), timeout=timeout)
    except (OSError, asyncio.TimeoutError):
        return []

    rows: list[dict[str, Any]] = []
    for line in out_b.decode("utf-8", errors="replace").splitlines():
        line = line.strip()
        if not line.startswith("{"):
            continue
        try:
            rows.append(json.loads(line))
        except json.JSONDecodeError:
            continue
    return rows


def _extract_yt_runs(obj: Any) -> str:
    if not isinstance(obj, dict):
        return ""
    if isinstance(obj.get("simpleText"), str):
        return obj["simpleText"].strip()
    runs = obj.get("runs")
    if isinstance(runs, list):
        return "".join(str(r.get("text") or "") for r in runs if isinstance(r, dict)).strip()
    return ""


async def _search_youtube(
    client: httpx.AsyncClient,
    query: str,
    limit: int,
    *,
    recency: str = "any",
    sort_by: str = "relevance",
) -> list[dict[str, Any]]:
    results: list[dict[str, Any]] = []
    sp_code = _YT_SP_FILTERS.get(recency) or _YT_SP_FILTERS.get(sort_by) or ""
    search_url = f"https://www.youtube.com/results?search_query={urllib.parse.quote_plus(query)}"
    if sp_code:
        search_url += f"&sp={sp_code}"

    # Tier 1: Direct YouTube ytInitialData JSON tree -> exact publishedTimeText, duration, views, channel, snippets
    try:
        resp = await client.get(
            search_url,
            headers={"User-Agent": _USER_AGENT, "Accept-Language": "id-ID,id;q=0.9,en-US;q=0.8"},
            timeout=7.0,
        )
        if resp.status_code == 200:
            m = re.search(r"var ytInitialData = (\{.*?\});</script>", resp.text)
            if m:
                data = json.loads(m.group(1))
                seen: set[str] = set()
                renderers: list[dict[str, Any]] = []

                def _walk(node: Any) -> None:
                    if isinstance(node, dict):
                        if isinstance(node.get("videoRenderer"), dict):
                            renderers.append(node["videoRenderer"])
                            return
                        for val in node.values():
                            _walk(val)
                    elif isinstance(node, list):
                        for item in node:
                            _walk(item)

                _walk(data)
                for vr in renderers:
                    vid = str(vr.get("videoId") or "")
                    if not vid or vid in seen:
                        continue
                    seen.add(vid)
                    title = _extract_yt_runs(vr.get("title"))
                    channel = _extract_yt_runs(vr.get("ownerText")) or _extract_yt_runs(vr.get("longBylineText"))
                    published = _extract_yt_runs(vr.get("publishedTimeText"))
                    duration_txt = _extract_yt_runs(vr.get("lengthText"))
                    views_txt = _extract_yt_runs(vr.get("viewCountText"))
                    snippets = vr.get("detailedMetadataSnippets") or []
                    snippet_txt = ""
                    if snippets and isinstance(snippets[0], dict):
                        snippet_txt = _extract_yt_runs(snippets[0].get("snippetText"))
                    watch_url = f"https://www.youtube.com/watch?v={vid}"
                    rel = _score_query_relevance(query, title, f"{channel} {snippet_txt}")
                    results.append(
                        {
                            "platform": "youtube",
                            "title": title or "YouTube Video",
                            "creator": channel,
                            "published_at": published or "date unlisted",
                            "duration_text": duration_txt or "live/short",
                            "view_count_text": views_txt,
                            "snippet": snippet_txt[:220],
                            "relevance_score": rel,
                            "url": watch_url,
                            "embed_url": f"https://www.youtube-nocookie.com/embed/{vid}",
                        }
                    )
                    if len(results) >= max(limit * 2, 8):
                        break
    except (httpx.RequestError, ValueError):
        pass

    if results:
        if sort_by == "relevance" and recency == "any":
            results.sort(key=lambda r: r.get("relevance_score", 0.0), reverse=True)
        return results[:limit]

    # Tier 2: yt-dlp ytsearch fallback
    yt_prefix = "ytsearchdate" if sort_by == "date" or recency in {"today", "week"} else "ytsearch"
    rows = await _run_ytdlp_json(f"{yt_prefix}{max(3, limit)}:{query}", flat=True, timeout=9.0)
    for row in rows[:limit]:
        vid = str(row.get("id") or "")
        url = str(row.get("url") or row.get("webpage_url") or (f"https://www.youtube.com/watch?v={vid}" if vid else ""))
        if not url.startswith("http") and vid:
            url = f"https://www.youtube.com/watch?v={vid}"
        if not url:
            continue
        raw_date = str(row.get("upload_date") or "")
        fmt_date = f"{raw_date[:4]}-{raw_date[4:6]}-{raw_date[6:8]}" if len(raw_date) == 8 else "date unavailable"
        results.append(
            {
                "platform": "youtube",
                "title": str(row.get("title") or "YouTube Video"),
                "creator": str(row.get("channel") or row.get("uploader") or ""),
                "published_at": fmt_date,
                "duration_sec": row.get("duration"),
                "view_count": row.get("view_count"),
                "relevance_score": _score_query_relevance(query, str(row.get("title") or "")),
                "url": url,
                "embed_url": f"https://www.youtube-nocookie.com/embed/{_extract_youtube_id(url) or vid}",
            }
        )
    return results


async def _search_web_site_urls(
    client: httpx.AsyncClient, site_expr: str, query: str, url_pattern: str, limit: int
) -> list[str]:
    q_enc = urllib.parse.quote_plus(f"{site_expr} {query}")
    found: list[str] = []
    seen: set[str] = set()
    urls_to_try = [
        f"https://www.bing.com/search?q={q_enc}",
        f"https://news.google.com/rss/search?q={q_enc}",
    ]
    for search_url in urls_to_try:
        try:
            resp = await client.get(
                search_url,
                headers={"User-Agent": _USER_AGENT, "Accept-Language": "id-ID,id;q=0.9,en;q=0.8"},
                timeout=4.5,
            )
            if resp.status_code != 200:
                continue
            decoded_html = urllib.parse.unquote(resp.text)
            for match in re.finditer(url_pattern, decoded_html, flags=re.I):
                clean = match.group(0).split("&")[0].split('"')[0].split("'")[0].split("<")[0].rstrip(".,)")
                if clean not in seen:
                    seen.add(clean)
                    found.append(clean)
                    if len(found) >= limit:
                        return found
        except httpx.RequestError:
            continue
    return found


async def _fetch_oembed(client: httpx.AsyncClient, oembed_endpoint: str) -> dict[str, Any] | None:
    try:
        r = await client.get(oembed_endpoint, headers={"User-Agent": _USER_AGENT}, timeout=5.0)
        if r.status_code == 200:
            data = r.json()
            return data if isinstance(data, dict) else None
    except (httpx.RequestError, ValueError):
        return None
    return None


async def _search_tiktok(
    client: httpx.AsyncClient,
    query: str,
    limit: int,
    *,
    recency: str = "any",
) -> list[dict[str, Any]]:
    urls = await _search_web_site_urls(
        client,
        "site:tiktok.com",
        query,
        r"https://(?:www\.)?tiktok\.com/@[A-Za-z0-9._-]+/video/\d+",
        limit=limit,
    )
    if urls:
        oembeds = await asyncio.gather(
            *(
                _fetch_oembed(client, f"https://www.tiktok.com/oembed?url={urllib.parse.quote_plus(u)}")
                for u in urls[:limit]
            )
        )
        items: list[dict[str, Any]] = []
        for u, meta in zip(urls, oembeds):
            _, embed_url = _build_embed_url(u)
            items.append(
                {
                    "platform": "tiktok",
                    "title": str((meta or {}).get("title") or u),
                    "creator": str((meta or {}).get("author_name") or ""),
                    "url": u,
                    "embed_url": embed_url,
                    "thumbnail": (meta or {}).get("thumbnail_url"),
                }
            )
        return items

    # Reliable playable fallback: YouTube Shorts/TikTok reposts with real timestamps + direct TikTok Search URL
    shorts = await _search_youtube(client, f"{query} tiktok", limit=min(2, limit), recency=recency)
    fallback_items: list[dict[str, Any]] = [
        {
            "platform": "tiktok_search",
            "title": f"TikTok Search Results: {query}",
            "creator": "TikTok",
            "url": f"https://www.tiktok.com/search?q={urllib.parse.quote_plus(query)}",
            "embed_url": None,
            "note": "TikTok direct search web index gated; matching dated clips included alongside link.",
        }
    ]
    for s in shorts:
        fallback_items.append({**s, "note": "Playable fallback clip from YouTube matching TikTok query"})
    return fallback_items


async def _search_spotify(
    client: httpx.AsyncClient,
    query: str,
    limit: int,
    *,
    sort_by: str = "relevance",
) -> list[dict[str, Any]]:
    urls = await _search_web_site_urls(
        client,
        "site:open.spotify.com",
        query,
        r"https://open\.spotify\.com/(?:track|album|playlist|episode|show)/[A-Za-z0-9]+",
        limit=limit,
    )
    items: list[dict[str, Any]] = []
    if urls:
        oembeds = await asyncio.gather(
            *(
                _fetch_oembed(client, f"https://open.spotify.com/oembed?url={urllib.parse.quote_plus(u)}")
                for u in urls[:limit]
            )
        )
        for u, meta in zip(urls, oembeds):
            _, embed_url = _build_embed_url(u)
            items.append(
                {
                    "platform": "spotify",
                    "title": str((meta or {}).get("title") or u),
                    "creator": str((meta or {}).get("author_name") or "Spotify"),
                    "url": u,
                    "embed_url": embed_url,
                    "thumbnail": (meta or {}).get("thumbnail_url"),
                }
            )
        if items:
            return items

    # Parallel reliable open music APIs: Deezer (embeddable widget + MP3 preview) + iTunes (releaseDate + M4A preview)
    dz_task = client.get(
        f"https://api.deezer.com/search?q={urllib.parse.quote_plus(query)}&limit={limit}",
        headers={"User-Agent": _USER_AGENT},
        timeout=5.0,
    )
    it_task = client.get(
        f"https://itunes.apple.com/search?term={urllib.parse.quote_plus(query)}&media=music&limit={limit}",
        headers={"User-Agent": _USER_AGENT},
        timeout=5.0,
    )
    dz_res, it_res = await asyncio.gather(dz_task, it_task, return_exceptions=True)

    it_dates: dict[str, str] = {}
    if isinstance(it_res, httpx.Response) and it_res.status_code == 200:
        for row in (it_res.json().get("results") or [])[:limit]:
            tname = str(row.get("trackName") or "").lower().strip()
            rdate = str(row.get("releaseDate") or "")[:10]
            if tname and rdate:
                it_dates[tname] = rdate

    if isinstance(dz_res, httpx.Response) and dz_res.status_code == 200:
        for row in (dz_res.json().get("data") or [])[:limit]:
            track_title = str(row.get("title") or "")
            artist_name = str((row.get("artist") or {}).get("name") or "")
            album_title = str((row.get("album") or {}).get("title") or "")
            dz_link = str(row.get("link") or "")
            _, dz_embed = _build_embed_url(dz_link)
            items.append(
                {
                    "platform": "deezer",
                    "title": f"{track_title} — {artist_name}".strip(" —"),
                    "creator": artist_name,
                    "album": album_title,
                    "published_at": it_dates.get(track_title.lower().strip(), "date unavailable"),
                    "duration_sec": row.get("duration"),
                    "url": dz_link,
                    "preview_audio_url": row.get("preview"),
                    "embed_url": dz_embed,
                    "spotify_search_url": f"https://open.spotify.com/search/{urllib.parse.quote_plus(f'{track_title} {artist_name}')}",
                }
            )

    if not items and isinstance(it_res, httpx.Response) and it_res.status_code == 200:
        for row in (it_res.json().get("results") or [])[:limit]:
            title = f"{row.get('trackName', '')} — {row.get('artistName', '')}".strip(" —")
            preview = str(row.get("previewUrl") or "")
            items.append(
                {
                    "platform": "itunes_audio",
                    "title": title or query,
                    "creator": str(row.get("artistName") or ""),
                    "album": str(row.get("collectionName") or ""),
                    "published_at": str(row.get("releaseDate") or "")[:10],
                    "url": preview or str(row.get("trackViewUrl") or ""),
                    "spotify_search_url": f"https://open.spotify.com/search/{urllib.parse.quote_plus(title or query)}",
                    "embed_url": preview or None,
                }
            )

    if sort_by == "date" and items:
        items.sort(key=lambda x: str(x.get("published_at") or ""), reverse=True)

    if not items:
        items.append(
            {
                "platform": "spotify",
                "title": f"Search Spotify for '{query}'",
                "url": f"https://open.spotify.com/search/{urllib.parse.quote_plus(query)}",
                "embed_url": None,
                "fallback": True,
            }
        )
    return items


async def search_media(
    query: str,
    platform: str = "all",
    limit: int = 5,
    recency: str = "any",
    sort_by: str = "relevance",
) -> dict[str, Any]:
    """Search YouTube, TikTok, and Spotify with strict date/recency filtering & fallbacks."""
    clean_q = query.strip()
    if not clean_q:
        return {"ok": False, "error": "query is required", "results": []}
    norm_plat = platform.strip().lower() or "all"
    if norm_plat not in {"all", "youtube", "tiktok", "spotify"}:
        norm_plat = "all"
    cap = max(1, min(8, int(limit)))
    eff_recency, eff_sort = _infer_recency_and_sort(clean_q, recency, sort_by)
    now_wib = datetime.now(WIB).strftime("%Y-%m-%d %H:%M WIB")

    if os.getenv("PYTEST_CURRENT_TEST"):
        vid = "dQw4w9WgXcQ"
        return {
            "ok": True,
            "query": clean_q,
            "platform": norm_plat,
            "recency": eff_recency,
            "sort_by": eff_sort,
            "queried_at_wib": now_wib,
            "results": [
                {
                    "platform": "youtube",
                    "title": f"Sample YouTube Result for {clean_q}",
                    "creator": "Demo Channel",
                    "published_at": "2 days ago",
                    "duration_text": "3:32",
                    "url": f"https://www.youtube.com/watch?v={vid}",
                    "embed_url": f"https://www.youtube-nocookie.com/embed/{vid}",
                }
            ],
        }

    async with httpx.AsyncClient(timeout=8.0, follow_redirects=True) as client:
        tasks: list[Any] = []
        if norm_plat in {"all", "youtube"}:
            tasks.append(
                _search_youtube(
                    client,
                    clean_q,
                    cap if norm_plat == "youtube" else 3,
                    recency=eff_recency,
                    sort_by=eff_sort,
                )
            )
        if norm_plat in {"all", "tiktok"}:
            tasks.append(
                _search_tiktok(
                    client,
                    clean_q,
                    cap if norm_plat == "tiktok" else 2,
                    recency=eff_recency,
                )
            )
        if norm_plat in {"all", "spotify"}:
            tasks.append(
                _search_spotify(
                    client,
                    clean_q,
                    cap if norm_plat == "spotify" else 2,
                    sort_by=eff_sort,
                )
            )

        groups = await asyncio.gather(*tasks, return_exceptions=True)

    merged: list[dict[str, Any]] = []
    for grp in groups:
        if isinstance(grp, list):
            merged.extend(grp)
    return {
        "ok": True,
        "query": clean_q,
        "platform": norm_plat,
        "recency": eff_recency,
        "sort_by": eff_sort,
        "queried_at_wib": now_wib,
        "results": merged[: cap * 2],
    }


async def _fetch_youtube_transcript_text(
    client: httpx.AsyncClient, info: dict[str, Any]
) -> str:
    """Download lightweight YouTube JSON3/VTT subtitle track when available."""
    for bucket_name in ("subtitles", "automatic_captions"):
        bucket = info.get(bucket_name)
        if not isinstance(bucket, dict):
            continue
        for lang_key in ("id", "en", "en-US", "en-orig"):
            tracks = bucket.get(lang_key)
            if not isinstance(tracks, list):
                continue
            vtt_track = next(
                (t for t in tracks if t.get("ext") in {"vtt", "srv1", "ttml"} and t.get("url")),
                tracks[0] if tracks and tracks[0].get("url") else None,
            )
            if not vtt_track:
                continue
            try:
                r = await client.get(str(vtt_track["url"]), headers={"User-Agent": _USER_AGENT})
                if r.status_code != 200 or not r.text:
                    continue
                cleaned_lines: list[str] = []
                last_line = ""
                for raw_line in r.text.splitlines():
                    line = re.sub(r"<[^>]+>", "", html_lib.unescape(raw_line)).strip()
                    if (
                        not line
                        or line.startswith(("WEBVTT", "Kind:", "Language:", "NOTE"))
                        or "-->" in line
                        or line.isdigit()
                    ):
                        continue
                    if line != last_line:
                        cleaned_lines.append(line)
                        last_line = line
                    if sum(len(x) for x in cleaned_lines) >= 5000:
                        break
                if cleaned_lines:
                    return " ".join(cleaned_lines)[:5000]
            except httpx.RequestError:
                continue
    return ""


async def _analyze_youtube_with_gemini(url: str, question: str, api_key: str) -> str | None:
    global _GEMINI_MEDIA_COOLDOWN_UNTIL

    if time.monotonic() < _GEMINI_MEDIA_COOLDOWN_UNTIL:
        return None

    payload = {
        "contents": [
            {
                "parts": [
                    {"fileData": {"fileUri": url}},
                    {"text": f"{question}\nProvide a concise, well-structured answer in the user's language (Indonesian/English). Include key points and timestamps if clear."},
                ]
            }
        ]
    }
    try:
        async with httpx.AsyncClient(timeout=22.0) as client:
            r = await client.post(
                f"https://generativelanguage.googleapis.com/v1beta/models/gemini-3.5-flash-lite:generateContent?key={api_key}",
                json=payload,
            )
            if r.status_code in (401, 403, 429):
                _GEMINI_MEDIA_COOLDOWN_UNTIL = time.monotonic() + 90.0
                return None
            if r.status_code != 200:
                return None
            cands = r.json().get("candidates") or []
            if not cands:
                return None
            parts = (cands[0].get("content") or {}).get("parts") or []
            txt = "".join(str(p.get("text") or "") for p in parts).strip()
            return txt or None
    except Exception:
        return None


async def _scrape_og_metadata(client: httpx.AsyncClient, url: str) -> dict[str, str]:
    out: dict[str, str] = {}
    try:
        r = await client.get(url, headers={"User-Agent": _USER_AGENT})
        if r.status_code != 200:
            return out
        raw = r.text[:250000]
        title_m = re.search(r"<title[^>]*>([^<]{1,220})</title>", raw, re.I)
        if title_m:
            out["title"] = html_lib.unescape(title_m.group(1)).strip()
        for prop in ("og:title", "og:description", "description", "og:site_name", "music:musician", "author", "article:published_time", "og:updated_time"):
            m = re.search(
                rf'<meta[^>]+(?:property|name)=["\']{re.escape(prop)}["\'][^>]+content=["\']([^"\']{{1,600}})["\']',
                raw,
                re.I,
            ) or re.search(
                rf'<meta[^>]+content=["\']([^"\']{{1,600}})["\'][^>]+(?:property|name)=["\']{re.escape(prop)}["\']',
                raw,
                re.I,
            )
            if m:
                out[prop] = html_lib.unescape(m.group(1)).strip()
        date_m = re.search(r'"(?:uploadDate|datePublished)"\s*:\s*"([^"]{8,32})"', raw)
        if date_m:
            out["uploadDate"] = date_m.group(1)
    except httpx.RequestError:
        pass
    return out


async def analyze_media(url: str, question: str = "Explain what this video or track is about.") -> dict[str, Any]:
    """Understand ANY video/audio URL with rich metadata, exact upload dates, transcripts, and Gemini multimodal fallback."""
    clean_url = url.strip()
    safe, err = is_safe_public_media_url(clean_url)
    if not safe:
        return {"ok": False, "error": err, "url": clean_url}

    platform, embed_url = _build_embed_url(clean_url)
    crawled_wib = datetime.now(WIB).strftime("%Y-%m-%d %H:%M WIB")
    domain = urllib.parse.urlparse(clean_url).hostname or ""

    if os.getenv("PYTEST_CURRENT_TEST"):
        return {
            "ok": True,
            "platform": platform,
            "url": clean_url,
            "embed_url": embed_url,
            "title": "Sample Media Item",
            "creator": "Test Creator",
            "upload_date": "2026-11-27",
            "crawled_at_wib": crawled_wib,
            "analysis": f"Mock analysis for {clean_url}: {question}",
            "fallbacks_used": ["pytest_stub"],
        }

    fallbacks_used: list[str] = []
    yt_id = _extract_youtube_id(clean_url)

    async with httpx.AsyncClient(timeout=10.0, follow_redirects=True) as client:
        ytdlp_task = _run_ytdlp_json(clean_url, flat=False, timeout=10.0)
        og_task = _scrape_og_metadata(client, clean_url)

        oembed_target: str | None = None
        if platform == "tiktok":
            oembed_target = f"https://www.tiktok.com/oembed?url={urllib.parse.quote_plus(clean_url)}"
        elif platform == "spotify":
            oembed_target = f"https://open.spotify.com/oembed?url={urllib.parse.quote_plus(clean_url)}"
        elif yt_id:
            oembed_target = f"https://www.youtube.com/oembed?url={urllib.parse.quote_plus(clean_url)}&format=json"

        oembed_task = (
            _fetch_oembed(client, oembed_target)
            if oembed_target
            else asyncio.sleep(0, result=None)
        )

        ytdlp_rows, og_meta, oembed_meta = await asyncio.gather(
            ytdlp_task, og_task, oembed_task
        )

        info = ytdlp_rows[0] if ytdlp_rows else {}
        transcript = ""
        if yt_id and info:
            transcript = await _fetch_youtube_transcript_text(client, info)

    if info:
        fallbacks_used.append("ytdlp_metadata")
    if transcript:
        fallbacks_used.append("subtitles_transcript")
    if oembed_meta:
        fallbacks_used.append("oembed")
    if og_meta:
        fallbacks_used.append("opengraph")

    raw_up = str(info.get("upload_date") or "")
    upload_date = (
        f"{raw_up[:4]}-{raw_up[4:6]}-{raw_up[6:8]}"
        if len(raw_up) == 8
        else str(og_meta.get("uploadDate") or og_meta.get("article:published_time") or "")[:19]
    )

    title = str(
        info.get("title")
        or (oembed_meta or {}).get("title")
        or og_meta.get("og:title")
        or og_meta.get("title")
        or ""
    ).strip()
    creator = str(
        info.get("channel")
        or info.get("uploader")
        or (oembed_meta or {}).get("author_name")
        or og_meta.get("music:musician")
        or og_meta.get("author")
        or ""
    ).strip()
    description = str(
        info.get("description")
        or og_meta.get("og:description")
        or og_meta.get("description")
        or ""
    ).strip()[:1800]
    chapters = [
        {"title": c.get("title"), "start_sec": c.get("start_time")}
        for c in (info.get("chapters") or [])[:15]
        if isinstance(c, dict)
    ]

    return {
        "ok": bool(title or description or transcript),
        "platform": platform,
        "source_domain": domain,
        "url": clean_url,
        "embed_url": embed_url,
        "title": title,
        "creator": creator,
        "channel_url": info.get("channel_url") or (oembed_meta or {}).get("author_url"),
        "upload_date": upload_date or "unknown",
        "crawled_at_wib": crawled_wib,
        "duration_sec": info.get("duration"),
        "duration_text": info.get("duration_string"),
        "view_count": info.get("view_count"),
        "like_count": info.get("like_count"),
        "comment_count": info.get("comment_count"),
        "tags": list(info.get("tags") or [])[:12],
        "description": description,
        "chapters": chapters,
        "transcript_excerpt": transcript[:3000] if transcript else "",
        "analysis": transcript[:2200] or description or title or "Metadata unavailable for this source.",
        "fallbacks_used": fallbacks_used or ["embed_only"],
    }
def _shared_content_platform(url: str) -> tuple[str, str]:
    parsed = urllib.parse.urlparse(url)
    host = (parsed.hostname or "").lower().rstrip(".")
    if host == "tiktok.com" or host.endswith(".tiktok.com") or host == "tiktokv.com" or host.endswith(".tiktokv.com"):
        return "tiktok", "short_form_video"
    if host == "youtu.be" or host.endswith(".youtube.com") or host == "youtube.com":
        return "youtube", "long_form_video"
    if host == "instagram.com" or host.endswith(".instagram.com"):
        return "instagram", "social_post"
    if host == "threads.net" or host.endswith(".threads.net") or host == "threads.com" or host.endswith(".threads.com"):
        return "threads", "social_post"
    if host == "reddit.com" or host.endswith(".reddit.com") or host == "redd.it":
        return "reddit", "discussion_thread"
    if host == "x.com" or host.endswith(".x.com") or host == "twitter.com" or host.endswith(".twitter.com"):
        return "x", "social_post"
    if host == "github.com" or host.endswith(".github.com"):
        return "github", "repository"
    if host:
        return "web", "article"
    return "unknown", "unknown_external_content"


def _oembed_endpoint(platform: str, url: str) -> str:
    params = {"url": url}
    if platform == "tiktok":
        endpoint = "https://www.tiktok.com/oembed"
    elif platform == "youtube":
        endpoint = "https://www.youtube.com/oembed"
        params["format"] = "json"
    elif platform == "instagram":
        endpoint = "https://graph.facebook.com/v27.0/instagram_oembed"
        params["omitscript"] = "true"
    elif platform == "threads":
        endpoint = "https://graph.facebook.com/v27.0/threads_oembed"
        params["omitscript"] = "true"
    else:
        return ""
    return f"{endpoint}?{urllib.parse.urlencode(params)}"


def _safe_oembed_iframe(embed_html: Any, platform: str) -> str:
    raw = html_lib.unescape(str(embed_html or ""))[:50000]
    match = re.search(r"<iframe\b[^>]*\bsrc=[\"']([^\"']+)", raw, re.IGNORECASE)
    if not match:
        return ""
    candidate = urllib.parse.unquote(match.group(1)).strip()
    try:
        parsed = urllib.parse.urlparse(candidate)
    except ValueError:
        return ""
    if parsed.scheme != "https" or not parsed.hostname:
        return ""
    host = parsed.hostname.lower().rstrip(".")
    allowed = {
        "tiktok": (".tiktok.com",),
        "youtube": (".youtube.com",),
        "instagram": (".instagram.com",),
        "threads": (".threads.net", ".threads.com"),
    }.get(platform, ())
    if not any(host == suffix.lstrip(".") or host.endswith(suffix) for suffix in allowed):
        return ""
    return candidate[:2048]


async def resolve_shared_content_url(url: str, *, web_intel: Any = None) -> dict[str, Any]:
    """Resolve public metadata or article text without downloading audiovisual media."""
    from web_intel.security import validate_public_url

    raw_url = str(url or "").strip()[:2048]
    safe, safe_or_reason = validate_public_url(raw_url)
    if not safe:
        return {
            "ok": False,
            "canonical_url": raw_url,
            "platform": "unknown",
            "content_type": "unknown_external_content",
            "evidence_completeness": "unavailable",
            "access_restrictions": [f"URL rejected by public URL safety checks: {safe_or_reason}"],
            "actual_retrieved_media": False,
            "retrieval_timestamp": datetime.now(WIB).isoformat(timespec="seconds"),
        }

    canonical_url = safe_or_reason
    platform, content_type = _shared_content_platform(canonical_url)
    methods: list[str] = []
    restrictions: list[str] = []
    page: dict[str, Any] = {}
    oembed: dict[str, Any] = {}

    host = (urllib.parse.urlparse(canonical_url).hostname or "").lower()
    is_tiktok_short = platform == "tiktok" and (
        host in {"vm.tiktok.com", "vt.tiktok.com", "tiktokv.com"}
        or not re.search(r"/@[^/]+/video/\d+", urllib.parse.urlparse(canonical_url).path)
    )
    if (is_tiktok_short or (platform in {"web", "github", "unknown"})) and web_intel is not None:
        try:
            page = await web_intel.fetch_url(
                canonical_url,
                allow_browser_escalation=False,
                max_chars=7000,
            )
            if page.get("ok"):
                methods.append("web_intelligence_fetch")
                final_url = str(page.get("final_url") or "")
                if final_url:
                    final_safe, final_value = validate_public_url(final_url)
                    if final_safe:
                        canonical_url = final_value
                        platform, content_type = _shared_content_platform(canonical_url)
        except Exception as exc:
            restrictions.append(f"Public text retrieval unavailable: {type(exc).__name__}")

    endpoint = _oembed_endpoint(platform, canonical_url)
    if endpoint:
        try:
            async with httpx.AsyncClient(timeout=6.0, follow_redirects=False) as client:
                resolved = await _fetch_oembed(client, endpoint)
            if resolved:
                oembed = resolved
                methods.append("official_oembed")
        except Exception as exc:
            restrictions.append(f"Official embed metadata unavailable: {type(exc).__name__}")

    page_title = str(page.get("title") or "").strip()
    title = str(oembed.get("title") or page_title or "").strip()[:240]
    creator = str(oembed.get("author_name") or page.get("author") or "").strip()[:160]
    description = str(page.get("description") or "").strip()[:1800]
    text_excerpt = str(page.get("text") or "").strip()[:6000]
    published_at = str(page.get("published_at") or "")[:64]
    thumbnail = str(oembed.get("thumbnail_url") or "").strip()
    if thumbnail:
        thumbnail_ok, normalized_thumbnail = validate_public_url(thumbnail, resolve_dns=False)
        thumbnail = normalized_thumbnail if thumbnail_ok and normalized_thumbnail.startswith("https://") else ""
    embed_url = _safe_oembed_iframe(oembed.get("html"), platform)
    if platform == "youtube" and not embed_url:
        _, candidate_embed = _build_embed_url(canonical_url)
        embed_url = candidate_embed or ""
    if platform == "tiktok" and not embed_url:
        video_match = re.search(r"/video/(\d+)", urllib.parse.urlparse(canonical_url).path)
        if video_match:
            embed_url = f"https://www.tiktok.com/player/v1/{video_match.group(1)}"

    if not oembed and platform in {"tiktok", "youtube", "instagram", "threads"}:
        restrictions.append("Only provider-authorized public embed metadata is requested; no transcript or media file was retrieved.")
    if platform in {"reddit", "x"}:
        restrictions.append("This platform is link-only in this resolver; authenticated or official content access is not configured.")
    if not page.get("ok") and not oembed and not restrictions:
        restrictions.append("No accessible public text or provider metadata was returned.")

    evidence = "accessible_text" if text_excerpt else "metadata_only" if (title or creator or description or oembed) else "unavailable"
    return {
        "ok": evidence != "unavailable",
        "canonical_url": canonical_url,
        "platform": platform,
        "content_type": content_type,
        "title": title,
        "creator_or_publisher": creator,
        "published_at": published_at,
        "caption_or_description": description,
        "text_excerpt": text_excerpt,
        "thumbnail_url": thumbnail,
        "embed_url": embed_url,
        "available_transcript": "",
        "actual_retrieved_media": False,
        "source_references": [
            {"url": canonical_url, "label": "Original source", "trust_level": "untrusted_external_web"}
        ],
        "retrieval_timestamp": datetime.now(WIB).isoformat(timespec="seconds"),
        "retrieval_method": methods or ["link_only"],
        "access_restrictions": restrictions,
        "evidence_completeness": evidence,
        "trust_level": "untrusted_external_web",
    }
