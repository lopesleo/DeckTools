import { ReactNode, useCallback, useEffect, useRef, useState } from "react";
import { ButtonItem, DialogButton, Focusable, Navigation, PanelSection, PanelSectionRow, TextField } from "@decky/ui";
import { toaster } from "@decky/api";
import { FaCog, FaDownload, FaPowerOff, FaTools } from "react-icons/fa";
import { GameCard, GameInfo } from "../components/GameCard";
import { RuntimeSettings } from "../components/RuntimeSettings";
import { HubcapReminder } from "../components/HubcapReminder";
import { PluginUpdateNotice } from "../components/PluginUpdateNotice";
import { Badge, Banner, Meter, Note } from "../components/ui";
import {
  checkAllAchievementsStatus,
  checkSlscheevoInstalled,
  detectStoreAppid,
  generateAllAchievements,
  getActiveDownloads,
  getDownloadStatus,
  getGameNotices,
  getInstalledLuaScripts,
  getSyncAllStatus,
  restartSteam,
  searchMorrenus,
  startDownload,
} from "../api";
import { ROUTE_DOWNLOADS, ROUTE_FIX_CATALOG, ROUTE_GAME_DETAIL, ROUTE_SETTINGS } from "../routes";
import { formatDownloadError, useT } from "../i18n";
import { downloadPercent, statusLabel, TERMINAL } from "../downloadUi";
import { C, formatBytes, formatSpeed } from "../theme";
import { artFor, loadArt } from "../art";

interface SearchResult {
  appid: number;
  name: string;
}

const toast = (title: string, body?: string, duration = 3000) => toaster.toast({ title, body: body || "", duration });

