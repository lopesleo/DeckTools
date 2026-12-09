import { useEffect, useMemo, useState } from "react";
import { ConfirmModal, DialogButton, Focusable, PanelSection, PanelSectionRow, showModal } from "@decky/ui";
import { toaster } from "@decky/api";
import {
  addFakeAppId,
  applyCatalogFix,
  applyGameFix,
  CatalogFix,
  cancelApplyFix,
  checkFakeAppIdStatus,
  checkForFixes,
  fetchAppName,
  getApplyFixStatus,
  getGameInstallPath,
  getInstalledFixes,
  getProtonStatus,
  OnlineFixResult,
  ProtonStatus,
  removeFakeAppId,
  resolveOnlineFix,
  unfixGame,
  verifyGameFiles,
} from "../api";
import { FixCard } from "../components/FixCard";
import { ProgressBar } from "../components/ProgressBar";
import { signInToLuaTools } from "../components/LuaToolsAccount";
import { applyFixLaunchOptions, clearFixLaunchOptions } from "../fixLaunch";
import { useT } from "../i18n";
import { catalogFixLabel, watchRevert } from "../fixUi";
import { ScrollPage } from "../components/ui";

// Fix types written to the fix log; "applied" marks compare against them.
const TYPE_GENERIC = "Generic Fix";
const TYPE_ONLINE = "Online Fix (Unsteam)";
const TYPE_MIRROR = "Online Fix (mirror)";
const SPACEWAR_ID = 480;

interface InstalledFix {
  date: string;
  fixType: string;
  filesCount: number;
}

const gridStyle = {
  display: "grid",
  gridTemplateColumns: "repeat(auto-fit, minmax(260px, 1fr))",
  gap: "10px",
  padding: "0 16px",
};

/**
 * Every fix for one game, as cards (after luatools-moon's Fixes menu): the
 * lua.tools/Ryuu catalogue by category, the luatools.work generic and online
 * fixes, the no-login online-fix mirror, Spacewar, and undoing it all.
 */
