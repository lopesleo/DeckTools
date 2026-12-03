import { useEffect, useState } from "react";
import { PanelSectionRow } from "@decky/ui";
import { ActionButton } from "./ActionButton";
import { ProgressBar } from "./ProgressBar";
import { getNativeInstallProgress } from "../api";
import { useT } from "../i18n";

/**
 * Engine "steam": the app is provisioned and Steam downloads it itself.
 * Opens Steam's install dialog and shows Steam's own progress from the ACF.
 */
export function NativeInstall({ appid }: { appid: number }) {
  const t = useT();
  const [progress, setProgress] = useState<any>(null);
  const [opened, setOpened] = useState(false);

  useEffect(() => {
    let alive = true;
    const tick = async () => {
      const r = await getNativeInstallProgress(appid);
      if (alive && r?.success) setProgress(r);
    };
    tick();
    const id = setInterval(tick, 2000);
    return () => { alive = false; clearInterval(id); };
  }, [appid]);

  const openWizard = () => {
    try {
      SteamClient.Installs.OpenInstallWizard([appid]);
      setOpened(true);
    } catch (e) {
      console.error("DeckTools: OpenInstallWizard failed", e);
      setOpened(true);
    }
  };

  if (progress?.installed) {
    return (
      <PanelSectionRow>
        <div style={{ color: "#00cc00", fontSize: "12px" }}>{t("nativeInstalled")}</div>
      </PanelSectionRow>
    );
  }
  return (
    <>
      {progress?.found && progress.bytesToDownload > 0 ? (
        <PanelSectionRow>
          <ProgressBar value={progress.bytesDownloaded} max={progress.bytesToDownload}
                       label={t("nativeDownloading", progress.percent)} />
        </PanelSectionRow>
      ) : (
        <PanelSectionRow>
          <div style={{ fontSize: "12px", color: "#dcdedf" }}>
            {opened ? t("nativeOpenedHint") : t("nativeProvisioned")}
          </div>
        </PanelSectionRow>
      )}
      {!progress?.found && (
        <ActionButton label={t("nativeInstallButton")} onClick={openWizard} variant="primary" />
      )}
    </>
  );
}
