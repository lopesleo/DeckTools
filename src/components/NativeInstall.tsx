import { useEffect, useState } from "react";
import { Field } from "@decky/ui";
import { ActionRow, Bar } from "./ui";
import { getNativeInstallProgress } from "../api";
import { useT } from "../i18n";
import { formatBytes } from "../theme";

/**
 * The app is provisioned and Steam downloads it itself: open Steam's install
 * dialog and follow Steam's own progress from the ACF.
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
    return () => {
      alive = false;
      clearInterval(id);
    };
  }, [appid]);

  const openWizard = () => {
    try {
      SteamClient.Installs.OpenInstallWizard([appid]);
    } catch (e) {
      console.error("DeckTools: OpenInstallWizard failed", e);
    }
    setOpened(true);
  };

  if (progress?.installed) return null;
  if (progress?.found && progress.bytesToDownload > 0) {
    return (
      <Field label={t("nativeDownloading", progress.percent)} childrenLayout="below" focusable={false}>
        <Bar
          pct={progress.percent}
          caption={<span>{`${formatBytes(progress.bytesDownloaded)} / ${formatBytes(progress.bytesToDownload)}`}</span>}
        />
      </Field>
    );
  }
  return (
    <ActionRow
      label={t("nativeSteamInstall")}
      description={opened ? t("nativeOpenedHint") : t("nativeProvisioned")}
      button={t("nativeInstallButton")}
      onClick={openWizard}
      tone="accent"
    />
  );
}