export function GameFixes({ appid }: { appid: number }) {
  const t = useT();
  const [gameName, setGameName] = useState(`Game ${appid}`);
  const [installPath, setInstallPath] = useState("");
  const [fixes, setFixes] = useState<any>(null);
  const [checking, setChecking] = useState(false);
  const [mirror, setMirror] = useState<OnlineFixResult | null>(null);
  const [mirrorChecking, setMirrorChecking] = useState(false);
  const [protonStatus, setProtonStatus] = useState<ProtonStatus | null>(null);
  const [fixStatus, setFixStatus] = useState<any>(null);
  const [installedFixes, setInstalledFixes] = useState<InstalledFix[]>([]);
  const [spacewar, setSpacewar] = useState(false);
  const [category, setCategory] = useState("");
  const [busy, setBusy] = useState("");

  const toast = (title: string, body?: string, duration = 3000) =>
    toaster.toast({ title, body: body || gameName, duration });

  const loadInstalledFixes = async () => {
    const result = await getInstalledFixes();
    if (result.success && result.fixes) {
      setInstalledFixes(
        result.fixes
          .filter((f: any) => f.appid === appid)
          .map((f: any) => ({ date: f.date, fixType: f.fixType, filesCount: f.filesCount || 0 })),
      );
    }
  };

  const checkFixes = async (name: string) => {
    setChecking(true);
    setMirrorChecking(true);
    const [result] = await Promise.all([
      checkForFixes(appid),
      resolveOnlineFix(appid, name).then((r) => setMirror(r)).finally(() => setMirrorChecking(false)),
      getProtonStatus(appid).then((p) => { if (p?.success) setProtonStatus(p); }),
    ]);
    setChecking(false);
    if (result.success) setFixes(result);
    else toast(t("toastError"), result.error || t("failedToCheck"), 4000);
  };

  useEffect(() => {
    (async () => {
      let name = gameName;
      const nameResult = await fetchAppName(appid);
      if (nameResult.success && nameResult.name) {
        name = nameResult.name;
        setGameName(name);
      }
      const pathResult = await getGameInstallPath(appid);
      if (pathResult.success) setInstallPath(pathResult.installPath || "");
      const fake = await checkFakeAppIdStatus(appid);
      if (fake.success) setSpacewar(fake.exists);
      await loadInstalledFixes();
      const status = await getApplyFixStatus(appid);
      if (status.success && status.state?.status) setFixStatus(status.state);
      await checkFixes(name);
    })();
  }, [appid]);

  const inProgress = !!fixStatus && !["done", "failed", "cancelled"].includes(fixStatus.status);

  // Poll an applying fix until it ends.
  useEffect(() => {
    if (!inProgress) return;
    const interval = setInterval(async () => {
      const status = await getApplyFixStatus(appid);
      if (!status.success || !status.state) return;
      setFixStatus(status.state);
      if (status.state.status === "done") {
        toast(t("fixAppliedToast"), gameName);
        loadInstalledFixes();
        const outcome = await applyFixLaunchOptions(appid);
        if (outcome === "applied") toast(t("fixLaunchOptionsSet"), gameName, 5000);
        else if (outcome === "failed") toast(t("toastError"), t("fixLaunchOptionsFailed"), 5000);
      } else if (status.state.status === "failed") {
        handleFixError(status.state.errorCode || "", status.state.source || "", status.state.error);
      }
    }, 700);
    return () => clearInterval(interval);
  }, [inProgress, appid]);

  const handleFixError = (code: string, source: string, detail?: string) => {
    if (code === "authentication" && source === "luatools") {
      toast(t("fixNeedsLuaTools"), gameName, 5000);
      signInToLuaTools(t, (title, body) => toast(title, body), () => toast(t("fixTryAgain"), gameName));
    } else if (code === "authentication" && source === "ryuu") {
      toast(t("toastError"), t("fixNeedsRyuu"), 6000);
    } else if (code) {
      toast(t("toastError"), t(`fixErr_${code}`), 5000);
    } else {
      toast(t("toastError"), detail || "", 5000);
    }
  };

  const requireInstalled = () => {
    if (installPath) return true;
    toast(t("toastError"), t("fixErr_not_installed"), 4000);
    return false;
  };

  const applyUrl = async (url: string, fixType: string) => {
    if (!requireInstalled()) return;
    const result = await applyGameFix(appid, url, installPath, fixType, gameName);
    if (result.success) setFixStatus({ status: "queued" });
    else toast(t("toastError"), result.error || "", 4000);
  };

  const applyCatalog = async (fix: CatalogFix) => {
    if (!requireInstalled()) return;
    const result = await applyCatalogFix(appid, fix.source, fix.id, catalogFixLabel(t, fix), gameName);
    if (result.success) setFixStatus({ status: "queued" });
    else handleFixError(result.errorCode || "download_unavailable", fix.source);
  };

  const toggleSpacewar = async () => {
    if (spacewar) {
      const r = await removeFakeAppId(appid);
      if (r.success) {
        setSpacewar(false);
        toast(t("spacewarOff"), gameName);
      }
    } else {
      const r = await addFakeAppId(appid, SPACEWAR_ID);
      if (r.success) {
        setSpacewar(true);
        toast(t("spacewarOn"), gameName, 5000);
      } else toast(t("toastError"), r.error || "", 4000);
    }
  };

  const doRemoveFix = async (fixDate?: string) => {
    setBusy("unfix");
    const result = await unfixGame(appid, installPath, fixDate || "");
    if (!result.success) {
      setBusy("");
      toast(t("toastError"), result.error || "", 4000);
      return;
    }
    const remaining = fixDate ? installedFixes.length - 1 : 0;
    watchRevert(appid, gameName, t, async () => {
      setBusy("");
      await loadInstalledFixes();
      if (remaining > 0) await applyFixLaunchOptions(appid);
      else if (await clearFixLaunchOptions(appid)) toast(t("fixLaunchOptionsCleared"), gameName);
    });
  };

  const removeFix = (fixDate?: string) =>
    showModal(
      <ConfirmModal
        strTitle={t("fixRevertConfirmTitle", gameName)}
        strDescription={t("fixRevertConfirmBody", gameName)}
        strOKButtonText={t("fixRevertButton")}
        onOK={() => doRemoveFix(fixDate)}
      />,
    );

  const verify = () => {
    if (verifyGameFiles(appid)) toast(t("verifyStarted"), gameName, 5000);
    else toast(t("toastError"), t("verifyFailed"), 4000);
  };

  const catalog: CatalogFix[] = fixes?.catalog ?? [];
  const categories = useMemo(() => {
    const seen: string[] = [];
    for (const fix of catalog) if (!seen.includes(fix.category)) seen.push(fix.category);
    return seen;
  }, [fixes]);
  const activeCategory = categories.includes(category) ? category : categories[0] || "";
  const isApplied = (type: string) => installedFixes.some((f) => f.fixType === type);
  const nativeWarning = protonStatus?.needsForcedProton;

  const statusLabel = (() => {
    if (!fixStatus) return "";
    if (fixStatus.status === "downloading") return t("statusDownloading");
    if (fixStatus.status === "extracting") return t("extracting");
    if (fixStatus.status === "queued") return t("statusQueued");
    return fixStatus.status;
  })();

  const lookupStatus = (busyNow: boolean, available: boolean) =>
    busyNow ? t("checking") : available ? "" : t("fixNotAvailable");

  return (
    <ScrollPage>
      <PanelSection title={`${t("fixes")} · ${gameName}`}>
        <PanelSectionRow>
          <div style={{ fontSize: "12px", color: "#8b929a" }}>
            AppID {appid}
            {!installPath && ` · ${t("fixErr_not_installed")}`}
          </div>
        </PanelSectionRow>
        {nativeWarning && (
          <PanelSectionRow>
            <div style={{ color: "#ffaa00", fontSize: "12px" }}>{t("fixNeedsProton")}</div>
          </PanelSectionRow>
        )}
        {inProgress && (
          <>
            <PanelSectionRow>
              <ProgressBar value={fixStatus.bytesRead || 0} max={fixStatus.totalBytes || 1} label={statusLabel} />
            </PanelSectionRow>
            <PanelSectionRow>
              <DialogButton onClick={async () => { await cancelApplyFix(appid); setFixStatus({ status: "cancelled" }); }}>
                {t("cancelFix")}
              </DialogButton>
            </PanelSectionRow>
          </>
        )}
      </PanelSection>

      <Focusable style={gridStyle}>
        {/* lua.tools + Ryuu catalogue */}
        <FixCard
          title={t("fixCardCatalog")}
          description={t("fixCardCatalogDesc")}
          status={checking ? t("checking") : catalog.length ? "" : t("fixNotAvailable")}
        >
          {categories.length > 1 && (
            <Focusable style={{ display: "flex", flexWrap: "wrap", gap: "6px" }}>
              {categories.map((cat) => (
                <DialogButton
                  key={cat}
                  onClick={() => setCategory(cat)}
                  style={{
                    width: "auto", minWidth: 0, padding: "4px 10px", fontSize: "12px",
                    opacity: cat === activeCategory ? 1 : 0.6,
                    border: cat === activeCategory ? "1px solid #1a9fff" : undefined,
                  }}
                >
                  {t(`fixCat_${cat}`)}
                </DialogButton>
              ))}
            </Focusable>
          )}
          {catalog
            .filter((fix) => fix.category === activeCategory)
            .map((fix) => (
              <DialogButton
                key={`${fix.source}:${fix.id}`}
                onClick={() => applyCatalog(fix)}
                disabled={inProgress || !installPath}
                style={{ textAlign: "left", padding: "6px 10px", minWidth: 0 }}
              >
                <div style={{ fontSize: "13px" }}>
                  {t("apply")} · {fix.source === "luatools" ? "lua.tools" : "Ryuu"}
                  {fix.title ? ` · ${fix.title}` : ""}
                  {fix.size ? ` (${fix.size})` : ""}
                </div>
                {fix.description && (
                  <div style={{ fontSize: "11px", opacity: 0.7, whiteSpace: "normal" }}>{fix.description}</div>
                )}
              </DialogButton>
            ))}
        </FixCard>

        <FixCard
          title={t("fixCardGeneric")}
          description={t("fixCardGenericDesc")}
          status={lookupStatus(checking, !!fixes?.genericFix?.available)}
          applied={isApplied(TYPE_GENERIC)}
          appliedLabel={t("applied")}
          disabled={inProgress || !installPath || !fixes?.genericFix?.available}
          onClick={() => applyUrl(fixes.genericFix.url, TYPE_GENERIC)}
        />

        <FixCard
          title={t("fixCardOnline")}
          description={t("fixCardOnlineDesc")}
          status={lookupStatus(checking, !!fixes?.onlineFix?.available)}
          applied={isApplied(TYPE_ONLINE)}
          appliedLabel={t("applied")}
          disabled={inProgress || !installPath || !fixes?.onlineFix?.available}
          onClick={() => applyUrl(fixes.onlineFix.url, TYPE_ONLINE)}
        />

        <FixCard
          title={t("fixCardMirror")}
          description={t("fixCardMirrorDesc")}
          status={
            mirrorChecking ? t("checking")
              : mirror?.found ? mirror.name || ""
              : mirror && !mirror.success ? t("fixMirrorUnavailable")
              : t("fixNotAvailable")
          }
          applied={isApplied(TYPE_MIRROR)}
          appliedLabel={t("applied")}
          disabled={inProgress || !installPath || !mirror?.found}
          onClick={() => mirror?.url && applyUrl(mirror.url, TYPE_MIRROR)}
        />

        <FixCard
          title={t("fixCardSpacewar")}
          description={t("fixCardSpacewarDesc")}
          status={spacewar ? t("fixSpacewarActive") : ""}
          statusColor="#5ba32b"
          onClick={toggleSpacewar}
        />

        <FixCard
          title={t("fixCardUnfix")}
          description={installedFixes.length ? t("fixCardUnfixDesc") : t("fixNoneInstalled")}
        >
          {installedFixes.map((fix) => (
            <DialogButton
              key={fix.date}
              onClick={() => removeFix(fix.date)}
              disabled={busy === "unfix"}
              style={{ textAlign: "left", padding: "6px 10px", minWidth: 0 }}
            >
              <div style={{ fontSize: "13px", color: "#ff6b6b" }}>{t("removeFix")} · {fix.fixType}</div>
              <div style={{ fontSize: "11px", opacity: 0.7 }}>
                {t("fixApplied", fix.date)} · {t("fixFiles", fix.filesCount)}
              </div>
            </DialogButton>
          ))}
          {installedFixes.length > 1 && (
            <DialogButton onClick={() => removeFix()} disabled={busy === "unfix"}>
              <span style={{ color: "#ff6b6b" }}>{t("removeAllFixes")}</span>
            </DialogButton>
          )}
          <DialogButton onClick={verify} disabled={!installPath}>{t("verifyGameFiles")}</DialogButton>
        </FixCard>
      </Focusable>
    </ScrollPage>
  );
}
