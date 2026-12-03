import { useState } from "react";
import { ButtonItem, Navigation, PanelSectionRow } from "@decky/ui";
import { checkApisForApp, SourceAvailability as Availability } from "../api";
import { useT } from "../i18n";
import { ROUTE_SETTINGS } from "../routes";

const STATUS_STYLE: Record<string, { icon: string; color: string }> = {
  available: { icon: "✓", color: "#8bca68" },
  missing: { icon: "—", color: "#8b929a" },
  locked: { icon: "🔒", color: "#e0a93b" },
  unauthorized: { icon: "✕", color: "#ff6b6b" },
  rate_limited: { icon: "⏳", color: "#e0a93b" },
  error: { icon: "✕", color: "#ff6b6b" },
};

/**
 * Per-source availability of a game, checked on demand.
 *
 * Not automatic on purpose: a probe of a keyed source (Hubcap) may count
 * against the key's daily quota, so the user decides when to spend it.
 */
export function SourceAvailability({ appid }: { appid: number }) {
  const t = useT();
  const [checking, setChecking] = useState(false);
  const [apis, setApis] = useState<Availability[] | null>(null);
  const [error, setError] = useState("");

  const check = async () => {
    setChecking(true);
    setError("");
    const result = await checkApisForApp(appid, apis !== null);
    setChecking(false);
    if (result.success) setApis(result.apis || []);
    else setError(result.error || t("toastError"));
  };

  const statusLabel = (api: Availability) => {
    if (api.status === "locked") {
      return api.lockReason === "missing_cookie"
        ? t("sourceLockedCookie") : t("sourceLockedKey");
    }
    const key = {
      available: "sourceAvailable",
      missing: "sourceMissing",
      unauthorized: "sourceUnauthorized",
      rate_limited: "sourceRateLimited",
      error: "sourceError",
    }[api.status];
    return key ? t(key) : api.status;
  };

  const availableCount = apis?.filter((a) => a.status === "available").length ?? 0;
  const hasLocked = apis?.some((a) => a.status === "locked") ?? false;

  return (
    <>
      <PanelSectionRow>
        <ButtonItem layout="below" onClick={check} disabled={checking}>
          {checking ? t("checkingSources") : apis ? t("recheckSources") : t("checkSources")}
        </ButtonItem>
      </PanelSectionRow>
      {error && (
        <PanelSectionRow>
          <div style={{ color: "#ff6b6b", fontSize: "12px" }}>{error}</div>
        </PanelSectionRow>
      )}
      {apis && (
        <PanelSectionRow>
          <div style={{ fontSize: "12px" }}>
            <div style={{ color: availableCount ? "#8bca68" : "#ff6b6b", marginBottom: "4px" }}>
              {apis.length === 0
                ? t("noSourcesEnabled")
                : t("sourcesAvailableCount", availableCount, apis.length)}
            </div>
            {apis.map((api) => {
              const style = STATUS_STYLE[api.status] || STATUS_STYLE.error;
              return (
                <div key={api.name} style={{ color: style.color }}>
                  {style.icon} {api.name}
                  <span style={{ color: "#8b929a" }}> — {statusLabel(api)}</span>
                </div>
              );
            })}
          </div>
        </PanelSectionRow>
      )}
      {hasLocked && (
        <PanelSectionRow>
          <ButtonItem layout="below" onClick={() => Navigation.Navigate(ROUTE_SETTINGS)}>
            {t("configureSources")}
          </ButtonItem>
        </PanelSectionRow>
      )}
    </>
  );
}
