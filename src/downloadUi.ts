/** Download states shared by the game list, the game page and the downloads page. */

export const TERMINAL = ["done", "failed", "cancelled"];

export const isActive = (status?: string) => !!status && !TERMINAL.includes(status);

const LABELS: Record<string, string> = {
  queued: "statusQueued",
  checking: "statusChecking",
  downloading: "statusDownloading",
  aggregating: "statusAggregating",
  processing: "statusProcessing",
  configuring: "statusConfiguring",
  installing: "statusInstalling",
  done: "downloadComplete",
  failed: "downloadFailed",
  cancelled: "downloadCancelled",
};

export function statusLabel(t: (key: string, ...args: any[]) => string, status?: string): string {
  const key = status ? LABELS[status] : "";
  return key ? t(key) : status || "";
}

/** Percent of the manifest zip downloaded, or null while it is unknown. */
export function downloadPercent(state: any): number | null {
  if (state?.status !== "downloading" || !(state.totalBytes > 0)) return null;
  return Math.min(100, Math.round(((state.bytesRead || 0) / state.totalBytes) * 100));
}
