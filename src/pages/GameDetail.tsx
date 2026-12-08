import { useCallback, useEffect, useState } from "react";
import { ConfirmModal, Field, Navigation, showModal, Tabs, TextField, ToggleField } from "@decky/ui";
import { toaster } from "@decky/api";
import {
  addFakeAppId,
  addGameDlcs,
  addGameToken,
  applyLinuxNativeFix,
  cancelDownload,
  checkAchievementsStatus,
  checkFakeAppIdStatus,
  checkGameDlcsStatus,
  checkGameTokenStatus,
  checkGameUpdate,
  downloadSlscheevo,
  fetchAppName,
  generateAchievements,
  getDownloadStatus,
  getGameInstallPath,
  getGenerateStatus,
  getInstalledFixes,
  getSlscheevoDownloadStatus,
  hasLuatoolsForApp,
  reconfigureSlssteam,
  removeFakeAppId,
  removeGameDlcs,
  removeGameToken,
  repairAppmanifest,
  startDownload,
  uninstallGameFull,
} from "../api";
import { formatDownloadError, useT } from "../i18n";
import { SourceAvailability } from "../components/SourceAvailability";
import { ProtonDbBadge } from "../components/ProtonDbBadge";
import { NativeInstall } from "../components/NativeInstall";
import { SlscheevoLogin } from "../components/SlscheevoLogin";
import { SteamlessFix } from "../components/SteamlessFix";
import { ManifestPins } from "../components/ManifestPins";
import { ActionRow, Badge, Bar, HeroHeader, InfoRow, Page, Section } from "../components/ui";
import { downloadPercent, isActive, statusLabel } from "../downloadUi";
import { formatBytes, formatSpeed } from "../theme";
import { ROUTE_GAME_FIXES } from "../routes";

interface InstalledFix {
  date: string;
  fixType: string;
  filesCount: number;
}

