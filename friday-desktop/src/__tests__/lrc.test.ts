import { describe, expect, it } from "vitest";
import { findActiveLrcIndex, formatSeconds, parseLrc } from "../lib/lrc";

describe("Synchronized LRC Lyrics Parser", () => {
  const sample = `
[00:12.50]First line of the song
[00:18.20]Second line right here
[00:25.00][01:02.50]Repeated chorus line
[00:32.00]
`;

  it("parses standard and multi-timestamp LRC lines sorted chronologically", () => {
    const lines = parseLrc(sample);
    expect(lines).toHaveLength(4);
    expect(lines[0]).toEqual({ timeSec: 12.5, text: "First line of the song" });
    expect(lines[1]).toEqual({ timeSec: 18.2, text: "Second line right here" });
    expect(lines[2]).toEqual({ timeSec: 25.0, text: "Repeated chorus line" });
    expect(lines[3]).toEqual({ timeSec: 62.5, text: "Repeated chorus line" });
  });

  it("tracks active lyric index accurately across playback positions", () => {
    const lines = parseLrc(sample);
    expect(findActiveLrcIndex(lines, 5.0)).toBe(-1);
    expect(findActiveLrcIndex(lines, 13.0)).toBe(0);
    expect(findActiveLrcIndex(lines, 20.0)).toBe(1);
    expect(findActiveLrcIndex(lines, 65.0)).toBe(3);
  });

  it("formats durations cleanly", () => {
    expect(formatSeconds(0)).toBe("0:00");
    expect(formatSeconds(65)).toBe("1:05");
    expect(formatSeconds(192)).toBe("3:12");
  });
});
