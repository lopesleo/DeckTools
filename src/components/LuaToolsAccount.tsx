import { useEffect, useState } from "react";
import { ConfirmModal, showModal } from "@decky/ui";
import { ActionRow } from "./ui";
import { promptText } from "./TextInputButton";
import { clearLuaToolsAuth, getLuaToolsStatus, luaToolsSignIn } from "../api";
import { useT } from "../i18n";

type T = (key: string, ...args: any[]) => string;
type Toast = (title: string, body: string) => void;

/** Ask for the 6-character code the lua.tools Discord bot gives on /login. */
function askForCode(t: T, toast: Toast, onDone?: () => void) {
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

/**
 * Sign in to lua.tools from a screen that does not show the instructions
 * (a fix that needs an account): explain where the code comes from first.
 */
export function signInToLuaTools(t: T, toast: Toast, onDone?: () => void) {
  showModal(
    <ConfirmModal
      strTitle="lua.tools"
      strDescription={t("luaToolsHowTo")}
      strOKButtonText={t("luaToolsSignInShort")}
      onOK={() => askForCode(t, toast, onDone)}
    />,
  );
}

export function LuaToolsAccount({ toast }: { toast: Toast }) {
  const t = useT();
  const [status, setStatus] = useState<any>(null);

  const refresh = () => getLuaToolsStatus().then(setStatus);
  useEffect(() => {
    refresh();
  }, []);

  if (status?.configured) {
    return (
      <ActionRow
        label="lua.tools"
        description={t("luaToolsSignedInAs", status.username || "lua.tools")}
        button={t("luaToolsSignOut")}
        onClick={async () => {
          await clearLuaToolsAuth();
          refresh();
        }}
      />
    );
  }
  return (
    <ActionRow
      label="lua.tools"
      description={t("luaToolsHowTo")}
      button={t("luaToolsSignInShort")}
      onClick={() => askForCode(t, toast, refresh)}
      tone="accent"
    />
  );
}
