export interface LrcLine {
  timeSec: number;
  text: string;
}

const LRC_TIME_RE = /\[(\d{1,2}):(\d{2})(?:\.(\d{1,3}))?\]/g;

/** Parse standard `[mm:ss.xx]` synchronized LRC text into sorted timestamped lines. */
export function parseLrc(raw: string): LrcLine[] {
  const lines: LrcLine[] = [];
  for (const row of (raw || "").split(/\r?\n/)) {
    const matches = Array.from(row.matchAll(LRC_TIME_RE));
    if (matches.length === 0) continue;
    const text = row.replace(LRC_TIME_RE, "").trim();
    if (!text) continue;
    for (const m of matches) {
      const mins = Number(m[1]);
      const secs = Number(m[2]);
      const fracRaw = m[3] || "0";
      const frac = Number(fracRaw) / Math.pow(10, fracRaw.length);
      const timeSec = mins * 60 + secs + frac;
      if (Number.isFinite(timeSec)) {
        lines.push({ timeSec, text });
      }
    }
  }
  lines.sort((a, b) => a.timeSec - b.timeSec);
  return lines;
}

/** Find the currently active LRC line index for a given playback position in seconds. */
export function findActiveLrcIndex(lines: readonly LrcLine[], positionSec: number): number {
  if (lines.length === 0 || positionSec < lines[0].timeSec) return -1;
  let lo = 0;
  let hi = lines.length - 1;
  let best = 0;
  while (lo <= hi) {
    const mid = (lo + hi) >> 1;
    if (lines[mid].timeSec <= positionSec + 0.18) {
      best = mid;
      lo = mid + 1;
    } else {
      hi = mid - 1;
    }
  }
  return best;
}

export function formatSeconds(sec: number): string {
  if (!Number.isFinite(sec) || sec < 0) return "0:00";
  const whole = Math.floor(sec);
  const m = Math.floor(whole / 60);
  const s = whole % 60;
  return `${m}:${s < 10 ? "0" : ""}${s}`;
}
