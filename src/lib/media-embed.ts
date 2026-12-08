import { buildYouTubeEmbedUrl } from "@/lib/youtube-player";

export type MediaEmbedPlatform =
  | "youtube"
  | "youtube_shorts"
  | "youtube_playlist"
  | "tiktok"
  | "spotify"
  | "deezer"
  | "vimeo"
  | "twitch"
  | "instagram"
  | "dailymotion"
  | "loom"
  | "streamable"
  | "soundcloud"
  | "bilibili"
  | "gdrive"
  | "video_file"
  | "audio_file";

export interface MediaEmbedItem {
  id: string;
  platform: MediaEmbedPlatform;
  label: string;
  originalUrl: string;
  embedUrl: string;
  thumbnailUrl?: string;
  title: string;
  aspect: "video" | "portrait" | "spotify_compact" | "spotify_tall" | "audio";
}

function getTwitchParentHost(): string {
  if (typeof window !== "undefined" && window.location.hostname) {
    return window.location.hostname;
  }
  return "localhost";
}

export function parseMediaEmbedUrl(
  rawUrl: string,
  titleHint?: string,
): MediaEmbedItem | null {
  let clean = rawUrl.trim().replace(/[),.;]+$/, "");
  if (!/^https?:\/\//i.test(clean)) return null;

  try {
    const u = new URL(clean);
    clean = u.toString();
    const host = u.hostname.toLowerCase().replace(/^www\./, "");
    const path = u.pathname;

    // 1. YouTube (playlist, watch, youtu.be, shorts, live, embed)
    if (
      host === "youtube.com" ||
      host === "m.youtube.com" ||
      host === "music.youtube.com" ||
      host === "youtu.be" ||
      host === "youtube-nocookie.com"
    ) {
      const listId = u.searchParams.get("list");
      let ytId: string | null = null;
      let isShorts = false;
      if (host === "youtu.be") {
        ytId = path.split("/").filter(Boolean)[0] ?? null;
      } else if (path.startsWith("/shorts/")) {
        ytId = path.split("/")[2] ?? null;
        isShorts = true;
      } else if (path.startsWith("/live/") || path.startsWith("/embed/")) {
        ytId = path.split("/")[2] ?? null;
      } else if (path === "/watch") {
        ytId = u.searchParams.get("v");
      }
      if (path === "/playlist" && listId && /^[A-Za-z0-9_-]{10,}$/.test(listId)) {
        return {
          id: `yt-pl-${listId}`,
          platform: "youtube_playlist",
          label: "YouTube Playlist",
          originalUrl: clean,
          embedUrl: `https://www.youtube-nocookie.com/embed/videoseries?list=${encodeURIComponent(listId)}`,
          title: titleHint?.trim() || "YouTube Playlist",
          aspect: "video",
        };
      }
      if (ytId && /^[A-Za-z0-9_-]{11}$/.test(ytId)) {
        const baseEmbed = buildYouTubeEmbedUrl(ytId);
        const embedWithList =
          listId && /^[A-Za-z0-9_-]{10,}$/.test(listId)
            ? `${baseEmbed}${baseEmbed.includes("?") ? "&" : "?"}list=${encodeURIComponent(listId)}`
            : baseEmbed;
        return {
          id: listId ? `yt-${ytId}-${listId}` : `yt-${ytId}`,
          platform: isShorts ? "youtube_shorts" : "youtube",
          label: listId ? "YouTube Playlist" : isShorts ? "YouTube Shorts" : "YouTube",
          originalUrl: clean,
          embedUrl: embedWithList,
          thumbnailUrl: `https://i.ytimg.com/vi/${ytId}/hqdefault.jpg`,
          title: titleHint?.trim() || (listId ? "YouTube Playlist" : isShorts ? "YouTube Short" : "YouTube Video"),
          aspect: isShorts ? "portrait" : "video",
        };
      }
    }

    // 2. TikTok (@user/video/ID or embed/v2/ID)
    if (host.endsWith("tiktok.com")) {
      const m = /(?:\/@[^/]+\/video|\/embed\/v2|\/v)\/(\d+)/.exec(path);
      if (m?.[1]) {
        return {
          id: `tt-${m[1]}`,
          platform: "tiktok",
          label: "TikTok",
          originalUrl: clean,
          embedUrl: `https://www.tiktok.com/embed/v2/${m[1]}`,
          title: titleHint?.trim() || "TikTok Video",
          aspect: "portrait",
        };
      }
    }

    // 3. Spotify (track, album, playlist, episode, show)
    if (host === "open.spotify.com") {
      const m = /^\/(?:intl-[a-z-]+\/)?(track|album|playlist|episode|show)\/([A-Za-z0-9]+)/.exec(
        path,
      );
      if (m) {
        const kind = m[1];
        const sid = m[2];
        const compact = kind === "track" || kind === "episode";
        return {
          id: `sp-${kind}-${sid}`,
          platform: "spotify",
          label: `Spotify ${kind[0].toUpperCase()}${kind.slice(1)}`,
          originalUrl: clean,
          embedUrl: `https://open.spotify.com/embed/${kind}/${sid}?theme=0`,
          title: titleHint?.trim() || `Spotify ${kind}`,
          aspect: compact ? "spotify_compact" : "spotify_tall",
        };
      }
    }

    // 3b. Deezer (track, album, playlist)
    if (host === "deezer.com") {
      const m = /^\/(?:[a-z]{2}\/)?(track|album|playlist)\/(\d+)/.exec(path);
      if (m) {
        const kind = m[1];
        const did = m[2];
        return {
          id: `dz-${kind}-${did}`,
          platform: "deezer",
          label: `Deezer ${kind[0].toUpperCase()}${kind.slice(1)}`,
          originalUrl: clean,
          embedUrl: `https://widget.deezer.com/widget/dark/${kind}/${did}`,
          title: titleHint?.trim() || `Deezer ${kind}`,
          aspect: kind === "track" ? "spotify_compact" : "spotify_tall",
        };
      }
    }

    // 4. Vimeo
    if (host === "vimeo.com" || host === "player.vimeo.com") {
      const m = /\/(?:video\/)?(\d+)/.exec(path);
      if (m?.[1]) {
        return {
          id: `vm-${m[1]}`,
          platform: "vimeo",
          label: "Vimeo",
          originalUrl: clean,
          embedUrl: `https://player.vimeo.com/video/${m[1]}`,
          title: titleHint?.trim() || "Vimeo Video",
          aspect: "video",
        };
      }
    }

    // 5. Twitch (VODs & Clips)
    if (host === "twitch.tv" || host === "clips.twitch.tv") {
      const parent = encodeURIComponent(getTwitchParentHost());
      const vod = /^\/videos\/(\d+)/.exec(path);
      if (vod?.[1]) {
        return {
          id: `tw-v-${vod[1]}`,
          platform: "twitch",
          label: "Twitch Video",
          originalUrl: clean,
          embedUrl: `https://player.twitch.tv/?video=${vod[1]}&parent=${parent}&autoplay=false`,
          title: titleHint?.trim() || "Twitch VOD",
          aspect: "video",
        };
      }
      if (host === "clips.twitch.tv") {
        const slug = path.split("/").filter(Boolean)[0];
        if (slug) {
          return {
            id: `tw-c-${slug}`,
            platform: "twitch",
            label: "Twitch Clip",
            originalUrl: clean,
            embedUrl: `https://clips.twitch.tv/embed?clip=${slug}&parent=${parent}&autoplay=false`,
            title: titleHint?.trim() || "Twitch Clip",
            aspect: "video",
          };
        }
      }
    }

    // 6. Instagram Reel / Post / TV
    if (host === "instagram.com") {
      const m = /^\/(reel|p|tv)\/([A-Za-z0-9_-]+)/.exec(path);
      if (m) {
        return {
          id: `ig-${m[2]}`,
          platform: "instagram",
          label: "Instagram",
          originalUrl: clean,
          embedUrl: `https://www.instagram.com/${m[1]}/${m[2]}/embed/`,
          title: titleHint?.trim() || "Instagram Video",
          aspect: "portrait",
        };
      }
    }

    // 7. Dailymotion
    if (host === "dailymotion.com" || host === "dai.ly") {
      const m =
        host === "dai.ly"
          ? /^\/([A-Za-z0-9]+)/.exec(path)
          : /^\/video\/([A-Za-z0-9]+)/.exec(path);
      if (m?.[1]) {
        return {
          id: `dm-${m[1]}`,
          platform: "dailymotion",
          label: "Dailymotion",
          originalUrl: clean,
          embedUrl: `https://www.dailymotion.com/embed/video/${m[1]}`,
          title: titleHint?.trim() || "Dailymotion Video",
          aspect: "video",
        };
      }
    }

    // 8. Loom
    if (host === "loom.com") {
      const m = /^\/share\/([A-Za-z0-9]+)/.exec(path);
      if (m?.[1]) {
        return {
          id: `loom-${m[1]}`,
          platform: "loom",
          label: "Loom",
          originalUrl: clean,
          embedUrl: `https://www.loom.com/embed/${m[1]}`,
          title: titleHint?.trim() || "Loom Recording",
          aspect: "video",
        };
      }
    }

    // 9. Streamable
    if (host === "streamable.com") {
      const slug = path.split("/").filter(Boolean)[0];
      if (slug && /^[A-Za-z0-9]+$/.test(slug)) {
        return {
          id: `strm-${slug}`,
          platform: "streamable",
          label: "Streamable",
          originalUrl: clean,
          embedUrl: `https://streamable.com/e/${slug}`,
          title: titleHint?.trim() || "Streamable Clip",
          aspect: "video",
        };
      }
    }

    // 10. SoundCloud
    if (host === "soundcloud.com") {
      const segs = path.split("/").filter(Boolean);
      if (segs.length >= 2) {
        return {
          id: `sc-${segs.join("-")}`,
          platform: "soundcloud",
          label: "SoundCloud",
          originalUrl: clean,
          embedUrl: `https://w.soundcloud.com/player/?url=${encodeURIComponent(clean)}&color=%237c3aed&auto_play=false`,
          title: titleHint?.trim() || "SoundCloud Audio",
          aspect: "spotify_compact",
        };
      }
    }

    // 11. Bilibili
    if (host === "bilibili.com") {
      const m = /\/video\/(BV[A-Za-z0-9]+)/.exec(path);
      if (m?.[1]) {
        return {
          id: `bili-${m[1]}`,
          platform: "bilibili",
          label: "Bilibili",
          originalUrl: clean,
          embedUrl: `https://player.bilibili.com/player.html?bvid=${m[1]}&autoplay=0`,
          title: titleHint?.trim() || "Bilibili Video",
          aspect: "video",
        };
      }
    }

    // 12. Google Drive Video/File Preview
    if (host === "drive.google.com") {
      const m = /^\/file\/d\/([A-Za-z0-9_-]+)/.exec(path);
      if (m?.[1]) {
        return {
          id: `gd-${m[1]}`,
          platform: "gdrive",
          label: "Google Drive Media",
          originalUrl: clean,
          embedUrl: `https://drive.google.com/file/d/${m[1]}/preview`,
          title: titleHint?.trim() || "Drive Video",
          aspect: "video",
        };
      }
    }

    // 13. Direct HTML5 Video files (.mp4, .webm, .mov, .m4v, .ogv, .m3u8)
    if (/\.(mp4|webm|mov|m4v|ogv|m3u8)$/i.test(path)) {
      return {
        id: `vid-${clean.slice(-24)}`,
        platform: "video_file",
        label: "Direct Video",
        originalUrl: clean,
        embedUrl: clean,
        title: titleHint?.trim() || path.split("/").pop() || "Video Clip",
        aspect: "video",
      };
    }

    // 14. Direct HTML5 Audio files (.mp3, .wav, .ogg, .m4a, .aac, .flac)
    if (/\.(mp3|wav|ogg|m4a|aac|flac)$/i.test(path)) {
      return {
        id: `aud-${clean.slice(-24)}`,
        platform: "audio_file",
        label: "Audio Stream",
        originalUrl: clean,
        embedUrl: clean,
        title: titleHint?.trim() || path.split("/").pop() || "Audio Clip",
        aspect: "audio",
      };
    }
  } catch {
    return null;
  }

  return null;
}

