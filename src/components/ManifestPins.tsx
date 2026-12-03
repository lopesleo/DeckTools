import { useEffect, useState } from "react";
import { Dropdown, PanelSection, PanelSectionRow, ToggleField } from "@decky/ui";
import { DepotPins, getManifestPins, getRuntimeInfo, setManifestPin } from "../api";
import { useT } from "../i18n";

/** slsteam-moon only: pin each depot to an archived version and lock updates. */
export function ManifestPins({ appid, toast }: { appid: number; toast: (t: string, b: string) => void }) {
  const t = useT();
  const [enabled, setEnabled] = useState(false);
  const [locked, setLocked] = useState(false);
  const [depots, setDepots] = useState<DepotPins[]>([]);

  const load = async () => {
    const r = await getManifestPins(appid);
    if (r?.success) { setLocked(r.locked); setDepots(r.depots); }
  };

  useEffect(() => {
    getRuntimeInfo().then((info) => {
      if (info?.success && info.flavor === "slsteam-moon") { setEnabled(true); load(); }
    });
  }, [appid]);

  const apply = async (depot: number, gid: string, lock: boolean) => {
    const r = await setManifestPin(appid, depot, gid, lock);
    if (r?.success) { setLocked(r.locked); setDepots(r.depots); }
    else toast(t("toastError"), r?.error || "");
  };

  if (!enabled || !depots.some((d) => d.versions.length > 1 || d.pinned)) return null;
  const anyPinned = depots.some((d) => d.pinned);
  return (
    <PanelSection title={t("versionPins")}>
      {depots.map((d) => (
        <PanelSectionRow key={d.depot}>
          <Dropdown
            strDefaultLabel={`${t("depot")} ${d.depot}`}
            selectedOption={d.pinned}
            rgOptions={[
              { data: "", label: `${t("depot")} ${d.depot}: ${t("pinLatest")}` },
              ...d.versions.map((gid) => ({ data: gid, label: `${t("depot")} ${d.depot}: ${gid}` })),
            ]}
            onChange={(opt: any) => apply(d.depot, opt.data, locked)}
          />
        </PanelSectionRow>
      ))}
      {anyPinned && (
        <PanelSectionRow>
          <ToggleField
            label={t("lockUpdates")}
            description={t("lockUpdatesDesc")}
            checked={locked}
            onChange={(on: boolean) => {
              const first = depots.find((d) => d.pinned);
              if (first) apply(first.depot, first.pinned, on);
            }}
          />
        </PanelSectionRow>
      )}
    </PanelSection>
  );
}
