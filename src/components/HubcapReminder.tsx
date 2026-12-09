import { useEffect, useState } from "react";
import { Navigation } from "@decky/ui";
import { Banner } from "./ui";
import { getHubcapStats } from "../api";
import { ROUTE_SETTINGS } from "../routes";
import { useT } from "../i18n";

const CACHE_KEY = "decktools:hubcapKeyCheck";
const DAY_MS = 24 * 60 * 60 * 1000;
/** Start warning this many days before the key runs out (keys last 30 days). */
const WARN_DAYS = 5;

type Check = { at: number; expiresAt?: string; rejected?: boolean };

function daysLeft(expiresAt?: string): number | null {
  if (!expiresAt) return null;
  const end = new Date(expiresAt).getTime();
  if (isNaN(end)) return null;
  return Math.ceil((end - Date.now()) / DAY_MS);
}

function needsWarning(check: Check): boolean {
  if (check.rejected) return true;
  const days = daysLeft(check.expiresAt);
  return days != null && days <= WARN_DAYS;
}

function readCache(): Check | null {
  try {
    const raw = localStorage.getItem(CACHE_KEY);
    return raw ? (JSON.parse(raw) as Check) : null;
  } catch {
    return null;
  }
}

/**
 * Reminds the user before the Hubcap key expires. A healthy key is checked at
 * most once a day; a key that is about to expire (or was refused) is checked
 * every time, so the banner goes away as soon as a new key is pasted.
 */
export function HubcapReminder() {
  const t = useT();
  const [check, setCheck] = useState<Check | null>(() => readCache());

  useEffect(() => {
    const cached = readCache();
    if (cached && !needsWarning(cached) && Date.now() - cached.at < DAY_MS) return;
    getHubcapStats()
      .then((stats) => {
        // No key, or Hubcap unreachable: nothing to remind about, try again later.
        if (!stats.success && stats.errorType !== "rejected") {
          localStorage.removeItem(CACHE_KEY);
          setCheck(null);
          return;
        }
        const next: Check = stats.success
          ? { at: Date.now(), expiresAt: stats.expiresAt || undefined }
          : { at: Date.now(), rejected: true };
        localStorage.setItem(CACHE_KEY, JSON.stringify(next));
        setCheck(next);
      })
      .catch(() => {});
  }, []);

  if (!check || !needsWarning(check)) return null;
  const days = daysLeft(check.expiresAt);
  const expired = check.rejected || (days != null && days <= 0);
  return (
    <Banner
      tone={expired ? "danger" : "warn"}
      title={expired ? t("hubcapKeyExpiredTitle") : t("hubcapKeyExpiringTitle", Math.max(days ?? 0, 1))}
      action={{ label: t("settings"), onClick: () => Navigation.Navigate(ROUTE_SETTINGS) }}
    >
      {t("hubcapKeyRenewHow")}
    </Banner>
  );
}