export function extractMediaEmbeds(markdown: string): MediaEmbedItem[] {
  if (!markdown) return [];
  const items: MediaEmbedItem[] = [];
  const seen = new Set<string>();

  // Skip code blocks so code examples aren't turned into embedded players
  const withoutCode = markdown.replace(/```[\s\S]*?```/g, " ");

  // First match Markdown links [Title](url) so we capture human titles
  const mdLinkRe = /\[([^\]]{1,120})\]\((https?:\/\/[^)\s]+)\)/g;
  let m: RegExpExecArray | null = mdLinkRe.exec(withoutCode);
  while (m !== null) {
    const parsed = parseMediaEmbedUrl(m[2], m[1]);
    if (parsed && !seen.has(parsed.id)) {
      seen.add(parsed.id);
      items.push(parsed);
    }
    m = mdLinkRe.exec(withoutCode);
  }

  // Then catch any bare URLs pasted directly in text
  const bareUrlRe = /https?:\/\/[^\s<>()[\]"']+/g;
  let b: RegExpExecArray | null = bareUrlRe.exec(withoutCode);
  while (b !== null) {
    const parsed = parseMediaEmbedUrl(b[0]);
    if (parsed && !seen.has(parsed.id)) {
      seen.add(parsed.id);
      items.push(parsed);
    }
    b = bareUrlRe.exec(withoutCode);
  }

  return items.slice(0, 6);
}
