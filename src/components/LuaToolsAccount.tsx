import { useEffect, useState } from "react";
import { PanelSectionRow } from "@decky/ui";
import { ActionButton } from "./ActionButton";
import { promptText } from "./TextInputButton";
import { clearLuaToolsAuth, getLuaToolsStatus, luaToolsSignIn } from "../api";
import { useT } from "../i18n";

/** Sign in to lua.tools with the six-character code from lua.tools on a phone or PC. */
export function signInToLuaTools(t: (key: string, ...args: any[]) => string,
                                  toast: (title: string, body: string) => void,
                                  onDone?: () => void) {
  promptText(t("luaToolsCodePrompt"), "", async (code) => {
    if (!code.trim()) return;
    const result = await luaToolsSignIn(code);
    if (result?.success) {
      toast(t("luaToolsSignedIn"), result.username || "lua.tools");
      onDone?.();
    } else {
      toast(t("toastError"), t(`luaToolsErr_${result?.errorCode || "service_unavailable"}`));
    }
  });
}

export function LuaToolsAccount({ toast }: { toast: (title: string, body: string) => void }) {
  const t = useT();
  const [status, setStatus] = useState<any>(null);

  const refresh = () => getLuaToolsStatus().then(setStatus);
  useEffect(() => { refresh(); }, []);

  return (
    <>
      <PanelSectionRow>
        <div style={{ fontSize: "12px", color: "#8b929a" }}>
          {status?.configured
            ? t("luaToolsSignedInAs", status.username || "lua.tools")
            : t("luaToolsSignedOut")}
        </div>
      </PanelSectionRow>
      {status?.configured ? (
        <ActionButton
          label={t("luaToolsSignOut")}
          onClick={async () => { await clearLuaToolsAuth(); refresh(); }}
        />
      ) : (
        <ActionButton
          label={t("luaToolsSignIn")}
          onClick={() => signInToLuaTools(t, toast, refresh)}
        />
      )}
    </>
  );
}
