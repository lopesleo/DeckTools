import { useState } from "react";
import { Navigation } from "@decky/ui";
import { checkApisForApp, SourceAvailability as Availability } from "../api";
import { useT } from "../i18n";
import { ROUTE_SETTINGS } from "../routes";
import { ActionRow, Badge, InfoRow } from "./ui";
import { Tone } from "../theme";

const STATUS_TONE: Record<string, Tone> = {
  available: "ok",
  missing: "neutral",
  locked: "warn",
  unauthorized: "danger",
  rate_limited: "warn",
  error: "danger",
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
      return api.lockReason === "missing_cookie" ? t("sourceLockedCookie") : t("sourceLockedKey");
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
  const summary = error
    ? error
    : apis === null
      ? t("sourcesCheckDesc")
      : apis.length === 0
        ? t("noSourcesEnabled")
        : t("sourcesAvailableCount", availableCount, apis.length);

  return (
    <>
      <ActionRow
        label={t("sources")}
        description={summary}
        button={checking ? t("checkingSources") : apis ? t("recheckSources") : t("checkSources")}
        onClick={check}
        disabled={checking}
      />
      {apis?.map((api) => (
        <InfoRow key={api.name} label={api.name}>
          <Badge tone={STATUS_TONE[api.status] || "danger"}>{statusLabel(api)}</Badge>
        </InfoRow>
      ))}
      {hasLocked && (
        <ActionRow
          label={t("configureSources")}
          button={t("settings")}
          onClick={() => Navigation.Navigate(ROUTE_SETTINGS)}
        />
      )}
    </>
  );
}