export function GameDetail({ appid }: { appid: number }) {
  const t = useT();
  const [tab, setTab] = useState("overview");
  const [gameName, setGameName] = useState(`App ${appid}`);
  const [hasLua, setHasLua] = useState(false);
  const [installPath, setInstallPath] = useState("");
  const [gameSize, setGameSize] = useState(0);
  const [downloadState, setDownloadState] = useState<any>(null);
  const [updateStatus, setUpdateStatus] = useState<string | null>(null);
  const [fakeAppId, setFakeAppId] = useState(false);
  const [fakeIdValue, setFakeIdValue] = useState("480");
  const [hasToken, setHasToken] = useState(false);
  const [hasDlcs, setHasDlcs] = useState(false);
  const [dlcCount, setDlcCount] = useState(0);
  const [installedFixes, setInstalledFixes] = useState<InstalledFix[]>([]);
  const [removeCompatdata, setRemoveCompatdata] = useState(false);
  const [achievementStatus, setAchievementStatus] = useState("");
  const [achievementGenState, setAchievementGenState] = useState<any>(null);
  const [busy, setBusy] = useState("");

  const toast = (title: string, body?: string, duration = 3000) =>
    toaster.toast({ title, body: body || gameName, duration });

  const loadAchievements = useCallback(async () => {
    const r = await checkAchievementsStatus(appid);
    if (r.success) {
      setAchievementStatus(r.status);
    }
    return r;
  }, [appid]);

  useEffect(() => {
    (async () => {
      const name = await fetchAppName(appid);
      if (name.success && name.name) setGameName(name.name);

      const lua = await hasLuatoolsForApp(appid);
      if (lua.success) setHasLua(lua.exists);

      const path = await getGameInstallPath(appid);
      if (path.success) {
        setInstallPath(path.installPath || "");
        if (path.sizeOnDisk) setGameSize(path.sizeOnDisk);
      }

      const [fake, token, dlcs, dl, fixes] = await Promise.all([
        checkFakeAppIdStatus(appid),
        checkGameTokenStatus(appid),
        checkGameDlcsStatus(appid),
        getDownloadStatus(appid),
        getInstalledFixes(),
      ]);
      if (fake.success) setFakeAppId(fake.exists);
      if (token.success) setHasToken(token.exists);
      if (dlcs.success) {
        setHasDlcs(dlcs.exists);
        if (dlcs.count) setDlcCount(dlcs.count);
      }
      if (dl.success && dl.state && Object.keys(dl.state).length > 0) setDownloadState(dl.state);
      if (fixes.success && fixes.fixes) {
        setInstalledFixes(
          fixes.fixes
            .filter((f: any) => f.appid === appid)
            .map((f: any) => ({ date: f.date, fixType: f.fixType, filesCount: f.filesCount || 0 })),
        );
      }
      await loadAchievements();
    })();
  }, [appid]);

  // Poll the manifest download while it runs.
  useEffect(() => {
    if (!isActive(downloadState?.status)) return;
    const id = setInterval(async () => {
      const r = await getDownloadStatus(appid);
      if (!(r.success && r.state)) return;
      setDownloadState(r.state);
      if (r.state.status === "done") {
        setHasLua(true);
        setUpdateStatus(null);
        toast(t("nativeProvisioned"));
      } else if (r.state.status === "failed") {
        toast(t("toastDownloadFailed"), formatDownloadError(t, r.state.error, "") || gameName, 5000);
      }
    }, 1000);
    return () => clearInterval(id);
  }, [downloadState?.status, appid]);

  // Poll achievement generation.
  useEffect(() => {
    if (achievementStatus !== "generating") return;
    const id = setInterval(async () => {
      const r = await getGenerateStatus(appid);
      if (!(r.success && r.state)) return;
      setAchievementGenState(r.state);
      if (r.state.status === "done") {
        setAchievementStatus("generated");
        toast(t("toastAchievementsGenerated"));
      } else if (r.state.status === "error") {
        setAchievementStatus("ready");
        toast(t("toastAchievementsFailed"), r.state.error || gameName, 5000);
      }
    }, 1500);
    return () => clearInterval(id);
  }, [achievementStatus, appid]);

  const handleDownload = async () => {
    const r = await startDownload(appid);
    if (r.success) {
      setDownloadState({ status: "queued", bytesRead: 0, totalBytes: 0 });
      toast(t("toastDownloadStarted"), gameName, 2000);
    } else {
      toast(t("toastError"), r.error || t("failedToStartDownload"), 4000);
    }
  };

  const handleCancel = async () => {
    await cancelDownload(appid);
    setDownloadState((prev: any) => ({ ...prev, status: "cancelled" }));
  };

  const handleCheckUpdate = async () => {
    setUpdateStatus("checking");
    const r = await checkGameUpdate(appid);
    if (!r.success) {
      setUpdateStatus(null);
      toast(t("toastUpdateCheckFailed"), r.error || "", 4000);
    } else if (r.updateAvailable) {
      setUpdateStatus("available");
      toast(t("toastUpdateAvailable"), t("toastDepotsChanged", (r.changes || []).length), 5000);
    } else {
      setUpdateStatus("uptodate");
      toast(t("toastUpToDate"), t("toastIsUpToDate", gameName));
    }
  };

  const handleToggleFakeAppId = async () => {
    if (fakeAppId) {
      await removeFakeAppId(appid);
      setFakeAppId(false);
      toast(t("toastFakeAppIdRemoved"));
      return;
    }
    const id = parseInt(fakeIdValue, 10) || 480;
    const r = await addFakeAppId(appid, id);
    if (r.success) {
      setFakeAppId(true);
      toast(t("toastFakeAppIdAdded", id));
    } else {
      toast(t("toastError"), r.message || r.error || "", 4000);
    }
  };

  const handleToggleToken = async () => {
    if (hasToken) {
      await removeGameToken(appid);
      setHasToken(false);
      toast(t("toastTokenRemoved"));
      return;
    }
    const r = await addGameToken(appid);
    if (r.success) {
      setHasToken(true);
      toast(t("toastTokenAdded"));
    } else {
      toast(t("toastError"), r.message || r.error || "", 4000);
    }
  };

  const handleToggleDlcs = async () => {
    if (hasDlcs) {
      await removeGameDlcs(appid);
      setHasDlcs(false);
      setDlcCount(0);
      toast(t("toastDlcsRemoved"));
      return;
    }
    setBusy("dlcs");
    const r = await addGameDlcs(appid);
    setBusy("");
    if (!r.success) {
      toast(t("toastError"), r.message || r.error || "", 4000);
    } else if (r.skipped) {
      toast(t("toastDlcsNoneFound"), gameName, 4000);
    } else {
      setHasDlcs(true);
      if (r.count) setDlcCount(r.count);
      toast(t("toastDlcsAdded", r.count || 0));
    }
  };

  const handleNativeFix = async () => {
    if (!installPath) return toast(t("toastError"), t("installPathNotFound"), 4000);
    const r = await applyLinuxNativeFix(installPath);
    if (r.success) toast(t("toastNativeFixApplied", r.count || 0));
    else toast(t("toastError"), r.error || "", 4000);
  };

  const runBusy = async (key: string, action: () => Promise<any>, okTitle: string) => {
    setBusy(key);
    const r = await action();
    setBusy("");
    if (r.success) toast(okTitle);
    else toast(t("toastError"), r.error || "", 4000);
  };

  const handleGenerateAchievements = async () => {
    const r = await generateAchievements(appid);
    if (r.success) {
      setAchievementStatus("generating");
      setAchievementGenState({ status: "running", progress: "" });
    } else {
      toast(t("toastError"), r.error || t("toastAchievementsFailed"), 4000);
    }
  };

  const handleDownloadSlscheevo = async () => {
    setBusy("slscheevo");
    const r = await downloadSlscheevo();
    if (!r.success) {
      setBusy("");
      return toast(t("toastError"), r.error || "", 4000);
    }
    const poll = setInterval(async () => {
      const s = await getSlscheevoDownloadStatus();
      const st = s?.state?.status;
      if (st === "done") {
        clearInterval(poll);
        setBusy("");
        const a = await loadAchievements();
        if (!a.success) setAchievementStatus("not_configured");
        toast(t("toastSlscheevoInstalled"));
      } else if (st === "error") {
        clearInterval(poll);
        setBusy("");
        toast(t("toastSlscheevoDownloadFailed"), s.state.error || "", 5000);
      }
    }, 1000);
    setTimeout(() => {
      clearInterval(poll);
      setBusy("");
    }, 120000);
  };

  const doUninstall = async () => {
    setBusy("uninstall");
    const r = await uninstallGameFull(appid, removeCompatdata);
    setBusy("");
    if (!r.success) return toast(t("toastError"), r.error || t("failedToCheck"), 5000);
    const errors = r.errors || [];
    if (errors.length > 0) toast(t("toastUninstalled"), t("uninstallWarnings", errors.join(", ")), 5000);
    else if (!(r.removed || []).includes("game_files")) toast(t("toastUninstalled"), t("configRemoved"));
    else toast(t("toastUninstalled"), t("gameFullyUninstalled"));
    setTimeout(() => Navigation.NavigateBack(), 1500);
  };

  const confirmUninstall = () =>
    showModal(
      <ConfirmModal
        strTitle={t("fullUninstall")}
        strDescription={`${t("uninstallWillRemove")} ${[
          t("uninstallItemFiles"),
          t("uninstallItemLua"),
          t("uninstallItemManifest"),
          t("uninstallItemDepots"),
          t("uninstallItemSteamConfig"),
          ...(removeCompatdata ? [t("deleteCompatdata")] : []),
        ].join(", ")}.`}
        strOKButtonText={t("fullUninstall")}
        strCancelButtonText={t("cancel")}
        bDestructiveWarning
        onOK={doUninstall}
      />,
    );

  const downloading = isActive(downloadState?.status);
  const pct = downloadPercent(downloadState);
  const state = hasLua ? (installPath ? "installed" : "manifestOnly") : "notInstalled";

  const sourceLines =
    Array.isArray(downloadState?.sources) &&
    downloadState.sources.map((s: any) => {
      const why =
        s.status === "unauthorized"
          ? t("sourceUnauthorized")
          : s.status === "locked"
            ? s.error === "missing_cookie"
              ? t("sourceLockedCookie")
              : t("sourceLockedKey")
            : s.status === "daily_limit" || s.status === "quota_exhausted"
              ? t("sourceDailyLimit")
              : s.status === "rate_limited"
                ? t("sourceRateLimited")
                : s.status === "error"
                  ? s.error
                  : "";
      const mark = s.status === "ok" ? "✓" : s.status === "missing" ? "—" : "✕";
      return `${mark} ${s.name}${why ? ` (${why})` : ""}`;
    });

  // ---- Overview -----------------------------------------------------------
  const overview = (
    <Page>
      <HeroHeader
        appid={appid}
        title={gameName}
        subtitle={`AppID ${appid}`}
        badges={
          <>
            <Badge tone={state === "installed" ? "ok" : state === "manifestOnly" ? "warn" : "neutral"}>{t(state)}</Badge>
            {gameSize > 0 && <Badge>{formatBytes(gameSize)}</Badge>}
            {downloading && <Badge tone="accent">{statusLabel(t, downloadState.status)}</Badge>}
            {installedFixes.length > 0 && <Badge tone="accent">{t("fixesInstalledCount", installedFixes.length)}</Badge>}
            <ProtonDbBadge appid={appid} />
          </>
        }
      />
      {installPath && (
        <Section>
          {tab === "overview" && <SteamlessFix key={appid} appid={appid} installed />}
          <InfoRow label={t("installFolder")} description={installPath} />
        </Section>
      )}
      <Section title={t("secManifest")}>
        {downloading ? (
          <>
            <Field
              label={`${statusLabel(t, downloadState.status)}${downloadState.currentApi ? ` · ${downloadState.currentApi}` : ""}`}
              description={
                <>
                  {sourceLines && sourceLines.map((l: string) => <div key={l}>{l}</div>)}
                  {Array.isArray(downloadState.contributors) && downloadState.contributors.length > 0 && (
                    <div>{t("mergedFrom", downloadState.contributors.join(", "))}</div>
                  )}
                </>
              }
              childrenLayout="below"
              focusable={false}
            >
              {pct !== null && (
                <Bar
                  pct={pct}
                  caption={
                    <>
                      <span>{`${formatBytes(downloadState.bytesRead || 0)} / ${formatBytes(downloadState.totalBytes)}`}</span>
                      <span>{downloadState.speed > 0 ? formatSpeed(downloadState.speed) : `${pct}%`}</span>
                    </>
                  }
                />
              )}
            </Field>
            <ActionRow label={t("cancelDownload")} button={t("cancel")} onClick={handleCancel} tone="danger" />
          </>
        ) : (
          <>
            <ActionRow
              label={t("secManifest")}
              description={hasLua ? t("manifestRowOn") : t("manifestRowOff")}
              button={hasLua ? t("redownloadManifest") : t("downloadManifest")}
              onClick={handleDownload}
              tone={hasLua ? undefined : "accent"}
            />
            {hasLua && (
              <ActionRow
                label={t("updatesRow")}
                description={
                  updateStatus === "available"
                    ? t("redownloadDesc")
                    : updateStatus === "uptodate"
                      ? t("upToDate")
                      : t("updatesRowDesc")
                }
                button={
                  updateStatus === "checking" ? t("checking") : updateStatus === "available" ? t("updateNow") : t("checkNow")
                }
                onClick={updateStatus === "available" ? handleDownload : handleCheckUpdate}
                disabled={updateStatus === "checking"}
                tone={updateStatus === "available" ? "accent" : undefined}
              />
            )}
          </>
        )}
        {downloadState?.status === "failed" && (
          <InfoRow label={t("downloadFailed")} description={formatDownloadError(t, downloadState.error)} />
        )}
        {!downloading && <SourceAvailability appid={appid} />}
      </Section>
      {hasLua && !downloading && state !== "installed" && (
        <Section title={t("nativeSteamInstall")}>
          <NativeInstall appid={appid} />
        </Section>
      )}
    </Page>
  );

  // ---- Fixes --------------------------------------------------------------
  const fixes = (
    <Page>
      <Section title={t("fixes")}>
        {tab === "fixes" && <SteamlessFix key={appid} appid={appid} installed={!!installPath} />}
        {installedFixes.map((f, i) => (
          <InfoRow
            key={i}
            label={f.fixType}
            description={`${f.date}${f.filesCount > 0 ? ` · ${t("fixFilesCount", f.filesCount)}` : ""}`}
          />
        ))}
        <ActionRow
          label={t("openFixes")}
          description={installedFixes.length ? t("fixesInstalledCount", installedFixes.length) : t("openFixesDesc")}
          button={t("open")}
          onClick={() => Navigation.Navigate(`${ROUTE_GAME_FIXES}/${appid}`)}
          tone="accent"
        />
      </Section>
      <Section title={t("gameTools")}>
        <ActionRow
          label={t("applyLinuxNativeFix")}
          description={installPath ? t("applyLinuxNativeFixDesc") : t("installPathNotFound")}
          button={t("apply")}
          onClick={handleNativeFix}
          disabled={!installPath}
        />
      </Section>
    </Page>
  );

  // ---- Achievements -------------------------------------------------------
  const achievements = (
    <Page>
      <Section title={t("achievements")}>
        {achievementStatus === "not_installed" && (
          <ActionRow
            label="SLScheevo"
            description={t("achievementStatusNotInstalled")}
            button={busy === "slscheevo" ? t("downloadingSlscheevo") : t("downloadSlscheevo")}
            onClick={handleDownloadSlscheevo}
            disabled={busy === "slscheevo"}
            tone="accent"
          />
        )}
        {achievementStatus === "not_configured" && (
          <SlscheevoLogin key={appid} appid={appid} onComplete={loadAchievements} />
        )}
        {achievementStatus === "generating" && (
          <InfoRow label={t("achievementStatusGenerating")} description={achievementGenState?.progress || ""} />
        )}
        {(achievementStatus === "generated" || achievementStatus === "ready") && (
          <ActionRow
            label={t("generateAchievements")}
            description={achievementStatus === "generated" ? t("achievementStatusGenerated") : t("achievementStatusReady")}
            button={achievementStatus === "generated" ? t("regenerate") : t("generate")}
            onClick={handleGenerateAchievements}
          />
        )}
      </Section>
    </Page>
  );

  // ---- Advanced -----------------------------------------------------------
  const advanced = (
    <Page>
      <Section title="SLSsteam">
        <ToggleField
          label="FakeAppId"
          description={t("fakeAppIdDesc", fakeIdValue || "480")}
          checked={fakeAppId}
          onChange={handleToggleFakeAppId}
        />
        {!fakeAppId && (
          <TextField
            label={t("fakeAppIdValue")}
            value={fakeIdValue}
            mustBeNumeric
            onChange={(e: any) => setFakeIdValue(e?.target?.value ?? "480")}
          />
        )}
        <ToggleField label={t("tokenRow")} description={t("tokenDesc")} checked={hasToken} onChange={handleToggleToken} />
        <ToggleField
          label="DLC"
          description={busy === "dlcs" ? t("fetchingDlcs") : hasDlcs && dlcCount > 0 ? t("dlcsDescCount", dlcCount) : t("dlcsDesc")}
          checked={hasDlcs}
          disabled={busy === "dlcs"}
          onChange={handleToggleDlcs}
        />
      </Section>
      {hasLua && <ManifestPins appid={appid} toast={(title, body) => toast(title, body)} />}
      <Section title={t("maintenance")}>
        <ActionRow
          label={t("reconfigureSls")}
          description={t("reconfigureSlsDesc")}
          button={busy === "sls_reconfig" ? t("reconfiguringSls") : t("run")}
          onClick={() => runBusy("sls_reconfig", () => reconfigureSlssteam(appid), t("toastSlsReconfigured"))}
          disabled={busy === "sls_reconfig"}
        />
        <ActionRow
          label={t("repairAppmanifest")}
          description={t("regeneratesAcf")}
          button={busy === "acf" ? t("repairingAcf") : t("repair")}
          onClick={() => runBusy("acf", () => repairAppmanifest(appid), t("toastAcfRepaired"))}
          disabled={busy === "acf"}
        />
      </Section>
      <Section title={t("dangerZone")}>
        <ToggleField
          label={t("removeProtonPrefix")}
          description={t("deleteCompatdata")}
          checked={removeCompatdata}
          onChange={setRemoveCompatdata}
        />
        <ActionRow
          label={t("fullUninstall")}
          description={t("uninstallDesc")}
          button={busy === "uninstall" ? t("uninstalling") : t("uninstall")}
          onClick={confirmUninstall}
          disabled={busy === "uninstall"}
          tone="danger"
        />
      </Section>
    </Page>
  );

  return (
    // overflow: clip, not hidden: the tab sliding in from the right must not
    // make Steam scroll the whole window sideways (it shifts the top bar too).
    <div style={{ marginTop: "40px", height: "calc(100% - 40px)", background: "#0e141b", overflow: "clip" }}>
      <Tabs
        activeTab={tab}
        onShowTab={setTab}
        autoFocusContents
        tabs={[
          { id: "overview", title: t("tabOverview"), content: overview },
          { id: "fixes", title: t("fixes"), content: fixes },
          { id: "achievements", title: t("achievements"), content: achievements },
          { id: "advanced", title: t("advancedOptions"), content: advanced },
        ]}
      />
    </div>
  );
}
