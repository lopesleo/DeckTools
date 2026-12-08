import { useEffect, useMemo, useState } from "react";
import {
  ConfirmModal,
  DialogButton,
  Focusable,
  ModalRoot,
  Navigation,
  PanelSection,
  PanelSectionRow,
  showModal,
  TextField,
  ToggleField,
} from "@decky/ui";
import { toaster } from "@decky/api";
import {
  applyCatalogFix,
  FixListingGame,
  FixTag,
  getFixListings,
  getGameInstallPath,
  getInstalledFixes,
  getInstalledLuaScripts,
  getLuaToolsGameFixes,
  installFixManifest,
  LuaToolsGameFix,
  unfixGame,
} from "../api";
import { signInToLuaTools } from "../components/LuaToolsAccount";
import { ROUTE_DOWNLOADS, ROUTE_GAME_FIXES } from "../routes";
import { useT } from "../i18n";
import { catalogFixLabel, watchRevert } from "../fixUi";
import { ScrollPage } from "../components/ui";

const PAGE_SIZE = 24;

type T = (key: string, ...args: any[]) => string;

const pill = (active: boolean, color?: string) => ({
  width: "auto",
  minWidth: 0,
  padding: "4px 10px",
  fontSize: "12px",
  opacity: active ? 1 : 0.6,
  border: active ? "1px solid #1a9fff" : undefined,
  borderBottom: color ? `2px solid ${color}` : undefined,
});

function TagChip({ tag }: { tag: FixTag }) {
  return (
    <span
      style={{
        fontSize: "10px",
        padding: "1px 6px",
        borderRadius: "8px",
        background: tag.color || "#3d4450",
        color: "#fff",
        whiteSpace: "nowrap",
      }}
    >
      {tag.name}
    </span>
  );
}

/**
 * One game in the catalog grid. The colors are set here, not left to
 * DialogButton: its default is a light fill that turned the cards white with
 * unreadable grey text. Focus gets its own ring so it stays obvious.
 */
function CatalogCard({ game, added, tags, onOpen, t }: {
  game: FixListingGame;
  added: boolean;
  tags: FixTag[];
  onOpen: () => void;
  t: T;
}) {
  const [focused, setFocused] = useState(false);
  return (
    <DialogButton
      onClick={onOpen}
      onGamepadFocus={() => setFocused(true)}
      onGamepadBlur={() => setFocused(false)}
      style={{
        padding: 0,
        minWidth: 0,
        overflow: "hidden",
        textAlign: "left",
        display: "block",
        background: focused ? "#2a3644" : "#1b222c",
        color: "#dcdedf",
        borderRadius: "6px",
        boxShadow: focused ? "0 0 0 2px #dcdedf" : "none",
        transform: focused ? "scale(1.02)" : "none",
        transition: "transform 120ms ease, background 120ms ease",
      }}
    >
      <div style={{ position: "relative", width: "100%", aspectRatio: "460 / 215", background: "#23262e" }}>
        {game.image && (
          <img
            src={game.image}
            loading="lazy"
            style={{ position: "absolute", inset: 0, width: "100%", height: "100%", objectFit: "cover", display: "block" }}
          />
        )}
      </div>
      <div style={{ padding: "6px 8px 8px" }}>
        <div style={{ fontSize: "13px", fontWeight: 600, whiteSpace: "nowrap", overflow: "hidden", textOverflow: "ellipsis" }}>
          {game.name}
        </div>
        <div style={{ display: "flex", gap: "4px", flexWrap: "wrap", marginTop: "4px", alignItems: "center" }}>
          <span style={{ fontSize: "11px", color: "#8b929a" }}>{t("fixCatalogFixCount", game.fixCount)}</span>
          {added && <span style={{ fontSize: "11px", color: "#5ba32b" }}>· {t("fixCatalogAdded")}</span>}
          {tags.map((tag) => <TagChip key={tag.id} tag={tag} />)}
        </div>
      </div>
    </DialogButton>
  );
}

function formatDate(iso: string): string {
  const d = new Date(iso);
  return isNaN(d.getTime()) ? "" : d.toLocaleDateString(undefined, { day: "numeric", month: "short", year: "numeric" });
}

