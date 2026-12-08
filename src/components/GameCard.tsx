import { ButtonItem } from "@decky/ui";
import { Art, Badge } from "./ui";
import { AppArt } from "../api";
import { useT } from "../i18n";
import { isActive, statusLabel } from "../downloadUi";
import { C } from "../theme";

export interface GameInfo {
  appid: number;
  name: string;
  hasLua?: boolean;
  isDisabled?: boolean;
  hasGameFiles?: boolean;
  hasAchievements?: boolean;
  downloadStatus?: string;
}

/** One row of the game list: capsule art, name, and where the game stands. */
export function GameCard({ game, art, onClick }: { game: GameInfo; art?: AppArt; onClick: (appid: number) => void }) {
  const t = useT();
  const downloading = isActive(game.downloadStatus);

  const badge = downloading ? (
    <Badge tone="accent">{statusLabel(t, game.downloadStatus)}</Badge>
  ) : game.isDisabled ? (
    <Badge tone="warn">{t("disabled")}</Badge>
  ) : game.hasGameFiles ? (
    <Badge tone="ok">{t("installed")}</Badge>
  ) : (
    <Badge tone="warn">{t("manifestOnly")}</Badge>
  );

  return (
    <ButtonItem layout="below" onClick={() => onClick(game.appid)}>
      <div style={{ display: "flex", alignItems: "center", gap: "10px", minWidth: 0 }}>
        <div
          style={{
            width: "72px",
            height: "34px",
            flexShrink: 0,
            borderRadius: "3px",
            overflow: "hidden",
            background: C.surfaceHi,
          }}
        >
          <Art sources={[art?.header, art?.capsule]} style={{ width: "100%", height: "100%", objectFit: "cover" }} />
        </div>
        <div style={{ display: "flex", flexDirection: "column", gap: "3px", minWidth: 0 }}>
          <span style={{ overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>{game.name}</span>
          <span style={{ display: "flex", gap: "4px", alignItems: "center" }}>
            {badge}
            {game.hasAchievements && <Badge>★</Badge>}
          </span>
        </div>
      </div>
    </ButtonItem>
  );
}
