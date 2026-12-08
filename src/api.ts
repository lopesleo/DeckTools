/**
 * Backend API wrapper — calls Python methods via Decky's serverAPI.
 *
 * Every backend method returns a JSON string.
 * parseResult() deserialises it for the caller.
 */
import { call } from "@decky/api";

function parseResult<T = any>(raw: string): T {
  try {
    return JSON.parse(raw);
  } catch {
    return { success: false, error: "Failed to parse response" } as any;
  }
}

// Platform
export interface FlatpakStatus {
  flatpak: boolean;
  appId?: string;
  auditSet?: boolean;
  buildSupportsFlatpak?: boolean;
  buildIsMoon?: boolean;
}

export interface RuntimeInfo {
  success: boolean;
  flavor: "slsteam-moon" | "enter-the-wired" | "none";
  /** slsteam-moon is installed and able to load in this Steam. */
  ready: boolean;
  steamFlatpak: boolean;
  flatpak: FlatpakStatus;
}

export const getRuntimeInfo = async (): Promise<RuntimeInfo> =>
  parseResult(await call<[], string>("get_runtime_info"));

export interface AppArt { hero?: string; logo?: string; header?: string; capsule?: string; }

/** Art URLs from Steam's local library cache, keyed by appid. */
export const getAppArt = async (appids: number[]): Promise<{ success: boolean; art: Record<string, AppArt> }> =>
  parseResult(await call<[number[]], string>("get_app_art", appids));

export const getNativeInstallProgress = async (appid: number) =>
  parseResult(await call<[number], string>("get_native_install_progress", appid));

export const startRuntimeMigration = async () =>
  parseResult(await call<[], string>("start_runtime_migration"));

export const refreshRuntimePatterns = async () =>
  parseResult(await call<[], string>("refresh_runtime_patterns"));

export const getRuntimeMigrationStatus = async () =>
  parseResult(await call<[], string>("get_runtime_migration_status"));

export interface DepotPins { depot: number; versions: string[]; pinned: string; }

export const getManifestPins = async (appid: number): Promise<{ success: boolean; locked: boolean; depots: DepotPins[]; error?: string }> =>
  parseResult(await call<[number], string>("get_manifest_pins", appid));

export const setManifestPin = async (appid: number, depot: number, gid: string, locked: boolean) =>
  parseResult(await call<[number, number, string, boolean], string>("set_manifest_pin", appid, depot, gid, locked));

export const getPlatformSummary = async () =>
  parseResult(await call<[], string>("get_platform_summary"));

export const restartSteam = async () => {
  try {
    SteamClient.User.StartRestart(false);
    return { success: true };
  } catch {
    return parseResult(await call<[], string>("restart_steam"));
  }
};

// API Manifest
export const fetchFreeApisNow = async () =>
  parseResult(await call<[], string>("fetch_free_apis_now"));

export const saveRyuCookie = async (cookie: string) =>
  parseResult(await call<[string], string>("save_ryu_cookie", cookie));

export const loadRyuCookie = async () =>
  parseResult(await call<[], string>("load_ryu_cookie"));

export const updateMorrenusKey = async (key: string) =>
  parseResult(await call<[string], string>("update_morrenus_key", key));

export const loadMorrenusKey = async () =>
  parseResult(await call<[], string>("load_morrenus_key"));

export const searchMorrenus = async (query: string) =>
  parseResult(await call<[string], string>("search_morrenus", query));

export type SourceStatus =
  | "available" | "missing" | "locked" | "unauthorized" | "rate_limited" | "error";

export interface SourceAvailability {
  name: string;
  status: SourceStatus;
  code: number | null;
  lockReason: "" | "missing_key" | "missing_cookie";
}

export const checkApisForApp = async (appid: number, force = false) =>
  parseResult<{ success: boolean; apis?: SourceAvailability[]; error?: string }>(
    await call<[number, boolean], string>("check_apis_for_app", appid, force));

export interface HubcapStats {
  success: boolean;
  errorType?: "missing_key" | "rejected" | "unreachable";
  username?: string;
  dailyUsage?: number | null;
  dailyLimit?: number | null;
  expiresAt?: string;
}

export const getHubcapStats = async () =>
  parseResult<HubcapStats>(await call<[], string>("get_hubcap_stats"));

