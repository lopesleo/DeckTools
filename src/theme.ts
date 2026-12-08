/** Colours shared by every screen, close to the Steam client's own palette. */
export const C = {
  text: "#dcdedf",
  muted: "#8b929a",
  faint: "#5d636b",
  accent: "#1a9fff",
  ok: "#59bf40",
  warn: "#e5a323",
  danger: "#e05050",
  surface: "rgba(255,255,255,0.04)",
  surfaceHi: "rgba(255,255,255,0.08)",
  border: "rgba(255,255,255,0.10)",
} as const;

export type Tone = "neutral" | "accent" | "ok" | "warn" | "danger";

export const TONE: Record<Tone, string> = {
  neutral: C.muted,
  accent: C.accent,
  ok: C.ok,
  warn: C.warn,
  danger: C.danger,
};

export function formatBytes(bytes: number): string {
  if (!bytes || bytes < 1024) return `${bytes || 0} B`;
  if (bytes < 1024 ** 2) return `${(bytes / 1024).toFixed(1)} KB`;
  if (bytes < 1024 ** 3) return `${(bytes / 1024 ** 2).toFixed(1)} MB`;
  return `${(bytes / 1024 ** 3).toFixed(2)} GB`;
}

export const formatSpeed = (bytesPerSec: number) => `${formatBytes(bytesPerSec)}/s`;