/** One game's lua.tools fixes: Manifest / Fix / Revert per release (LuaTools' fix flyout). */
function FixDetailModal({ game, t, closeModal }: { game: FixListingGame; t: T; closeModal?: () => void }) {
  const [fixes, setFixes] = useState<LuaToolsGameFix[] | null>(null);
  const [error, setError] = useState("");
  const [installPath, setInstallPath] = useState("");
  // Revert record key -> log date of the applied fix.
  const [applied, setApplied] = useState<Map<string, string>>(new Map());
  const [tagId, setTagId] = useState("");
  const [busy, setBusy] = useState("");

  const toast = (title: string, body?: string, duration = 4000) =>
    toaster.toast({ title, body: body || game.name, duration });

  const loadApplied = async () => {
    const result = await getInstalledFixes();
    const map = new Map<string, string>();
    if (result.success && result.fixes) {
      for (const f of result.fixes) if (f.appid === game.appid && f.record) map.set(f.record, f.date);
    }
    setApplied(map);
  };

  useEffect(() => {
    getLuaToolsGameFixes(game.appid).then((r) => {
      if (r.success) setFixes(r.fixes || []);
      else setError(t("fixErr_service_unavailable"));
    });
    getGameInstallPath(game.appid).then((r) => { if (r.success) setInstallPath(r.installPath || ""); });
    loadApplied();
  }, [game.appid]);

  // Per-game tag filter, only when this game's fixes span more than one tag.
  const fixTags = useMemo(() => {
    const seen = new Map<string, FixTag>();
    for (const fix of fixes || []) for (const tag of fix.tags) if (!seen.has(tag.id)) seen.set(tag.id, tag);
    const list = [...seen.values()].sort((a, b) => a.name.localeCompare(b.name));
    return list.length > 1 ? list : [];
  }, [fixes]);
  const shown = (fixes || []).filter((f) => !tagId || f.tags.some((tag) => tag.id === tagId));

  const signIn = () => signInToLuaTools(t, (title, body) => toast(title, body), () => toast(t("fixTryAgain")));

  const onManifest = async (fix: LuaToolsGameFix) => {
    setBusy(fix.id + ":m");
    const r = await installFixManifest(game.appid, fix.id);
    setBusy("");
    if (r.success) {
      toast(t("fixManifestStarted"), game.name);
      closeModal?.();
      Navigation.Navigate(ROUTE_DOWNLOADS);
    } else toast(t("toastError"), r.error === "busy" ? t("fixManifestBusy") : r.error || "");
  };

  const onFix = async (fix: LuaToolsGameFix) => {
    if (!installPath) {
      toast(t("toastError"), t("fixErr_not_installed"));
      return;
    }
    setBusy(fix.id + ":f");
    const r = await applyCatalogFix(game.appid, "luatools", fix.id, catalogFixLabel(t, fix), game.name);
    setBusy("");
    if (r.success) {
      toast(t("fixApplyingToast"), game.name);
      closeModal?.();
      Navigation.Navigate(`${ROUTE_GAME_FIXES}/${game.appid}`);
    } else if (r.errorCode === "authentication") {
      toast(t("fixNeedsLuaTools"));
      signIn();
    } else toast(t("toastError"), t(`fixErr_${r.errorCode || "download_unavailable"}`));
  };

  const doRevert = async (fix: LuaToolsGameFix) => {
    const date = applied.get(fix.id);
    if (!date) return;
    setBusy(fix.id + ":r");
    const r = await unfixGame(game.appid, installPath, date);
    if (!r.success) {
      setBusy("");
      toast(t("toastError"), r.error || "");
      return;
    }
    watchRevert(game.appid, game.name, t, () => { setBusy(""); loadApplied(); });
  };

  const onRevert = (fix: LuaToolsGameFix) =>
    showModal(
      <ConfirmModal
        strTitle={t("fixRevertConfirmTitle", game.name)}
        strDescription={t("fixRevertConfirmBody", game.name)}
        strOKButtonText={t("fixRevertButton")}
        onOK={() => doRevert(fix)}
      />,
    );

  return (
    <ModalRoot onCancel={closeModal} closeModal={closeModal}>
      <div style={{ fontSize: "18px", fontWeight: 600, marginBottom: "4px" }}>{game.name}</div>
      <div style={{ fontSize: "12px", color: "#8b929a", marginBottom: "10px" }}>
        AppID {game.appid}{installPath ? "" : ` · ${t("fixErr_not_installed")}`}
      </div>
      {fixTags.length > 0 && (
        <Focusable style={{ display: "flex", flexWrap: "wrap", gap: "6px", marginBottom: "10px" }}>
          <DialogButton style={pill(!tagId)} onClick={() => setTagId("")}>{t("fixCatalogAll")}</DialogButton>
          {fixTags.map((tag) => (
            <DialogButton key={tag.id} style={pill(tagId === tag.id, tag.color)} onClick={() => setTagId(tagId === tag.id ? "" : tag.id)}>
              {tag.name}
            </DialogButton>
          ))}
        </Focusable>
      )}
      {error && <div style={{ color: "#ff6b6b", fontSize: "12px" }}>{error}</div>}
      {!fixes && !error && <div style={{ fontSize: "12px" }}>{t("checking")}</div>}
      <Focusable style={{ display: "flex", flexDirection: "column", gap: "10px", maxHeight: "60vh", overflowY: "auto" }}>
        {shown.map((fix) => {
          const isApplied = applied.has(fix.id);
          const fixHint = isApplied ? t("fixAppliedHint")
            : !installPath ? t("fixNotInstalledHint")
            : !fix.applicable ? t("fixNeedsWindows") : "";
          return (
            <Focusable key={fix.id} style={{ background: "rgba(255,255,255,0.05)", borderRadius: "8px", padding: "10px" }}>
              <div style={{ display: "flex", gap: "6px", flexWrap: "wrap", alignItems: "center" }}>
                <span style={{ fontWeight: 600, fontSize: "14px" }}>{fix.title || t(`fixCat_${fix.category}`)}</span>
                {fix.tags.map((tag) => <TagChip key={tag.id} tag={tag} />)}
                {isApplied && <span style={{ fontSize: "11px", color: "#5ba32b" }}>✓ {t("applied")}</span>}
                {fix.createdAt && <span style={{ fontSize: "11px", opacity: 0.6, marginLeft: "auto" }}>{formatDate(fix.createdAt)}</span>}
              </div>
              {fix.description && (
                <div style={{ fontSize: "11px", opacity: 0.75, margin: "4px 0", whiteSpace: "normal" }}>{fix.description}</div>
              )}
              {fix.hasFix && fixHint && <div style={{ fontSize: "11px", color: "#ffaa00" }}>{fixHint}</div>}
              <Focusable style={{ display: "flex", gap: "8px", marginTop: "6px" }}>
                {fix.hasManifest && (
                  <DialogButton style={{ flex: 1, minWidth: 0 }} disabled={busy === fix.id + ":m"} onClick={() => onManifest(fix)}>
                    {t("fixManifestButton")}
                  </DialogButton>
                )}
                {fix.hasFix && (
                  <DialogButton
                    style={{ flex: 1, minWidth: 0 }}
                    disabled={!!busy || isApplied || !fix.applicable || !installPath}
                    onClick={() => onFix(fix)}
                  >
                    {t("fixFixButton")}
                  </DialogButton>
                )}
                {isApplied && (
                  <DialogButton style={{ flex: 1, minWidth: 0 }} disabled={!!busy} onClick={() => onRevert(fix)}>
                    <span style={{ color: "#ff6b6b" }}>{t("fixRevertButton")}</span>
                  </DialogButton>
                )}
              </Focusable>
            </Focusable>
          );
        })}
        {fixes && fixes.length === 0 && <div style={{ fontSize: "12px" }}>{t("noFixesAvailable")}</div>}
      </Focusable>
      <DialogButton style={{ marginTop: "12px" }} onClick={() => closeModal?.()}>{t("close")}</DialogButton>
    </ModalRoot>
  );
}

