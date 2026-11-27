export type ThinkingOrbSurface = "auto" | "dark" | "light";

export type ThinkingOrbMode =
  | "orbits"
  | "globe"
  | "rubik"
  | "wave"
  | "web"
  | "braid"
  | "ribbon"
  | "ring"
  | "morph";

export type ThinkingOrbVariant =
  | "working"
  | "searching"
  | "solving"
  | "listening"
  | "connecting"
  | "weaving"
  | "composing"
  | "breathing"
  | "shaping";

export interface ThinkingOrbDescriptor {
  id: string;
  name: string;
  variant: ThinkingOrbVariant;
  mode: ThinkingOrbMode;
  caption: string;
  frame: [number, number];
  summary: string;
}

export interface ThinkingOrbProps {
  variant?: ThinkingOrbVariant | ThinkingOrbMode;
  surface?: ThinkingOrbSurface;
  size?: number;
  speed?: number;
  scale?: number;
  playback?: "play" | "pause";
  className?: string;
  showCaption?: boolean;
  caption?: string;
}

export interface BaseThinkingOrbProps extends ThinkingOrbProps {
  mode: ThinkingOrbMode;
  summary?: string;
  frame?: [number, number];
}