export interface SourceEntry {
  index: number;
  name: string;
  url: string;
  enabled: boolean;
  builtinId: string;
  custom: boolean;
  lockReason: "" | "missing_key" | "missing_cookie";
}

type SourceListResult = { success: boolean; apis?: SourceEntry[]; error?: string };

export const getAllApis = async () =>
  parseResult<SourceListResult>(await call<[], string>("get_all_apis"));

export const addCustomApi = async (name: string, url: string,
  successCode?: number, unavailableCode?: number) =>
  parseResult<SourceListResult>(await call<[string, string, number | null, number | null], string>(
    "add_custom_api", name, url, successCode ?? null, unavailableCode ?? null));

export const toggleApi = async (index: number, enabled: boolean) =>
  parseResult<SourceListResult>(await call<[number, boolean], string>("toggle_api", index, enabled));

export const renameApi = async (index: number, name: string) =>
  parseResult<SourceListResult>(await call<[number, string], string>("rename_api", index, name));

export const removeApi = async (index: number) =>
  parseResult<SourceListResult>(await call<[number], string>("remove_api", index));

export const reorderApis = async (order: number[]) =>
  parseResult<SourceListResult>(await call<[number[]], string>("reorder_apis", order));

export const checkPluginUpdate = async () =>
  parseResult<{ success: boolean; available: boolean; installed: string; latest: string; releaseUrl: string }>(
    await call<[], string>("check_plugin_update"),
  );

export const checkGameUpdate = async (appid: number) =>
  parseResult(await call<[number], string>("check_game_update", appid));

// Downloads
export const startDownload = async (appid: number, targetLibraryPath: string = "") =>
  parseResult(await call<[number, string], string>("start_download", appid, targetLibraryPath));

export const getDownloadStatus = async (appid: number) =>
  parseResult(await call<[number], string>("get_download_status", appid));

export const getActiveDownloads = async () =>
  parseResult(await call<[], string>("get_active_downloads"));

export const getSmartSources = async () =>
  parseResult(await call<[], string>("get_smart_sources"));

export const setSmartSources = async (enabled: boolean) =>
  parseResult(await call<[boolean], string>("set_smart_sources", enabled));

export const cancelDownload = async (appid: number) =>
  parseResult(await call<[number], string>("cancel_download", appid));

export const hasLuatoolsForApp = async (appid: number) =>
  parseResult(await call<[number], string>("has_luatools_for_app", appid));

export const deleteLuatoolsForApp = async (appid: number) =>
  parseResult(await call<[number], string>("delete_luatools_for_app", appid));

export const getInstalledLuaScripts = async () =>
  parseResult(await call<[], string>("get_installed_lua_scripts"));

export const fetchAppName = async (appid: number) =>
  parseResult(await call<[number], string>("fetch_app_name", appid));

export const getGameNotices = async (appid: number) =>
  parseResult(await call<[number], string>("get_game_notices", appid));

// Steam Utils
export const getGameInstallPath = async (appid: number) =>
  parseResult(await call<[number], string>("get_game_install_path", appid));

export const getSteamLibraries = async () =>
  parseResult(await call<[], string>("get_steam_libraries"));

// SLSsteam Operations
export const addFakeAppId = async (appid: number, fakeId: number = 480) =>
  parseResult(
    await call<[number, number], string>("add_fake_app_id", appid, fakeId),
  );

export const removeFakeAppId = async (appid: number) =>
  parseResult(await call<[number], string>("remove_fake_app_id", appid));

export const checkFakeAppIdStatus = async (appid: number) =>
  parseResult(await call<[number], string>("check_fake_app_id_status", appid));

export const addGameToken = async (appid: number) =>
  parseResult(await call<[number], string>("add_game_token", appid));

export const removeGameToken = async (appid: number) =>
  parseResult(await call<[number], string>("remove_game_token", appid));

export const checkGameTokenStatus = async (appid: number) =>
  parseResult(await call<[number], string>("check_game_token_status", appid));

export const addGameDlcs = async (appid: number) =>
  parseResult(await call<[number], string>("add_game_dlcs", appid));

export const removeGameDlcs = async (appid: number) =>
  parseResult(await call<[number], string>("remove_game_dlcs", appid));