/** Every game lua.tools has fixes for: search, tag filter, "my games" (LuaTools' Fixes page). */
export function FixCatalog() {
  const t = useT();
  const [games, setGames] = useState<FixListingGame[]>([]);
  const [tags, setTags] = useState<FixTag[]>([]);
  const [origin, setOrigin] = useState("");
  const [loading, setLoading] = useState(true);
  const [search, setSearch] = useState("");
  const [tagId, setTagId] = useState("");
  const [mine, setMine] = useState(false);
  // Games added to Steam (a lua in stplug-in), as the original's "My games".
  const [added, setAdded] = useState<Set<number>>(new Set());
  const [page, setPage] = useState(0);

  const load = async (force = false) => {
    setLoading(true);
    const r = await getFixListings(force);
    setLoading(false);
    if (r.success) {
      setGames(r.games || []);
      setTags(r.tags || []);
      setOrigin(r.origin);
      return (r.games || []).length;
    }
    setOrigin("unavailable");
    return -1;
  };

  useEffect(() => {
    load();
    getInstalledLuaScripts().then((r) => {
      if (r.success && r.scripts) setAdded(new Set(r.scripts.map((s: any) => Number(s.appid))));
    });
  }, []);

  // One filter at a time, as in the original: a tag drops "my games" and vice versa.
  const pickTag = (id: string) => {
    setTagId(tagId === id ? "" : id);
    setMine(false);
  };
  const toggleMine = (value: boolean) => {
    setMine(value);
    if (value) setTagId("");
  };

  const refresh = async () => {
    setSearch("");
    setTagId("");
    setMine(false);
    const count = await load(true);
    if (count >= 0) toaster.toast({ title: t("fixCatalogRefreshed"), body: t("fixCatalogCount", count), duration: 3000 });
  };

  const filtered = useMemo(() => {
    const q = search.trim().toLowerCase();
    return games.filter((g) =>
      (!q || g.name.toLowerCase().includes(q) || String(g.appid).includes(q))
      && (!tagId || g.tags.includes(tagId))
      && (!mine || added.has(g.appid)));
  }, [games, search, tagId, mine, added]);

  // "N of your games have fixes": the intersection, which is what the filter shows.
  const mineCount = useMemo(() => games.filter((g) => added.has(g.appid)).length, [games, added]);

  useEffect(() => setPage(0), [search, tagId, mine]);
  const pages = Math.max(1, Math.ceil(filtered.length / PAGE_SIZE));
  const shown = filtered.slice(page * PAGE_SIZE, (page + 1) * PAGE_SIZE);
  const tagById = useMemo(() => new Map(tags.map((tag) => [tag.id, tag])), [tags]);
  const canFilter = !loading && games.length > 0;

  const open = (game: FixListingGame) => showModal(<FixDetailModal game={game} t={t} />);

  return (
    <ScrollPage>
      <PanelSection title={t("fixCatalogTitle")}>
        <PanelSectionRow>
          <TextField
            label={t("fixCatalogSearch")}
            value={search}
            onChange={(e: any) => setSearch(e?.target?.value ?? "")}
          />
        </PanelSectionRow>
        {canFilter && (
          <PanelSectionRow>
            <ToggleField
              label={t("fixCatalogMine")}
              description={added.size ? t("fixCatalogMineDesc", mineCount) : t("fixCatalogMineNone")}
              checked={mine}
              disabled={!added.size}
              onChange={toggleMine}
            />
          </PanelSectionRow>
        )}
        <PanelSectionRow>
          <div style={{ fontSize: "12px", color: "#8b929a" }}>
            {loading ? t("checking") : t("fixCatalogCount", filtered.length)}
            {origin === "stale" && ` · ${t("fixCatalogStale")}`}
            {origin === "unavailable" && ` · ${t("fixErr_service_unavailable")}`}
          </div>
        </PanelSectionRow>
      </PanelSection>

      <Focusable style={{ display: "flex", flexWrap: "wrap", gap: "6px", padding: "0 16px 10px" }}>
        {canFilter && tags.map((tag) => (
          <DialogButton key={tag.id} onClick={() => pickTag(tag.id)} style={pill(tagId === tag.id, tag.color || "#3d4450")}>
            {tag.name}
          </DialogButton>
        ))}
        <DialogButton onClick={refresh} disabled={loading} style={pill(true)}>
          {t("fixCatalogRefresh")}
        </DialogButton>
      </Focusable>

      {!loading && filtered.length === 0 && (
        <div style={{ padding: "0 16px", fontSize: "13px", opacity: 0.7 }}>
          {games.length ? t("fixCatalogNoMatch") : t("fixErr_service_unavailable")}
        </div>
      )}

      <Focusable
        style={{
          display: "grid",
          gridTemplateColumns: "repeat(auto-fill, minmax(200px, 1fr))",
          gap: "10px",
          padding: "0 16px",
        }}
      >
        {shown.map((game) => (
          <CatalogCard
            key={game.appid}
            game={game}
            added={added.has(game.appid)}
            tags={game.tags.slice(0, 2).map((id) => tagById.get(id)).filter(Boolean) as FixTag[]}
            onOpen={() => open(game)}
            t={t}
          />
        ))}
      </Focusable>

      {pages > 1 && (
        <Focusable style={{ display: "flex", gap: "10px", justifyContent: "center", alignItems: "center", padding: "12px 16px" }}>
          <DialogButton style={{ width: "auto" }} disabled={page === 0} onClick={() => setPage(page - 1)}>‹</DialogButton>
          <span style={{ fontSize: "12px" }}>{page + 1} / {pages}</span>
          <DialogButton style={{ width: "auto" }} disabled={page >= pages - 1} onClick={() => setPage(page + 1)}>›</DialogButton>
        </Focusable>
      )}
    </ScrollPage>
  );
}
