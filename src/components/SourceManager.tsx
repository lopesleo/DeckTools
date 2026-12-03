import { useEffect, useState } from "react";
import {
  ButtonItem,
  DialogButton,
  Focusable,
  PanelSectionRow,
  TextField,
  ToggleField,
} from "@decky/ui";
import { toaster } from "@decky/api";
import {
  addCustomApi,
  getAllApis,
  removeApi,
  renameApi,
  reorderApis,
  SourceEntry,
  toggleApi,
} from "../api";
import { useT } from "../i18n";

const smallButton = {
  minWidth: "0",
  width: "auto",
  padding: "4px 12px",
  fontSize: "12px",
};

/** Editable list of manifest sources (api.json). Order = merge priority. */
export function SourceManager({ refreshKey = 0 }: { refreshKey?: number }) {
  const t = useT();
  const [apis, setApis] = useState<SourceEntry[]>([]);
  const [editing, setEditing] = useState<number | null>(null);
  const [editName, setEditName] = useState("");
  const [adding, setAdding] = useState(false);
  const [newName, setNewName] = useState("");
  const [newUrl, setNewUrl] = useState("");

  const toast = (title: string, body = "", duration = 3000) =>
    toaster.toast({ title, body, duration });

  const errorText = (code?: string) => {
    if (!code) return "";
    const key = `srcErr_${code}`;
    const text = t(key);
    return text === key ? code : text;
  };

  const apply = (result: { success: boolean; apis?: SourceEntry[]; error?: string }) => {
    if (result.success && result.apis) {
      setApis(result.apis);
      return true;
    }
    toast(t("toastError"), errorText(result.error), 4000);
    return false;
  };

  useEffect(() => {
    getAllApis().then((result) => {
      if (result.success && result.apis) setApis(result.apis);
    });
  }, [refreshKey]);

  const move = async (index: number, delta: number) => {
    const target = index + delta;
    if (target < 0 || target >= apis.length) return;
    const order = apis.map((a) => a.index);
    [order[index], order[target]] = [order[target], order[index]];
    apply(await reorderApis(order));
  };

  const saveRename = async (index: number) => {
    if (apply(await renameApi(index, editName))) setEditing(null);
  };

  const remove = async (index: number) => {
    if (apply(await removeApi(index))) toast(t("toastSourceRemoved"));
  };

  const add = async () => {
    if (apply(await addCustomApi(newName, newUrl))) {
      toast(t("toastSourceAdded"), newName);
      setNewName("");
      setNewUrl("");
      setAdding(false);
    }
  };

  const lockLabel = (api: SourceEntry) =>
    api.lockReason === "missing_key" ? t("sourceLockedKey")
      : api.lockReason === "missing_cookie" ? t("sourceLockedCookie") : "";

  return (
    <>
      <PanelSectionRow>
        <div style={{ fontSize: "12px", color: "#8b929a" }}>{t("sourcesOrderHint")}</div>
      </PanelSectionRow>

      {apis.map((api, position) => {
        const lock = lockLabel(api);
        const kind = api.custom ? t("sourceCustom") : t("sourceBuiltin");
        return (
          <div key={`${api.index}-${api.name}`}>
            <PanelSectionRow>
              <ToggleField
                label={`${position + 1}. ${api.name}`}
                description={lock ? `${kind} · 🔒 ${lock}` : kind}
                checked={api.enabled}
                onChange={async (enabled: boolean) => apply(await toggleApi(api.index, enabled))}
              />
            </PanelSectionRow>
            <PanelSectionRow>
              <Focusable style={{ display: "flex", gap: "6px", flexWrap: "wrap" }}>
                <DialogButton style={smallButton} disabled={position === 0}
                  onClick={() => move(position, -1)}>
                  ↑ {t("sourceMoveUp")}
                </DialogButton>
                <DialogButton style={smallButton} disabled={position === apis.length - 1}
                  onClick={() => move(position, 1)}>
                  ↓ {t("sourceMoveDown")}
                </DialogButton>
                <DialogButton style={smallButton}
                  onClick={() => { setEditing(api.index); setEditName(api.name); }}>
                  {t("sourceRename")}
                </DialogButton>
                {api.custom && (
                  <DialogButton style={{ ...smallButton, color: "#ff6b6b" }}
                    onClick={() => remove(api.index)}>
                    {t("sourceRemove")}
                  </DialogButton>
                )}
              </Focusable>
            </PanelSectionRow>
            {editing === api.index && (
              <>
                <PanelSectionRow>
                  <TextField label={t("addSourceName")} value={editName}
                    onChange={(e: any) => setEditName(e?.target?.value ?? "")} />
                </PanelSectionRow>
                <PanelSectionRow>
                  <ButtonItem layout="below" onClick={() => saveRename(api.index)}>
                    {t("save")}
                  </ButtonItem>
                </PanelSectionRow>
              </>
            )}
          </div>
        );
      })}

      <PanelSectionRow>
        <ToggleField label={t("addSource")} checked={adding} onChange={setAdding} />
      </PanelSectionRow>
      {adding && (
        <>
          <PanelSectionRow>
            <TextField label={t("addSourceName")} value={newName}
              onChange={(e: any) => setNewName(e?.target?.value ?? "")} />
          </PanelSectionRow>
          <PanelSectionRow>
            <TextField label={t("addSourceUrl")} value={newUrl}
              onChange={(e: any) => setNewUrl(e?.target?.value ?? "")} />
          </PanelSectionRow>
          <PanelSectionRow>
            <ButtonItem layout="below" onClick={add}>{t("addSourceSave")}</ButtonItem>
          </PanelSectionRow>
        </>
      )}
    </>
  );
}
