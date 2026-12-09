import { useEffect, useRef, useState } from "react";
import { ButtonItem, Navigation, PanelSection, PanelSectionRow, TextField } from "@decky/ui";
import { toaster } from "@decky/api";
import { cancelDownload, getActiveDownloads, getDownloadStatus, startDownload } from "../api";
import { formatDownloadError, useT } from "../i18n";
import { Meter, Note, ScrollPage } from "../components/ui";
import { downloadPercent, statusLabel, TERMINAL } from "../downloadUi";
import { C, formatBytes } from "../theme";

const toast = (title: string, body?: string, duration = 3000) => toaster.toast({ title, body: body || "", duration });

/** Manifest downloads: the ones running now, plus a manual AppID field. */
export function Downloads() {
  const t = useT();
  const [downloads, setDownloads] = useState<Record<number, any>>({});
  const [manualAppId, setManualAppId] = useState("");
  const tracked = useRef<Set<number>>(new Set());

  useEffect(() => {
    const tick = async () => {
      const r = await getActiveDownloads();
      for (const id of Object.keys(r?.downloads || {})) tracked.current.add(parseInt(id, 10));
      const next: Record<number, any> = {};
      for (const appid of tracked.current) {
        const s = await getDownloadStatus(appid);
        if (s.success && s.state && Object.keys(s.state).length) next[appid] = s.state;
      }
      setDownloads(next);
    };
    tick();
    const id = setInterval(tick, 1500);
    return () => clearInterval(id);
  }, []);

  const handleManualDownload = async () => {
    const appid = parseInt(manualAppId, 10);
    if (!appid) return toast(t("toastError"), t("enterValidAppId"));
    const r = await startDownload(appid);
    if (!r.success) return toast(t("toastError"), r.error || t("downloadFailed"), 4000);
    tracked.current.add(appid);
    setDownloads((d) => ({ ...d, [appid]: { status: "queued" } }));
    setManualAppId("");
    toast(t("toastDownloadStarted"), `AppID ${appid}`, 2000);
  };

  const entries = Object.entries(downloads);
  return (
    <ScrollPage>
      <PanelSection title={t("activeDownloads")}>
        {entries.length === 0 && <Note>{t("noActiveDownloads")}</Note>}
        {entries.map(([id, st]) => {
          const appid = parseInt(id, 10);
          const pct = downloadPercent(st);
          const running = !TERMINAL.includes(st.status);
          return (
            <div key={appid}>
              <Note tone={st.status === "failed" ? "danger" : st.status === "done" ? "ok" : undefined}>
                <span style={{ color: C.text }}>AppID {appid}</span> · {statusLabel(t, st.status)}
                {st.currentApi && ` · ${st.currentApi}`}
                {st.status === "failed" && st.error && <div>{formatDownloadError(t, st.error)}</div>}
              </Note>
              {pct !== null && (
                <Meter
                  pct={pct}
                  caption={<span>{`${formatBytes(st.bytesRead || 0)} / ${formatBytes(st.totalBytes)} · ${pct}%`}</span>}
                />
              )}
              {running && (
                <PanelSectionRow>
                  <ButtonItem layout="below" onClick={() => cancelDownload(appid)}>
                    {t("cancel")}
                  </ButtonItem>
                </PanelSectionRow>
              )}
            </div>
          );
        })}
      </PanelSection>
      <PanelSection title={t("manualDownload")}>
        <PanelSectionRow>
          <TextField label="AppID" value={manualAppId} onChange={(e: any) => setManualAppId(e?.target?.value ?? "")} />
        </PanelSectionRow>
        <PanelSectionRow>
          <ButtonItem layout="below" onClick={handleManualDownload}>
            {t("downloadManifest")}
          </ButtonItem>
        </PanelSectionRow>
      </PanelSection>
      <PanelSection>
        <ButtonItem layout="below" onClick={() => Navigation.NavigateBack()}>
          {t("back")}
        </ButtonItem>
      </PanelSection>
    </ScrollPage>
  );
}
