/**
 * Launch options for applied fixes.
 *
 * The backend computes the string (it reads localconfig.vdf); this writes it
 * through Steam itself, so the file is never edited behind Steam's back.
 */
import { getClearFixLaunchOptions, getFixLaunchOptions } from "./api";

export function setLaunchOptions(appid: number, value: string): boolean {
  try {
    SteamClient.Apps.SetAppLaunchOptions(appid, value);
    return true;
  } catch (e) {
    console.error("DeckTools: SetAppLaunchOptions failed", e);
    return false;
  }
}

/** "applied" | "unchanged" | "native" | "failed" */
export async function applyFixLaunchOptions(appid: number): Promise<string> {
  const result = await getFixLaunchOptions(appid);
  if (!result?.success) return "failed";
  if (!result.changed) return "unchanged";
  if (!result.apply) return "native";
  return setLaunchOptions(appid, result.launchOptions) ? "applied" : "failed";
}

/** Take out what a fix added. true when something was removed. */
export async function clearFixLaunchOptions(appid: number): Promise<boolean> {
  const result = await getClearFixLaunchOptions(appid);
  if (!result?.success || !result.changed) return false;
  return setLaunchOptions(appid, result.launchOptions);
}
