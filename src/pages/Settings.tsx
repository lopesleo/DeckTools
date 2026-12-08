import { useEffect, useState } from "react";
import { DropdownItem, SidebarNavigation, TextField, ToggleField } from "@decky/ui";
import { toaster } from "@decky/api";
import { FaCogs, FaHdd, FaLanguage, FaServer, FaWrench } from "react-icons/fa";
import {
  fetchFreeApisNow,
  getPlatformSummary,
  getSlsPlayStatus,
  getSmartSources,
  getSteamLibraries,
  loadMorrenusKey,
  loadRyuCookie,
  restartSteam,
  saveRyuCookie,
  setSlsPlayStatus,
  setSmartSources,
  updateMorrenusKey,
} from "../api";
import { getLanguage, setLanguage, useT } from "../i18n";
import { SourceManager } from "../components/SourceManager";
import { HubcapStatus } from "../components/HubcapStatus";
import { LuaToolsAccount } from "../components/LuaToolsAccount";
import { RuntimeSettings } from "../components/RuntimeSettings";
import { ActionRow, Bar, InfoRow, Page, Section } from "../components/ui";
import { formatBytes } from "../theme";

const toast = (title: string, body?: string, duration = 3000) =>
  toaster.toast({ title, body: body || "", duration });

function SlssteamPage() {
  const t = useT();
  const [playNotOwned, setPlayNotOwned] = useState(false);

  useEffect(() => {
    getSlsPlayStatus().then((r) => r.success && setPlayNotOwned(r.enabled));
  }, []);

  return (
    <Page>
      <Section title={t("runtime")}>
        <RuntimeSettings toast={(title, body) => toast(title, body, 6000)} />
      </Section>
      <Section title={t("options")}>
        <ToggleField
          label={t("playNotOwnedGames")}
          description={t("playNotOwnedGamesDesc")}
          checked={playNotOwned}
          onChange={async (value: boolean) => {
            setPlayNotOwned(value);
            await setSlsPlayStatus(value);
          }}
        />
        <ActionRow
          label={t("restartSteam")}
          description={t("restartSteamDesc")}
          button={t("restart")}
          onClick={() => restartSteam()}
        />
      </Section>
    </Page>
  );
}

function SourcesPage() {
  const t = useT();
  const [ryuCookie, setRyuCookie] = useState("");
  const [morrenusKey, setMorrenusKey] = useState("");
  const [smartSources, setSmartSourcesState] = useState(true);
  const [sourcesVersion, setSourcesVersion] = useState(0);
  const refreshSources = () => setSourcesVersion((n) => n + 1);

  useEffect(() => {
    loadRyuCookie().then((r) => r.success && r.cookie && setRyuCookie(r.cookie));
    loadMorrenusKey().then((r) => r.success && r.key && setMorrenusKey(r.key));
    getSmartSources().then((r) => r.success && setSmartSourcesState(r.enabled));
  }, []);

  const saveCookie = async () => {
    const r = await saveRyuCookie(ryuCookie);
    if (r.success || r.message) {
      refreshSources();
      toast(t("toastCookieSaved"));
    } else {
      toast(t("toastError"), r.error === "invalid_cookie" ? t("ryuCookieInvalid") : r.error || "", 4000);
    }
  };

  const saveKey = async () => {
    const r = await updateMorrenusKey(morrenusKey);
    if (r.success || r.message) {
      refreshSources();
      toast(t("toastApiKeySaved"));
    } else {
      toast(t("toastError"), r.error || "", 4000);
    }
  };

  const updateApis = async () => {
    toast(t("updatingApis"), "", 2000);
    const r = await fetchFreeApisNow();
    if (r.success) {
      refreshSources();
      toast(t("toastApisUpdated", r.count));
    } else {
      toast(t("toastError"), r.error || t("updateFailed"), 4000);
    }
  };

  const toggleSmart = async (enabled: boolean) => {
    setSmartSourcesState(enabled);
    const r = await setSmartSources(enabled);
    if (!r.success) {
      setSmartSourcesState(!enabled);
      toast(t("toastError"), r.error || "", 4000);
    }
  };

  return (
    <Page>
      <Section title="Hubcap">
        <TextField
          label={t("morrenusApiKey")}
          value={morrenusKey}
          onChange={(e: any) => setMorrenusKey(e?.target?.value ?? "")}
          bIsPassword
        />
        <ActionRow label={t("saveMorrenusKey")} button={t("save")} onClick={saveKey} />
        <HubcapStatus />
      </Section>
      <Section title="Ryuu">
        <TextField
          label={t("ryuCookie")}
          value={ryuCookie}
          onChange={(e: any) => setRyuCookie(e?.target?.value ?? "")}
          bIsPassword
        />
        <ActionRow label={t("saveCookie")} button={t("save")} onClick={saveCookie} />
      </Section>
      <Section title={t("apis")}>
        <ToggleField
          label={t("smartSources")}
          description={t("smartSourcesDesc")}
          checked={smartSources}
          onChange={toggleSmart}
        />
        <ActionRow
          label={t("updateFreeApis")}
          description={t("updateFreeApisDesc")}
          button={t("update")}
          onClick={updateApis}
        />
      </Section>
      <Section title={t("manageSources")}>
        <SourceManager refreshKey={sourcesVersion} />
      </Section>
    </Page>
  );
}

