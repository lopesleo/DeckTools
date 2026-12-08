import { useState } from "react";
import { ActionRow } from "./ui";
import { getHubcapStats, HubcapStats } from "../api";
import { useT } from "../i18n";

/** Usage of the configured Hubcap key, checked on demand. */
export function HubcapStatus() {
  const t = useT();
  const [checking, setChecking] = useState(false);
  const [stats, setStats] = useState<HubcapStats | null>(null);

  const check = async () => {
    setChecking(true);
    setStats(await getHubcapStats());
    setChecking(false);
  };

  const body = () => {
    if (!stats) return null;
    if (!stats.success) {
      const message = stats.errorType === "missing_key" ? t("hubcapNoKey")
        : stats.errorType === "rejected" ? t("hubcapKeyRejected")
          : t("hubcapUnreachable");
      return <div style={{ color: "#ff6b6b" }}>{message}</div>;
    }
    const hasUsage = stats.dailyUsage != null && stats.dailyLimit != null;
    const exhausted = hasUsage && (stats.dailyUsage as number) >= (stats.dailyLimit as number);
    const expires = stats.expiresAt ? new Date(stats.expiresAt) : null;
    return (
      <>
        {stats.username && <div style={{ color: "#dcdedf" }}>{stats.username}</div>}
        {hasUsage && (
          <div style={{ color: exhausted ? "#ff6b6b" : "#8bca68" }}>
            {t("hubcapUsage", stats.dailyUsage as number, stats.dailyLimit as number)}
            {exhausted && ` — ${t("hubcapLimitReached")}`}
          </div>
        )}
        {expires && !isNaN(expires.getTime()) && (
          <div style={{ color: "#8b929a" }}>
            {t("hubcapExpires", expires.toLocaleDateString())}
          </div>
        )}
      </>
    );
  };

  return (
    <ActionRow
      label={t("hubcapCheck")}
      description={stats ? body() : t("hubcapCheckDesc")}
      button={checking ? t("checking") : t("checkNow")}
      onClick={check}
      disabled={checking}
    />
  );
}
