import { useEffect, useState } from "react";
import { TextField } from "@decky/ui";
import { cancelSlscheevoLogin, getSlscheevoLoginStatus, startSlscheevoLogin, submitSlscheevoLoginCode } from "../api";
import { useT } from "../i18n";
import { ActionRow, InfoRow } from "./ui";

export function SlscheevoLogin({ appid, onComplete }: { appid: number; onComplete: () => void }) {
  const t = useT();
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [code, setCode] = useState("");
  const [status, setStatus] = useState("idle");
  const [guard, setGuard] = useState("app");
  const [error, setError] = useState(false);
  const [busy, setBusy] = useState(false);
  const active = ["running", "need_code", "logged_in"].includes(status);

  useEffect(() => {
    let mounted = true;
    let timer: ReturnType<typeof setTimeout>;
    const poll = async () => {
      try {
        const result = await getSlscheevoLoginStatus();
        if (!mounted) return;
        if (result.success && result.appid === appid) {
          setStatus(result.status);
          setGuard(result.kind);
          if (result.status === "done") {
            onComplete();
            return;
          }
        }
      } catch {
        if (mounted) setError(true);
      }
      if (mounted) timer = setTimeout(poll, 1000);
    };
    void poll();
    return () => {
      mounted = false;
      clearTimeout(timer);
    };
  }, [appid, onComplete]);

  const send = async (request: () => Promise<{ success: boolean }>, nextStatus: string) => {
    setBusy(true);
    setError(false);
    try {
      const result = await request();
      if (result.success) setStatus(nextStatus);
      else setError(true);
    } catch {
      setError(true);
    } finally {
      setBusy(false);
    }
  };

  return (
    <>
      {!active && (
        <>
          <TextField label={t("cheevoUsername")} value={username} onChange={(event) => setUsername(event.target.value)} />
          <TextField label={t("cheevoPassword")} bIsPassword value={password} onChange={(event) => setPassword(event.target.value)} />
          <ActionRow label="SLScheevo" button={t("cheevoSignIn")} disabled={busy || !username.trim() || !password}
            onClick={() => {
              void send(() => startSlscheevoLogin(username, password, appid), "running");
              setPassword("");
            }} />
        </>
      )}
      {status === "need_code" && (
        <>
          <TextField label={t("cheevoGuard")} value={code} onChange={(event) => setCode(event.target.value)} />
          <ActionRow label={t(guard === "email" ? "cheevoEmail" : "cheevoApp")} button={t("cheevoContinue")}
            disabled={busy || (guard === "email" && !code.trim())}
            onClick={() => {
              void send(() => submitSlscheevoLoginCode(code), "running");
              setCode("");
            }} />
        </>
      )}
      {active && status !== "need_code" && <InfoRow label={t("cheevoWorking")} />}
      {active && <ActionRow label="SLScheevo" button={t("cancel")} disabled={busy}
        onClick={() => void send(cancelSlscheevoLogin, "idle")} />}
      {(error || status === "failed") && <InfoRow label={t("cheevoFailed")} />}
    </>
  );
}
