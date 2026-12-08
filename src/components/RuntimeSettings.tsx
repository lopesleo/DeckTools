import { useEffect, useRef, useState } from "react";
import { ConfirmModal, PanelSectionRow, showModal, ToggleField } from "@decky/ui";
import { ActionButton } from "./ActionButton";
import {
  getRuntimeInfo,
  getRuntimeMigrationStatus,
  RuntimeInfo,
  setDownloadEngine,
  startRuntimeMigration,
  startRuntimeRevert,
} from "../api";
import { useT } from "../i18n";

const BUSY = ["queued", "downloading", "preparing", "installing", "rolling_back", "reverting"];

/**
 * The installed SLSsteam runtime, the opt-in switch to slsteam-moon (and back),
 * and on slsteam-moon the Steam download engine.
 */
export function RuntimeSettings({ toast }: { toast: (title: string, body: string) => void }) {
  const t = useT();
  const [info, setInfo] = useState<RuntimeInfo | null>(null);
  const [migration, setMigration] = useState<any>(null);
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
        if (status === "done" || status === "reverted") toast(t(`migration_${status}`), t("migrationRestart"));
        else if (status === "failed") toast(t("toastError"), t("migrationFailed", m.state.error || ""));
      }
    }, 1500);
  };

  useEffect(() => {
    refresh().then((m) => { if (BUSY.includes(m?.state?.status)) watch(); });
    return () => { if (poll.current) clearInterval(poll.current); };
  }, []);

  const confirm = (title: string, body: string, action: () => Promise<any>) =>
    showModal(
      <ConfirmModal
        strTitle={title}
        strDescription={body}
        strOKButtonText={t("migrationConfirm")}
        strCancelButtonText={t("cancel")}
        onOK={async () => {
          const r = await action();
          if (r?.success) watch();
          else toast(t("toastError"), t("migrationFailed", r?.error || ""));
        }}
      />,
    );

  if (!info) return null;
  const status = migration?.state?.status;
  const busy = BUSY.includes(status);
  return (
    <>
      <PanelSectionRow>
        <div style={{ fontSize: "12px", color: "#8b929a" }}>
          {t("runtimeFlavor", t(`runtime_${info.flavor.split("-").join("_")}`))}
          {migration?.tag ? ` (${migration.tag})` : ""}
        </div>
      </PanelSectionRow>
      {busy && (
        <PanelSectionRow>
          <div style={{ fontSize: "12px", color: "#dcdedf" }}>{t(`migration_${status}`)}</div>
        </PanelSectionRow>
      )}
      {info.steamFlatpak && info.flavor !== "slsteam-moon" && (
        <PanelSectionRow>
          <div style={{ fontSize: "12px", color: "#8b929a" }}>{t("moonFlatpakUnsupported")}</div>
        </PanelSectionRow>
      )}
      {info.flavor === "enter-the-wired" && !info.steamFlatpak && !busy && (
        <ActionButton
          label={t("migrateToMoon")}
          onClick={() => confirm(t("migrateToMoon"), t("migrateToMoonWarning"), startRuntimeMigration)}
        />
      )}
      {info.flavor === "none" && !info.steamFlatpak && !busy && (
        <ActionButton
          label={t("installMoon")}
          onClick={() => confirm(t("installMoon"), t("installMoonWarning"), startRuntimeMigration)}
        />
      )}
      {info.flavor === "slsteam-moon" && migration?.migrated && !busy && (
        <ActionButton
          label={t("revertRuntime")}
          onClick={() => confirm(t("revertRuntime"), t("revertRuntimeWarning"), startRuntimeRevert)}
        />
      )}
      {info.supportsNativeDownload && (
        <PanelSectionRow>
          <ToggleField
            label={t("nativeEngine")}
            description={t("nativeEngineDesc")}
            checked={info.engineSetting === "steam"}
            onChange={async (on: boolean) => {
              const r = await setDownloadEngine(on ? "steam" : "ddm");
              if (!r?.success) toast(t("toastError"), r?.error || "");
              refresh();
            }}
          />
        </PanelSectionRow>
      )}
    </>
  );
}
