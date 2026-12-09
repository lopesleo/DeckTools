import { useEffect, useState } from "react";
import { DialogButton, Focusable } from "@decky/ui";
import { checkPluginUpdate } from "../api";
import { useT } from "../i18n";
import { InfoRow, Section } from "./ui";

let dismissedVersion: string | undefined;

export function PluginUpdateNotice() {
  const t = useT();
  const [update, setUpdate] = useState<Awaited<ReturnType<typeof checkPluginUpdate>>>();

  useEffect(() => {
    let mounted = true;
    const check = async () => {
      try {
        const result = await checkPluginUpdate();
        if (mounted) setUpdate(result);
      } catch {
        // Connectivity can recover while the quick menu stays open.
      }
    };
    void check();
    const interval = setInterval(check, 5 * 60_000);
    return () => {
      mounted = false;
      clearInterval(interval);
    };
  }, []);

  if (!update?.success || !update.available || dismissedVersion === update.latest) return null;
  return (
    <Section>
      <InfoRow label={t("pluginUpdateAvailable")} description={t("pluginUpdateVersions", update.installed, update.latest)} />
      <Focusable style={{ display: "flex", gap: 8 }}>
        <DialogButton onClick={() => SteamClient.WebChat.OpenURLInClient(update.releaseUrl, 0, false)}>
          {t("pluginUpdateRelease")}
        </DialogButton>
        <DialogButton onClick={() => {
          dismissedVersion = update.latest;
          setUpdate(undefined);
        }}>
          {t("pluginUpdateLater")}
        </DialogButton>
      </Focusable>
    </Section>
  );
}
