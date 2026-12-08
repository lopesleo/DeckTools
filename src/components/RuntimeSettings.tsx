import { useEffect, useRef, useState } from "react";
import { ConfirmModal, Navigation, showModal } from "@decky/ui";
import { ActionRow, Badge, Banner, InfoRow } from "./ui";
import {
  getRuntimeInfo,
  getRuntimeMigrationStatus,
  refreshRuntimePatterns,
  RuntimeInfo,
  startRuntimeMigration,
} from "../api";
import { useT } from "../i18n";
import { ROUTE_SETTINGS } from "../routes";

const BUSY = ["queued", "downloading", "preparing", "installing", "rolling_back"];

type Problem = "missing" | "wired" | "flatpakBuild" | "flatpakAudit" | null;

/** What stops slsteam-moon from running in this Steam, if anything. */
function problemOf(info: RuntimeInfo): Problem {
  if (info.flavor === "none") return "missing";
  if (info.flavor === "enter-the-wired") return "wired";
  if (info.steamFlatpak && info.flatpak?.buildSupportsFlatpak === false) return "flatpakBuild";
  if (info.steamFlatpak && !info.flatpak?.auditSet) return "flatpakAudit";
  return null;
}

/**
 * State of the SLSsteam runtime. `compact` is the banner at the top of the
 * game list: it only shows up when something needs fixing and points to the
 * settings. The full version lives in the settings and carries the actions.
 */
export function RuntimeSettings({
  toast,
  compact = false,
}: {
  toast: (title: string, body: string) => void;
  compact?: boolean;
}) {
  const t = useT();
  const [info, setInfo] = useState<RuntimeInfo | null>(null);
  const [migration, setMigration] = useState<any>(null);
  const [refreshing, setRefreshing] = useState(false);
  const poll = useRef<any>(null);

  const refresh = async () => {
    const r = await getRuntimeInfo();
    if (r?.success) setInfo(r);
    const m = await getRuntimeMigrationStatus();
    if (m?.success) setMigration(m);
    return m;
  };

  const watch = () => {
    if (poll.current) clearInterval(poll.current);
    poll.current = setInterval(async () => {
      const m = await refresh();
      const status = m?.state?.status;
      if (status && !BUSY.includes(status)) {
        clearInterval(poll.current);
        poll.current = null;
        if (status === "done") {
          toast(t("migration_done"), m.state.flatpak ? t("runtimeReenter") : t("migrationRestart"));
        } else if (status === "failed") {
          toast(t("toastError"), t("migrationFailed", m.state.error || ""));
        }
      }
    }, 1500);
  };

  useEffect(() => {
    refresh().then((m) => {
      if (BUSY.includes(m?.state?.status)) watch();
    });
    return () => {
      if (poll.current) clearInterval(poll.current);
    };
  }, []);

  const migrate = (title: string, body: string) =>
    showModal(
      <ConfirmModal
        strTitle={title}
        strDescription={body}
        strOKButtonText={t("migrationConfirm")}
        strCancelButtonText={t("cancel")}
        onOK={async () => {
          const r = await startRuntimeMigration();
          if (r?.success) {
            setMigration((m: any) => ({ ...m, state: { status: "queued" } }));
            watch();
          } else {
            toast(t("toastError"), t("migrationFailed", r?.error || ""));
          }
        }}
      />,
    );

  const doRefreshPatterns = async () => {
    setRefreshing(true);
    const r = await refreshRuntimePatterns();
    setRefreshing(false);
    if (r?.success) toast(t("patternsRefreshed"), t("migrationRestart"));
    else toast(t("toastError"), t("patternsRefreshFailed"));
  };

  if (!info) return null;
  const status = migration?.state?.status;
  const busy = BUSY.includes(status);
  const problem = problemOf(info);
  const appId = info.flatpak?.appId || "Steam";

  if (busy) {
    return <Banner tone="accent" title={t(`migration_${status}`)}>{t("runtimeBusyBody")}</Banner>;
  }

  const openSettings = { label: t("runtimeOpenSettings"), onClick: () => Navigation.Navigate(ROUTE_SETTINGS) };
  const banners: Record<Exclude<Problem, null>, JSX.Element> = {
    missing: (
      <Banner
        tone="danger"
        title={t("runtimeMissing")}
        action={compact ? openSettings : { label: t("installMoon"), onClick: () => migrate(t("installMoon"), t("installMoonWarning")) }}
      >
        {t("runtimeMissingBody")}
      </Banner>
    ),
    wired: (
      <Banner
        tone="warn"
        title={t("runtimeNeedsMoon")}
        action={compact ? openSettings : { label: t("migrateToMoon"), onClick: () => migrate(t("migrateToMoon"), t("migrateToMoonWarning")) }}
      >
        {t("runtimeNeedsMoonBody")}
      </Banner>
    ),
    flatpakAudit: (
      <Banner
        tone="warn"
        title={t("runtimeFlatpakAudit")}
        action={compact ? openSettings : { label: t("runtimeFlatpakSetUp"), onClick: () => migrate(t("runtimeFlatpakSetUp"), t("installMoonWarning")) }}
      >
        {t("runtimeFlatpakAuditBody", appId)}
      </Banner>
    ),
    flatpakBuild: (
      <Banner tone="warn" title={t("runtimeFlatpakBuild")}>
        {t("runtimeFlatpakBuildBody")}
      </Banner>
    ),
  };

  if (compact) return problem ? banners[problem] : null;

  return (
    <>
      <InfoRow
        label="Runtime"
        description={problem ? undefined : info.steamFlatpak ? t("runtimeReadyFlatpak", appId) : t("runtimeReady")}
      >
        <span style={{ display: "inline-flex", gap: "6px", flexWrap: "wrap", justifyContent: "flex-end" }}>
          <Badge tone={problem ? "warn" : "ok"}>{t(`runtime_${info.flavor.split("-").join("_")}`)}</Badge>
          {migration?.tag && <Badge>{migration.tag}</Badge>}
          {info.steamFlatpak && <Badge tone="accent">Flatpak</Badge>}
        </span>
      </InfoRow>
      {problem && banners[problem]}
      {status === "done" && migration?.state?.flatpak && <Banner tone="warn" title={t("runtimeReenter")} />}
      {info.steamFlatpak && info.flavor === "slsteam-moon" && (
        <ActionRow
          label={t("refreshPatterns")}
          description={t("refreshPatternsDesc")}
          button={refreshing ? t("patternsRefreshing") : t("run")}
          onClick={doRefreshPatterns}
          disabled={refreshing}
        />
      )}
    </>
  );
}