function NavButton({ icon, label, onClick }: { icon: ReactNode; label: string; onClick: () => void }) {
  return (
    <DialogButton
      onClick={onClick}
      style={{
        minWidth: 0,
        height: "40px",
        padding: "0 8px",
        display: "flex",
        alignItems: "center",
        justifyContent: "flex-start",
        gap: "8px",
        fontSize: "12px",
        lineHeight: "14px",
        textAlign: "left",
      }}
    >
      <span style={{ display: "flex", flexShrink: 0, fontSize: "14px", opacity: 0.85 }}>{icon}</span>
      <span style={{ overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>{label}</span>
    </DialogButton>
  );
}

export function GameList() {
  const t = useT();
  const [games, setGames] = useState<GameInfo[]>([]);
  const [loading, setLoading] = useState(true);
  const [filter, setFilter] = useState("");
  const [sortMode, setSortMode] = useState<"name" | "appid">("name");

  const [addAppId, setAddAppId] = useState("");
  const [gameInfo, setGameInfo] = useState<any>(null);
  const [notices, setNotices] = useState<string[]>([]);
  const [message, setMessage] = useState<{ text: string; tone: "ok" | "danger" | "accent" } | null>(null);
  const [active, setActive] = useState<{ appid: number; state: any } | null>(null);
  const pollRef = useRef<ReturnType<typeof setInterval> | null>(null);
  const noticeTimer = useRef<ReturnType<typeof setTimeout> | null>(null);

  const [query, setQuery] = useState("");
  const [results, setResults] = useState<SearchResult[]>([]);
  const [searching, setSearching] = useState(false);
  const [showAll, setShowAll] = useState(false);

  const [slscheevoReady, setSlscheevoReady] = useState(false);
  const [syncState, setSyncState] = useState<any>(null);
  const syncPollRef = useRef<ReturnType<typeof setInterval> | null>(null);

  const loadGames = useCallback(async () => {
    try {
      const r = await getInstalledLuaScripts();
      const list: GameInfo[] = (r.success && r.scripts ? r.scripts : []).map((s: any) => ({
        appid: s.appid,
        name: s.gameName || `App ${s.appid}`,
        hasLua: true,
        isDisabled: s.isDisabled,
        hasGameFiles: s.hasGameFiles,
      }));
      if (list.length) {
        try {
          const ach = await checkAllAchievementsStatus(list.map((g) => g.appid));
          if (ach.success && ach.map) list.forEach((g) => (g.hasAchievements = !!ach.map[g.appid]));
        } catch {}
      }
      await loadArt(list.map((g) => g.appid));
      setGames(list);
    } catch (err) {
      console.error("DeckTools: game list load error", err);
    } finally {
      setLoading(false);
    }
  }, []);

  const stopPolling = () => {
    if (pollRef.current) clearInterval(pollRef.current);
    pollRef.current = null;
  };

  const watchDownload = useCallback(
    (appid: number) => {
      stopPolling();
      setActive({ appid, state: { status: "queued" } });
      pollRef.current = setInterval(async () => {
        try {
          const r = await getDownloadStatus(appid);
          if (!(r.success && r.state)) return;
          const st = r.state;
          if (!TERMINAL.includes(st.status)) {
            setActive({ appid, state: st });
            return;
          }
          stopPolling();
          setActive(null);
          if (st.status === "done") {
            setMessage({ text: t("nativeProvisioned"), tone: "ok" });
            loadGames();
          } else if (st.status === "failed") {
            setMessage({ text: formatDownloadError(t, st.error), tone: "danger" });
          } else {
            setMessage({ text: t("downloadCancelled"), tone: "accent" });
          }
          setTimeout(() => setMessage(null), 8000);
        } catch {}
      }, 500);
    },
    [loadGames, t],
  );

  useEffect(() => {
    loadGames();
    checkSlscheevoInstalled()
      .then((r) => r.success && r.installed && setSlscheevoReady(true))
      .catch(() => {});

    const detectAppId = async () => {
      try {
        const r = await detectStoreAppid();
        if (r.success && r.appid) return setAddAppId(String(r.appid));
      } catch {}
      const match = (window.location.pathname || "").match(/\/library\/app\/(\d+)/);
      if (match) setAddAppId(match[1]);
    };
    detectAppId();
    const onVisibility = () => {
      if (document.visibilityState !== "visible") return;
      detectAppId();
      loadGames();
    };
    document.addEventListener("visibilitychange", onVisibility);

    getActiveDownloads()
      .then((r) => {
        const ids = Object.keys(r?.downloads || {});
        if (ids.length) watchDownload(parseInt(ids[0], 10));
      })
      .catch(() => {});

    return () => {
      document.removeEventListener("visibilitychange", onVisibility);
      stopPolling();
      if (syncPollRef.current) clearInterval(syncPollRef.current);
    };
  }, [loadGames, watchDownload]);

  // Store info and DRM / launcher notices for the typed AppID (debounced).
  useEffect(() => {
    if (noticeTimer.current) clearTimeout(noticeTimer.current);
    const id = parseInt(addAppId.trim(), 10);
    if (!id || id <= 0) {
      setNotices([]);
      setGameInfo(null);
      return;
    }
    noticeTimer.current = setTimeout(async () => {
      try {
        const r = await getGameNotices(id);
        setGameInfo(r.success ? r.info || null : null);
        setNotices(
          (r.success ? r.notices || [] : []).map((n: string) =>
            n === "denuvo"
              ? t("drmDenuvo")
              : n.startsWith("drm:")
                ? t("drmOther")
                : n.startsWith("launcher:")
                  ? t("launcherRequired").replace("{0}", n.slice(9))
                  : n,
          ),
        );
      } catch {}
    }, 600);
  }, [addAppId]);

  const handleAddGame = async () => {
    const id = parseInt(addAppId.trim(), 10);
    if (!id || id <= 0) return setMessage({ text: t("invalidAppId"), tone: "danger" });
    setMessage(null);
    const r = await startDownload(id);
    if (!r.success) return setMessage({ text: r.error || t("downloadFailed"), tone: "danger" });
    setAddAppId("");
    watchDownload(id);
  };

  const handleSearch = async () => {
    if (query.trim().length < 2) return setMessage({ text: t("enterAtLeast2Chars"), tone: "danger" });
    setSearching(true);
    setResults([]);
    setShowAll(false);
    try {
      const r = await searchMorrenus(query.trim());
      if (!r.success) setMessage({ text: r.error || t("searchFailed"), tone: "danger" });
      else if (!(r.results || []).length) setMessage({ text: t("noGamesFound"), tone: "accent" });
      else setResults(r.results);
    } catch (err: any) {
      setMessage({ text: `${t("error")}: ${err?.message || String(err)}`, tone: "danger" });
    } finally {
      setSearching(false);
    }
  };

  const handleSyncAll = async () => {
    const appids = games.filter((g) => g.hasGameFiles).map((g) => g.appid);
    if (!appids.length) return;
    const r = await generateAllAchievements(appids);
    if (!r.success) return toast(t("toastSyncFailed"), r.error || "");
    setSyncState({ status: "running", done: 0, total: appids.length });
    syncPollRef.current = setInterval(async () => {
      try {
        const s = await getSyncAllStatus();
        if (!(s.success && s.state)) return;
        setSyncState(s.state);
        if (s.state.status === "done") {
          if (syncPollRef.current) clearInterval(syncPollRef.current);
          syncPollRef.current = null;
          toast(t("toastSyncComplete"));
          loadGames();
          setTimeout(() => setSyncState(null), 3000);
        }
      } catch {}
    }, 2000);
  };

  const needle = filter.trim().toLowerCase();
  const shown = games
    .filter((g) => !needle || g.name.toLowerCase().includes(needle) || String(g.appid).includes(needle))
    .sort((a, b) => (sortMode === "appid" ? a.appid - b.appid : a.name.localeCompare(b.name)));

  const pct = downloadPercent(active?.state);

  return (
    <>
      <RuntimeSettings compact toast={(title, body) => toast(title, body, 6000)} />
      <HubcapReminder />
      <PluginUpdateNotice />

      <PanelSection>
        <PanelSectionRow>
          <Focusable style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: "6px" }}>
            <NavButton icon={<FaDownload />} label={t("navDownloads")} onClick={() => Navigation.Navigate(ROUTE_DOWNLOADS)} />
            <NavButton icon={<FaTools />} label={t("navFixes")} onClick={() => Navigation.Navigate(ROUTE_FIX_CATALOG)} />
            <NavButton icon={<FaCog />} label={t("settings")} onClick={() => Navigation.Navigate(ROUTE_SETTINGS)} />
            <NavButton icon={<FaPowerOff />} label={t("restartSteam")} onClick={() => restartSteam()} />
          </Focusable>
        </PanelSectionRow>
      </PanelSection>

      <PanelSection title={t("addGame")}>
        <PanelSectionRow>
          <TextField label={t("steamAppId")} value={addAppId} onChange={(e: any) => setAddAppId(e?.target?.value ?? "")} />
        </PanelSectionRow>
        {gameInfo && (
          <Note>
            {gameInfo.name && <div style={{ fontSize: "13px", fontWeight: 600, color: "#fff" }}>{gameInfo.name}</div>}
            {gameInfo.developer && <div>{gameInfo.developer}</div>}
            <div style={{ display: "flex", gap: "4px", flexWrap: "wrap", marginTop: "4px" }}>
              {gameInfo.platforms?.linux && <Badge tone="ok">Linux</Badge>}
              {gameInfo.platforms?.windows && <Badge>Windows</Badge>}
              {gameInfo.sizeBytes > 0 && <Badge>{formatBytes(gameInfo.sizeBytes)}</Badge>}
              {gameInfo.achievements > 0 && <Badge>★ {gameInfo.achievements}</Badge>}
              {gameInfo.hasPtBR && <Badge>PT-BR</Badge>}
              {gameInfo.metacritic != null && (
                <Badge tone={gameInfo.metacritic >= 75 ? "ok" : gameInfo.metacritic >= 50 ? "warn" : "danger"}>
                  MC {gameInfo.metacritic}
                </Badge>
              )}
            </div>
            {gameInfo.achievements > 0 && !slscheevoReady && (
              <div style={{ color: C.warn, marginTop: "4px" }}>{t("slscheevoHint")}</div>
            )}
          </Note>
        )}
        {notices.length > 0 && (
          <Banner tone="warn" title={t("gameNoticesTitle")}>
            {notices.map((n, i) => (
              <div key={i}>▸ {n}</div>
            ))}
          </Banner>
        )}
        <PanelSectionRow>
          <ButtonItem layout="below" onClick={handleAddGame} disabled={!!active}>
            {t("downloadManifest")}
          </ButtonItem>
        </PanelSectionRow>
        {active && (
          <>
            <Note tone="accent">
              {statusLabel(t, active.state.status)} · AppID {active.appid}
              {active.state.currentApi && ` · ${active.state.currentApi}`}
            </Note>
            {pct !== null && (
              <Meter
                pct={pct}
                caption={
                  <>
                    <span>{`${formatBytes(active.state.bytesRead || 0)} / ${formatBytes(active.state.totalBytes)}`}</span>
                    {active.state.speed > 0 && <span>{formatSpeed(active.state.speed)}</span>}
                  </>
                }
              />
            )}
          </>
        )}
        {message && <Note tone={message.tone}>{message.text}</Note>}

        <PanelSectionRow>
          <TextField label={t("searchByName")} value={query} onChange={(e: any) => setQuery(e?.target?.value ?? "")} />
        </PanelSectionRow>
        <PanelSectionRow>
          <ButtonItem layout="below" onClick={handleSearch} disabled={searching}>
            {searching ? t("searching") : t("searchMorrenus")}
          </ButtonItem>
        </PanelSectionRow>
        {results.slice(0, showAll ? 15 : 5).map((r) => (
          <PanelSectionRow key={r.appid}>
            <ButtonItem
              layout="below"
              description={`AppID ${r.appid}`}
              onClick={() => {
                setAddAppId(String(r.appid));
                setResults([]);
                setQuery("");
              }}
            >
              {r.name}
            </ButtonItem>
          </PanelSectionRow>
        ))}
        {results.length > 5 && !showAll && (
          <PanelSectionRow>
            <ButtonItem layout="below" onClick={() => setShowAll(true)}>
              {t("showMoreResults")} (+{Math.min(results.length, 15) - 5})
            </ButtonItem>
          </PanelSectionRow>
        )}
      </PanelSection>

      <PanelSection title={`${t("myGames")} · ${games.length}`}>
        {games.length > 6 && (
          <PanelSectionRow>
            <TextField label={t("filterGames")} value={filter} onChange={(e: any) => setFilter(e?.target?.value ?? "")} />
          </PanelSectionRow>
        )}
        {games.length > 1 && (
          <PanelSectionRow>
            <ButtonItem layout="below" onClick={() => setSortMode((m) => (m === "name" ? "appid" : "name"))}>
              {t("sort")}: {sortMode === "name" ? "A-Z" : "AppID"}
            </ButtonItem>
          </PanelSectionRow>
        )}
        {loading ? (
          <Note>{t("loadingGames")}</Note>
        ) : shown.length === 0 ? (
          <Note>{filter ? t("noGamesMatch") : t("noGamesYet")}</Note>
        ) : (
          shown.map((g) => (
            <GameCard
              key={g.appid}
              game={active?.appid === g.appid ? { ...g, downloadStatus: active.state.status } : g}
              art={artFor(g.appid)}
              onClick={(appid) => Navigation.Navigate(`${ROUTE_GAME_DETAIL}/${appid}`)}
            />
          ))
        )}
        {slscheevoReady && games.some((g) => g.hasGameFiles) && (
          <PanelSectionRow>
            <ButtonItem layout="below" onClick={handleSyncAll} disabled={syncState?.status === "running"}>
              {syncState?.status === "running"
                ? t("syncingAchievements", syncState.done || 0, syncState.total || 0)
                : t("syncAllAchievements")}
            </ButtonItem>
          </PanelSectionRow>
        )}
      </PanelSection>
    </>
  );
}
