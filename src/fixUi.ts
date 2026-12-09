import { toaster } from "@decky/api";
import { getUnfixStatus } from "./api";

type T = (key: string, ...args: any[]) => string;

/** Fix type shown in the applied-fixes list for a catalogue fix. */
export function catalogFixLabel(
  t: T,
  fix: { source: string; id: string; category: string },
): string {
  const source = fix.source === "luatools" ? "lua.tools" : "Ryuu";
  return `${t(`fixCat_${fix.category}`)} (${source} · ${fix.id.slice(0, 8)})`;
}

/** Wait for an unfix to settle and report it (the only place a revert toasts). */
export function watchRevert(appid: number, name: string, t: T, onEnd: () => void) {
  const poll = setInterval(async () => {
    const s = await getUnfixStatus(appid);
    const state = s.success ? s.state : null;
    if (!state || !["done", "failed"].includes(state.status)) return;
    clearInterval(poll);
    if (state.status === "done") {
      toaster.toast({ title: t("fixRevertDone"), body: t("fixRevertDoneBody", state.filesRestored || 0, state.filesRemoved || 0), duration: 4000 });
    } else if (state.errorCode === "revert_conflict") {
      toaster.toast({ title: t("fixRevertConflict"), body: t("fixRevertConflictBody", state.conflictFile || "?"), duration: 8000 });
    } else if (state.errorCode === "revert_partial") {
      toaster.toast({ title: t("fixRevertPartial"), body: t("fixRevertPartialBody"), duration: 8000 });
    } else {
      toaster.toast({ title: t("toastError"), body: state.error || name, duration: 5000 });
    }
    onEnd();
  }, 500);
  setTimeout(() => clearInterval(poll), 60000);
}