function FixAccountsPage() {
  const t = useT();
  return (
    <Page>
      <Section title={t("fixAccounts")}>
        <LuaToolsAccount toast={(a, b) => toast(a, b)} />
        <InfoRow label="Ryuu" description={t("ryuFixAccountDesc")} />
      </Section>
    </Page>
  );
}

function LibrariesPage() {
  const t = useT();
  const [platform, setPlatform] = useState<any>(null);
  const [libraries, setLibraries] = useState<any[]>([]);

  useEffect(() => {
    getPlatformSummary().then(setPlatform);
    getSteamLibraries().then((r) => r.success && r.libraries && setLibraries(r.libraries));
  }, []);

  return (
    <Page>
      <Section title="Steam">
        {platform && <InfoRow label={t("steamFolder")} description={platform.steam_root || t("notFound")} />}
      </Section>
      <Section title={t("steamLibraries")}>
        {libraries.map((lib: any, idx: number) => {
          const used = lib.totalBytes > 0 ? ((lib.totalBytes - lib.freeBytes) / lib.totalBytes) * 100 : 0;
          return (
            <InfoRow
              key={lib.path}
              label={`${lib.path}${idx === 0 ? ` · ${t("defaultLibrary")}` : ""}`}
              description={
                <div style={{ marginTop: "6px" }}>
                  <Bar
                    pct={used}
                    tone={used > 90 ? "danger" : used > 75 ? "warn" : "accent"}
                    caption={
                      <>
                        <span>{t("freeSpace", `${formatBytes(lib.freeBytes)} / ${formatBytes(lib.totalBytes)}`)}</span>
                        <span>{t("libraryGames", lib.gameCount)}</span>
                      </>
                    }
                  />
                </div>
              }
            />
          );
        })}
      </Section>
    </Page>
  );
}

function LanguagePage() {
  const t = useT();
  const [lang, setLang] = useState(getLanguage());
  return (
    <Page>
      <Section>
        <DropdownItem
          label={t("languageIdioma")}
          selectedOption={lang}
          rgOptions={[
            { data: "en", label: "English" },
            { data: "pt-BR", label: "Português (Brasil)" },
          ]}
          onChange={(opt: any) => {
            setLanguage(opt.data);
            setLang(opt.data);
          }}
        />
      </Section>
    </Page>
  );
}

export function Settings() {
  const t = useT();
  return (
    <div style={{ marginTop: "40px", height: "calc(100% - 40px)", overflow: "clip" }}>
      <SidebarNavigation
        title={t("settings")}
        showTitle
        pages={[
          { title: "SLSsteam", icon: <FaCogs />, content: <SlssteamPage /> },
          { title: t("sourcesPage"), icon: <FaServer />, content: <SourcesPage /> },
          { title: t("fixAccounts"), icon: <FaWrench />, content: <FixAccountsPage /> },
          { title: t("steamLibraries"), icon: <FaHdd />, content: <LibrariesPage /> },
          { title: t("languageIdioma"), icon: <FaLanguage />, content: <LanguagePage /> },
        ]}
      />
    </div>
  );
}
