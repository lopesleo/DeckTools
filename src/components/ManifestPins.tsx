import { useEffect, useState } from "react";
import { Dropdown, Field, ToggleField } from "@decky/ui";
import { DepotPins, getManifestPins, getRuntimeInfo, setManifestPin } from "../api";
import { useT } from "../i18n";
import { Section } from "./ui";

/** slsteam-moon only: pin each depot to an archived version and lock updates. */
export function ManifestPins({ appid, toast }: { appid: number; toast: (t: string, b: string) => void }) {
  const t = useT();
  const [enabled, setEnabled] = useState(false);
  const [locked, setLocked] = useState(false);
  const [depots, setDepots] = useState<DepotPins[]>([]);

  const load = async () => {
    const r = await getManifestPins(appid);
    if (r?.success) {
      setLocked(r.locked);
      setDepots(r.depots);
    }
  };

  useEffect(() => {
    getRuntimeInfo().then((info) => {
      if (info?.success && info.flavor === "slsteam-moon") {
        setEnabled(true);
        load();
      }
    });
  }, [appid]);

  const apply = async (depot: number, gid: string, lock: boolean) => {
    const r = await setManifestPin(appid, depot, gid, lock);
    if (r?.success) {
      setLocked(r.locked);
      setDepots(r.depots);
    } else toast(t("toastError"), r?.error || "");
  };

  if (!enabled || !depots.some((d) => d.versions.length > 1 || d.pinned)) return null;
  const anyPinned = depots.some((d) => d.pinned);
  return (
    <Section title={t("versionPins")}>
      {depots.map((d) => (
        <Field key={d.depot} label={`${t("depot")} ${d.depot}`} childrenContainerWidth="fixed">
          <Dropdown
            selectedOption={d.pinned}
            rgOptions={[
              { data: "", label: t("pinLatest") },
              ...d.versions.map((gid) => ({ data: gid, label: gid })),
            ]}
            onChange={(opt: any) => apply(d.depot, opt.data, locked)}
          />
        </Field>
      ))}
      {anyPinned && (
        <ToggleField
          label={t("lockUpdates")}
          description={t("lockUpdatesDesc")}
          checked={locked}
          onChange={(on: boolean) => {
            const first = depots.find((d) => d.pinned);
            if (first) apply(first.depot, first.pinned, on);
          }}
        />
      )}
    </Section>
  );
}