export const checkGameDlcsStatus = async (appid: number) =>
  parseResult(await call<[number], string>("check_game_dlcs_status", appid));

export const getSlsPlayStatus = async () =>
  parseResult(await call<[], string>("get_sls_play_status"));

export const setSlsPlayStatus = async (enabled: boolean) =>
  parseResult(await call<[boolean], string>("set_sls_play_status", enabled));

export const uninstallGameFull = async (
  appid: number,
  removeCompatdata: boolean = false,
) =>
  parseResult(
    await call<[number, boolean], string>(
      "uninstall_game_full",
      appid,
      removeCompatdata,
    ),
  );

// Achievements (SLScheevo)
export const startSlscheevoLogin = async (username: string, password: string, appid: number) =>
  parseResult(await call<[string, string, number], string>("start_slscheevo_login", username, password, appid));

export const getSlscheevoLoginStatus = async () =>
  parseResult(await call<[], string>("get_slscheevo_login_status"));

export const submitSlscheevoLoginCode = async (code: string) =>
  parseResult(await call<[string], string>("submit_slscheevo_login_code", code));

export const cancelSlscheevoLogin = async () =>
  parseResult(await call<[], string>("cancel_slscheevo_login"));

export const checkSlscheevoInstalled = async () =>
  parseResult(await call<[], string>("check_slscheevo_installed"));

export const checkAchievementsStatus = async (appid: number) =>
  parseResult(await call<[number], string>("check_achievements_status", appid));

export const generateAchievements = async (appid: number) =>
  parseResult(await call<[number], string>("generate_achievements", appid));

export const getGenerateStatus = async (appid: number) =>
  parseResult(await call<[number], string>("get_generate_status", appid));

export const downloadSlscheevo = async () =>
  parseResult(await call<[], string>("download_slscheevo"));

export const getSlscheevoDownloadStatus = async () =>
  parseResult(await call<[], string>("get_slscheevo_download_status"));

export const checkAllAchievementsStatus = async (appids: number[]) =>
  parseResult(await call<[number[]], string>("check_all_achievements_status", appids));

export const generateAllAchievements = async (appids: number[]) =>
  parseResult(await call<[number[]], string>("generate_all_achievements", appids));

export const getSyncAllStatus = async () =>
  parseResult(await call<[], string>("get_sync_all_status"));

// Fixes
export const checkForFixes = async (appid: number) =>
  parseResult(await call<[number], string>("check_for_fixes", appid));

export const applyGameFix = async (
  appid: number,
  downloadUrl: string,
  installPath: string,
  fixType: string,
  gameName: string,
) =>
  parseResult(
    await call<[number, string, string, string, string], string>(
      "apply_game_fix",
      appid,
      downloadUrl,
      installPath,
      fixType,
      gameName,
    ),
  );

export interface CatalogFix {
  source: "luatools" | "ryuu";
  id: string;
  title: string;
  description: string;
  category: "voices38" | "bypass" | "online_fix" | "freetp" | "other";
  tags: string[];
  size: string;
  createdAt: string;
}

export interface ProtonStatus {
  success: boolean;
  forcedTool: string;
  protonForced: boolean;
  hasLinuxBuild: boolean | null;
  runsOnProton: boolean;
  needsForcedProton: boolean;
}

export interface FixLaunchOptions {
  success: boolean;
  error?: string;
  current: string;
  launchOptions: string;
  changed: boolean;
  apply: boolean;
  launcher: string;
  overrides: string;
}

export const getMoonSteamless = async (appid: number, accountId: number) =>
  parseResult<{ success: boolean; ready: boolean; launchOptions: string }>(
    await call<[number, number], string>("get_moon_steamless", appid, accountId),
  );

export const applyCatalogFix = async (
  appid: number,
  source: string,
  fixId: string,
  fixType: string,
  gameName: string,
) =>
  parseResult(
    await call<[number, string, string, string, string], string>(
      "apply_catalog_fix", appid, source, fixId, fixType, gameName,
    ),
  );

export interface FixTag {
  id: string;
  name: string;
  slug: string;
  color: string;
}

export interface FixListingGame {
  appid: number;
  name: string;
  image: string;
  fixCount: number;
  tags: string[];
}

