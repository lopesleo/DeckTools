import { useEffect, useState } from "react";
import { PanelSectionRow, ToggleField } from "@decky/ui";
import { getRuntimeInfo, setDownloadEngine, RuntimeInfo } from "../api";
import { useT } from "../i18n";

/** Which SLSsteam runtime is installed, and (slsteam-moon only) the Steam download engine. */
export function RuntimeSettings({ toast }: { toast: (title: string, body: string) => void }) {
  const t = useT();
  const [info, setInfo] = useState<RuntimeInfo | null>(null);

  const refresh = () => getRuntimeInfo().then((r) => { if (r?.success) setInfo(r); });
  useEffect(() => { refresh(); }, []);

  if (!info) return null;
  return (
    <>
      <PanelSectionRow>
        <div style={{ fontSize: "12px", color: "#8b929a" }}>
          {t("runtimeFlavor", t(`runtime_${info.flavor.split("-").join("_")}`))}
        </div>
      </PanelSectionRow>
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
