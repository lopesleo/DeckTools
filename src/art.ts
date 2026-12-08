import { useEffect, useState } from "react";
import { AppArt, getAppArt } from "./api";

declare const appStore: any;

/** Art already resolved this session, by appid. */
const cache = new Map<number, AppArt>();

/**
 * CDN fallbacks for apps Steam has no local art for yet (e.g. an AppID typed
 * into "add game"). Newer apps keep their art under a hashed path that only
 * the app overview knows; older ones still answer on the plain path.
 */
function cdnArt(appid: number): AppArt {
  const base = `https://shared.steamstatic.com/store_item_assets/steam/apps/${appid}`;
  const legacy = `https://cdn.cloudflare.steamstatic.com/steam/apps/${appid}`;
  let overview: any = null;
  try {
    overview = typeof appStore !== "undefined" ? appStore.GetAppOverviewByAppID(appid) : null;
  } catch {}
  return {
    header: overview?.header_filename ? `${base}/${overview.header_filename}` : `${legacy}/header.jpg`,
    capsule: overview?.library_capsule_filename ? `${base}/${overview.library_capsule_filename}` : undefined,
    hero: `${legacy}/library_hero.jpg`,
  };
}

/** Resolve art for many apps in one backend call; cached per session. */
export async function loadArt(appids: number[]): Promise<void> {
  const missing = appids.filter((id) => !cache.has(id));
  if (!missing.length) return;
  let local: Record<string, AppArt> = {};
  try {
    const r = await getAppArt(missing);
    if (r?.success) local = r.art || {};
  } catch {}
  for (const id of missing) {
    const fallback = cdnArt(id);
    const own = local[String(id)] || {};
    cache.set(id, {
      hero: own.hero || fallback.hero,
      logo: own.logo,
      header: own.header || fallback.header,
      capsule: own.capsule || fallback.capsule,
    });
  }
}

export const artFor = (appid: number): AppArt | undefined => cache.get(appid);

/** Art for one app, loading it on first use. */
export function useArt(appid: number): AppArt | undefined {
  const [art, setArt] = useState<AppArt | undefined>(cache.get(appid));
  useEffect(() => {
    let alive = true;
    loadArt([appid]).then(() => alive && setArt(cache.get(appid)));
    return () => {
      alive = false;
    };
  }, [appid]);
  return art;
}