export interface FixListings {
  success: boolean;
  games: FixListingGame[];
  tags: FixTag[];
  origin: "cache" | "network" | "stale" | "unavailable";
  error?: string;
}

export interface LuaToolsGameFix {
  source: "luatools";
  id: string;
  title: string;
  description: string;
  category: CatalogFix["category"] | "denuvowo";
  tags: FixTag[];
  hasFix: boolean;
  hasManifest: boolean;
  applicable: boolean;
  createdAt: string;
}

export interface OnlineFixResult {
  success: boolean;
  found?: boolean;
  url?: string;
  name?: string;
  error?: string;
}

export interface InstalledGame {
  appid: number;
  name: string;
}

export const getFixListings = async (force = false): Promise<FixListings> =>
  parseResult(await call<[boolean], string>("get_fix_listings", force));

export const getLuaToolsGameFixes = async (
  appid: number,
): Promise<{ success: boolean; fixes?: LuaToolsGameFix[]; error?: string }> =>
  parseResult(await call<[number], string>("get_luatools_game_fixes", appid));

export const installFixManifest = async (appid: number, fixId: string, libraryPath = "") =>
  parseResult(await call<[number, string, string], string>("install_fix_manifest", appid, fixId, libraryPath));

export const resolveOnlineFix = async (appid: number, gameName: string): Promise<OnlineFixResult> =>
  parseResult(await call<[number, string], string>("resolve_online_fix", appid, gameName));

export const getInstalledGames = async (): Promise<{ success: boolean; games?: InstalledGame[] }> =>
  parseResult(await call<[], string>("get_installed_games"));

/** Steam re-checks the game's files and re-downloads what a fix changed. */
export const verifyGameFiles = (appid: number): boolean => {
  try {
    // The global typing resolves `URL` to the DOM class; the method exists at runtime.
    (SteamClient as any).URL.ExecuteSteamURL(`steam://validate/${appid}`);
    return true;
  } catch {
    return false;
  }
};

export const getProtonStatus = async (appid: number): Promise<ProtonStatus> =>
  parseResult(await call<[number], string>("get_proton_status", appid));

export const getFixLaunchOptions = async (appid: number): Promise<FixLaunchOptions> =>
  parseResult(await call<[number], string>("get_fix_launch_options", appid));

export const getClearFixLaunchOptions = async (appid: number) =>
  parseResult(await call<[number], string>("get_clear_fix_launch_options", appid));

export const getProtondbStatus = async (appid: number) =>
  parseResult(await call<[number], string>("get_protondb_status", appid));

export const luaToolsSignIn = async (code: string) =>
  parseResult(await call<[string], string>("lua_tools_sign_in", code));

export const getLuaToolsStatus = async () =>
  parseResult(await call<[], string>("get_lua_tools_status"));

export const clearLuaToolsAuth = async () =>
  parseResult(await call<[], string>("clear_lua_tools_auth"));

export const clearRyuCookie = async () =>
  parseResult(await call<[], string>("clear_ryu_cookie"));

export const getApplyFixStatus = async (appid: number) =>
  parseResult(await call<[number], string>("get_apply_fix_status", appid));

export const cancelApplyFix = async (appid: number) =>
  parseResult(await call<[number], string>("cancel_apply_fix", appid));

export const getInstalledFixes = async () =>
  parseResult(await call<[], string>("get_installed_fixes"));

export const unfixGame = async (
  appid: number,
  installPath: string = "",
  fixDate: string = "",
) =>
  parseResult(
    await call<[number, string, string], string>(
      "unfix_game",
      appid,
      installPath,
      fixDate,
    ),
  );

export const getUnfixStatus = async (appid: number) =>
  parseResult(await call<[number], string>("get_unfix_status", appid));

export const applyLinuxNativeFix = async (installPath: string) =>
  parseResult(
    await call<[string], string>("apply_linux_native_fix", installPath),
  );

// Repair / Maintenance
export const repairAppmanifest = async (appid: number) =>
  parseResult(await call<[number], string>("repair_appmanifest", appid));
export const reconfigureSlssteam = async (appid: number) =>
  parseResult(await call<[number], string>("reconfigure_slssteam", appid));

// Store AppID Detection
export const detectStoreAppid = async () =>
  parseResult(await call<[], string>("detect_store_appid"));
