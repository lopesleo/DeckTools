import { useEffect, useState } from "react";
import { toaster } from "@decky/api";
import { getMoonSteamless } from "../api";
import { setLaunchOptions } from "../fixLaunch";
import { useT } from "../i18n";
import { ActionRow } from "./ui";

const STEAMLESS_FLAG = /(?<![^ \t])--?steamless(?=[ \t]|$)/;

async function readOptions(appid: number) {
  const accountId = await SteamClient.WebChat.GetCurrentUserAccountID();
  const result = await getMoonSteamless(appid, accountId);
  if (!result.success) throw new Error("Could not read Steam launch options");
  return result;
}

export function SteamlessFix({ appid, installed }: { appid: number; installed: boolean }) {
  const t = useT();
  const [state, setState] = useState<{ ready: boolean; enabled: boolean }>();
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    let mounted = true;
    readOptions(appid)
      .then(({ ready, launchOptions }) => {
        if (mounted) setState({ ready, enabled: STEAMLESS_FLAG.test(launchOptions) });
      })
      .catch(() => {
        if (mounted) setState({ ready: false, enabled: false });
      });
    return () => { mounted = false; };
  }, [appid]);

  const toggle = async () => {
    if (!state) return;
    setBusy(true);
    try {
      const { ready, launchOptions } = await readOptions(appid);
      const enabled = !state.enabled;
      if (enabled && !ready) throw new Error("Steamless kit is unavailable");
      const options = launchOptions.trim();
      const wanted = enabled
        ? STEAMLESS_FLAG.test(options) ? options : `${options || "%command%"} --steamless`
        : options.replace(new RegExp(STEAMLESS_FLAG.source, "g"), "").trim();
      if (!setLaunchOptions(appid, wanted === "%command%" ? "" : wanted)) throw new Error();
      setState({ ready, enabled });
    } catch {
      toaster.toast({ title: t("toastError"), body: t("fixLaunchOptionsFailed"), duration: 5000 });
    } finally {
      setBusy(false);
    }
  };

  return (
    <ActionRow
      label={t("fixSteamless")}
      description={state?.enabled ? t("fixSteamlessActive")
        : state && !state.ready ? t("fixSteamlessUnavailable")
        : t("fixSteamlessDesc")}
      button={t(state?.enabled ? "fixSteamlessDisable" : "fixSteamlessEnable")}
      disabled={busy || !state || (!state.enabled && (!state.ready || !installed))}
      onClick={toggle}
      tone={state?.enabled ? "accent" : undefined}
    />
  );
}
